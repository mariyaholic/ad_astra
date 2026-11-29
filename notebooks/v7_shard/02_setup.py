import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def ensure_drive_cygnus(drive_root='/content/drive/MyDrive', folder_id='', *,
                        mount_fn=None, auth_fn=None, build_fn=None, sleep_fn=time.sleep):
    """Locate MyDrive/Cygnus, creating a Drive shortcut to folder_id on first run if needed."""
    root = Path(drive_root)
    cygnus = root / 'Cygnus'
    if cygnus.is_dir() and (cygnus / 'colab_runs').is_dir():
        return cygnus

    if not cygnus.exists() and folder_id:
        if auth_fn is None:
            from google.colab import auth as colab_auth
            auth_fn = colab_auth.authenticate_user
        if build_fn is None:
            from googleapiclient.discovery import build
            build_fn = build
        if mount_fn is None:
            from google.colab import drive
            mount_fn = drive.mount

        print('MyDrive/Cygnus not found yet; creating shortcut to shared Cygnus folder...', flush=True)
        auth_fn()
        svc = build_fn('drive', 'v3')
        existing = svc.files().list(
            q="name = 'Cygnus' and 'root' in parents and trashed = false",
            fields='files(id, name, mimeType, shortcutDetails)',
        ).execute().get('files', [])
        already_linked = any(
            row.get('mimeType') == 'application/vnd.google-apps.shortcut'
            and (row.get('shortcutDetails') or {}).get('targetId') == folder_id
            for row in existing
        )
        if not already_linked:
            if existing:
                raise RuntimeError(
                    "A separate 'Cygnus' item already exists in My Drive. "
                    'Rename or remove it so the shared Cygnus folder shortcut can mount at MyDrive/Cygnus.'
                )
            svc.files().create(
                body={
                    'name': 'Cygnus',
                    'mimeType': 'application/vnd.google-apps.shortcut',
                    'parents': ['root'],
                    'shortcutDetails': {'targetId': folder_id},
                },
                fields='id',
            ).execute()
            print('Created My Drive/Cygnus shortcut.', flush=True)

        mount_fn('/content/drive', force_remount=True)
        for _ in range(5):
            if cygnus.is_dir() and (cygnus / 'colab_runs').is_dir():
                return cygnus
            sleep_fn(3)

    if cygnus.is_dir():
        if folder_id and not (cygnus / 'colab_runs').is_dir():
            raise FileNotFoundError(
                f'MyDrive/Cygnus exists without colab_runs/. Add a shortcut to '
                f'https://drive.google.com/drive/folders/{folder_id} in My Drive and re-run.'
            )
        (cygnus / 'colab_runs').mkdir(parents=True, exist_ok=True)
        return cygnus

    hint = (f'Add a shortcut to https://drive.google.com/drive/folders/{folder_id} in My Drive'
            if folder_id else 'Create or link Cygnus/ in My Drive')
    raise FileNotFoundError(f'Cygnus/ is missing at {cygnus}. {hint} and re-run.')


def ensure_checkout(work_dir, repo_url, git_ref, run=subprocess.run):
    """Fetch the selected ref and check it out cleanly on the Colab VM."""
    work_dir = Path(work_dir)
    git_dir = work_dir / '.git'
    if work_dir.is_symlink() or git_dir.is_symlink():
        raise ValueError('The Colab checkout must use real directories on the VM')

    if git_dir.is_dir():
        origin = run(['git', 'remote', 'get-url', 'origin'], cwd=work_dir, check=True,
                     capture_output=True, text=True).stdout.strip()
        if origin != repo_url:
            run(['git', 'remote', 'set-url', 'origin', repo_url], cwd=work_dir, check=True)
    else:
        run(['git', 'clone', '--no-checkout', '--', repo_url, str(work_dir)], check=True)

    target = 'FETCH_HEAD'
    fetch = run(['git', 'fetch', '--no-tags', '--', 'origin', git_ref], cwd=work_dir, check=False)
    if fetch.returncode:
        if not re.fullmatch(r'[0-9a-fA-F]{7,40}', git_ref):
            fetch.check_returncode()
        local = run(['git', 'rev-parse', '--verify', f'{git_ref}^{{commit}}'], cwd=work_dir, check=False,
                    capture_output=True, text=True)
        if local.returncode:
            fetch.check_returncode()
        target = local.stdout.strip()

    run(['git', 'checkout', '--detach', target], cwd=work_dir, check=True)
    return work_dir


def _completed_plan_ids(progress):
    ids = set()
    for row in progress.get('batches', []):
        if not isinstance(row, dict) or row.get('exit_code') != 0:
            continue
        handback = row.get('handback')
        if isinstance(handback, str) and re.fullmatch(r'docs/handbacks/cloud-[0-9a-f]{16}', handback):
            ids.add(Path(handback).name)
    return ids


def restore_state_from_drive(repo_dir, drive_state_dir):
    """Restore persisted shard progress JSON and completed PLAN.json files from Google Drive."""
    repo_dir = Path(repo_dir)
    drive_state_dir = Path(drive_state_dir)
    local_progress = repo_dir / 'state' / 'sweep_1000_progress_colab.json'
    drive_progress = drive_state_dir / 'sweep_1000_progress_colab.json'
    progress_data = None
    processed = 0
    if drive_progress.is_file():
        local_progress.parent.mkdir(parents=True, exist_ok=True)
        if not local_progress.is_file() or drive_progress.stat().st_mtime > local_progress.stat().st_mtime:
            shutil.copy2(drive_progress, local_progress)
    if local_progress.is_file():
        try:
            progress_data = json.loads(local_progress.read_text(encoding='utf-8'))
            processed = int(progress_data.get('processed_targets') or 0)
        except (OSError, ValueError):
            progress_data = None
            processed = 0

    completed_ids = _completed_plan_ids(progress_data) if isinstance(progress_data, dict) else None
    plans_src = drive_state_dir / 'plans'
    plans_dst = repo_dir / 'state' / 'cloud_runs'
    restored_plans = 0
    if plans_src.is_dir():
        for src in sorted(plans_src.glob('*/PLAN.json')):
            run_id = src.parent.name
            if not re.fullmatch(r'[A-Za-z0-9._-]+', run_id):
                continue
            if completed_ids is not None and run_id not in completed_ids:
                continue
            dst = plans_dst / run_id / 'PLAN.json'
            if not dst.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                restored_plans += 1

    return restored_plans, processed


def _run_streamed(argv, cwd, *, popen=subprocess.Popen, env=None):
    """Run a command while streaming merged stdout/stderr live into the Colab cell."""
    proc = popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    tail = []
    if proc.stdout is not None:
        for line in proc.stdout:
            print(line, end='', flush=True)
            tail.append(line)
            if len(tail) > 40:
                tail.pop(0)
    rc = proc.wait()
    if rc != 0:
        raise subprocess.CalledProcessError(rc, argv, output=''.join(tail))
    return rc


def ensure_venv(repo_dir, *, popen=subprocess.Popen):
    """Create .venv with pip, falling back to virtualenv when python3-venv/ensurepip is absent."""
    repo_dir = Path(repo_dir)
    venv_dir = repo_dir / '.venv'
    if (venv_dir / 'bin' / 'python').is_file() and (venv_dir / 'bin' / 'pip').is_file():
        return venv_dir
    if venv_dir.exists():
        shutil.rmtree(venv_dir, ignore_errors=True)
    try:
        _run_streamed([sys.executable, '-m', 'venv', str(venv_dir)], repo_dir, popen=popen)
    except subprocess.CalledProcessError:
        print('python -m venv unavailable on this runtime; creating .venv via virtualenv...', flush=True)
        shutil.rmtree(venv_dir, ignore_errors=True)
        _run_streamed([sys.executable, '-m', 'pip', 'install', '-q', 'virtualenv'], repo_dir, popen=popen)
        _run_streamed([sys.executable, '-m', 'virtualenv', str(venv_dir)], repo_dir, popen=popen)
    return venv_dir


def run_setup(repo_dir, run=None, *, popen=subprocess.Popen):
    """Prepare the local venv and verify the active Cygnus Drive route."""
    env = {**os.environ, 'MPLBACKEND': 'Agg'}
    if run is not None:
        run([sys.executable, 'tools/setup_cloud.py', '--ensure'], cwd=repo_dir, env=env, check=True)
        run(['.venv/bin/python', '-m', 'cygnus.storage', 'where'], cwd=repo_dir, env=env, check=True)
        return
    ensure_venv(repo_dir, popen=popen)
    _run_streamed([sys.executable, 'tools/setup_cloud.py', '--ensure'], repo_dir, popen=popen, env=env)
    _run_streamed(['.venv/bin/python', '-m', 'cygnus.storage', 'where'], repo_dir, popen=popen, env=env)


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    if (os.environ.get('COLAB_TPU_ADDR') or
            (shutil.which('nvidia-smi') and
             subprocess.run(['nvidia-smi'], check=False, capture_output=True).returncode == 0)):
        print('GPU or TPU runtime detected; Cygnus runs on CPU only, so a CPU runtime conserves quota.', flush=True)

    config = globals()['CONFIG']
    print(f"Cygnus v7 shard runner {globals()['NOTEBOOK_REVISION']} (shard {config['SHARD']})", flush=True)

    from google.colab import drive
    drive.mount('/content/drive')

    CYGNUS_DIR = ensure_drive_cygnus('/content/drive/MyDrive', config['CYGNUS_FOLDER_ID'])
    DRIVE_STATE_DIR = CYGNUS_DIR / config['DRIVE_STATE_REL']
    (DRIVE_STATE_DIR / 'plans').mkdir(parents=True, exist_ok=True)

    REPO_DIR = ensure_checkout('/content/ad_astra', config['REPO_URL'], config['GIT_REF'])
    if not (REPO_DIR / config['RECIPE']).is_file():
        raise FileNotFoundError(f"{config['RECIPE']} is missing from {config['GIT_REF']}.")

    run_setup(REPO_DIR)
    restored_plans, processed_targets = restore_state_from_drive(REPO_DIR, DRIVE_STATE_DIR)
    print(
        f'Ready: restored {restored_plans} prior PLAN.json files '
        f'({processed_targets} completed targets so far on shard {config["SHARD"]}).',
        flush=True,
    )
