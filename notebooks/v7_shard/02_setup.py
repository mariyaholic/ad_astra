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


def _read_peer_plan_ids(repo_dir):
    path = Path(repo_dir) / 'state' / 'peer_plan_ids.json'
    if not path.is_file():
        return set()
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    if not isinstance(rows, list):
        return set()
    return {item for item in rows if isinstance(item, str) and re.fullmatch(r'cloud-[0-9a-f]{16}', item)}


def restore_state_from_drive(repo_dir, drive_state_dir, *, peer_plans_dir=None):
    """Restore persisted shard progress JSON, completed PLAN.json files, and optional read-only peer plans."""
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

    if peer_plans_dir is not None:
        peer_root = Path(peer_plans_dir)
        peer_ids = _read_peer_plan_ids(repo_dir)
        if peer_root.is_dir():
            for src in sorted(peer_root.glob('*/PLAN.json')):
                run_id = src.parent.name
                if not re.fullmatch(r'cloud-[0-9a-f]{16}', run_id):
                    continue
                peer_ids.add(run_id)
                dst = plans_dst / run_id / 'PLAN.json'
                if not dst.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    restored_plans += 1
        if peer_ids:
            peer_file = repo_dir / 'state' / 'peer_plan_ids.json'
            peer_file.parent.mkdir(parents=True, exist_ok=True)
            peer_file.write_text(json.dumps(sorted(peer_ids), indent=2) + '\n', encoding='utf-8')

    return restored_plans, processed


def retire_stale_local_cycles(repo_dir, *, run=subprocess.run):
    """Archive undelivered local cycles/plans that cannot resume after checkout, shard, or runtime drift."""
    repo_dir = Path(repo_dir).resolve()
    venv_py = repo_dir / '.venv' / 'bin' / 'python'
    if not venv_py.is_file():
        return []
    retired = []
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    spool_dir = repo_dir / 'state' / 'delivery_spool'
    spooled_names = [p.name for p in spool_dir.iterdir()] if spool_dir.is_dir() else []
    peer_plan_ids = _read_peer_plan_ids(repo_dir)

    active_plan_ids = set()
    cycles_root = repo_dir / 'state' / 'tier_cycles'
    if cycles_root.is_dir():
        for cycle_json in sorted(cycles_root.glob('*/CYCLE.json')):
            cycle_dir = cycle_json.parent
            try:
                state = json.loads(cycle_json.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            steps = state.get('steps') if isinstance(state, dict) else None
            if not isinstance(steps, dict):
                continue
            plan_rel = (steps.get('plan') or {}).get('plan')
            if not isinstance(plan_rel, str) or not plan_rel:
                continue
            plan_path = (repo_dir / plan_rel).resolve()
            if not plan_path.is_relative_to(repo_dir):
                continue
            plan_id = plan_path.parent.name
            if not re.fullmatch(r'cloud-[0-9a-f]{16}', plan_id):
                continue
            handback_dir = repo_dir / 'docs' / 'handbacks' / plan_id
            if ((steps.get('deliver') or {}).get('state') == 'done'
                    or (handback_dir / 'LOCATION.json').is_file()
                    or any(name.startswith(plan_id) for name in spooled_names)):
                active_plan_ids.add(plan_id)
                continue

            stale = not plan_path.is_file()
            if not stale:
                try:
                    raw_plan = json.loads(plan_path.read_text(encoding='utf-8'))
                    if isinstance(raw_plan, dict) and not raw_plan.get('targets'):
                        stale = True
                except (OSError, ValueError):
                    pass
            if not stale:
                probe = run(
                    [str(venv_py), '-c',
                     'import sys; from pathlib import Path; from cygnus import cloud; '
                     'cloud.load_plan(Path(sys.argv[1]), Path(sys.argv[2]))',
                     str(repo_dir), str(plan_path)],
                    cwd=repo_dir, check=False, capture_output=True, text=True,
                )
                err = (probe.stderr or '') + (probe.stdout or '')
                stale = probe.returncode != 0 and ('version changed' in err or 'queue changed' in err)
            if not stale:
                active_plan_ids.add(plan_id)
                continue

            archive = repo_dir / 'state' / 'interrupted_stale' / f'{cycle_dir.name}-{stamp}'
            suffix = 1
            while archive.exists():
                suffix += 1
                archive = repo_dir / 'state' / 'interrupted_stale' / f'{cycle_dir.name}-{stamp}-{suffix}'
            archive.mkdir(parents=True, exist_ok=True)
            shutil.move(str(cycle_dir), str(archive / 'cycle'))
            run_dir = repo_dir / 'state' / 'cloud_runs' / plan_id
            if run_dir.is_dir():
                shutil.move(str(run_dir), str(archive / plan_id))
            if handback_dir.is_dir() and not (handback_dir / 'LOCATION.json').is_file():
                shutil.move(str(handback_dir), str(archive / 'handback'))
            retired.append(f'{cycle_dir.name} ({plan_id})')

    local_progress = repo_dir / 'state' / 'sweep_1000_progress_colab.json'
    if local_progress.is_file():
        try:
            completed_ids = _completed_plan_ids(json.loads(local_progress.read_text(encoding='utf-8')))
        except (OSError, ValueError):
            completed_ids = None
        if completed_ids is not None:
            for plan_file in sorted((repo_dir / 'state' / 'cloud_runs').glob('*/PLAN.json')):
                plan_id = plan_file.parent.name
                if not re.fullmatch(r'cloud-[0-9a-f]{16}', plan_id):
                    continue
                if plan_id in completed_ids or plan_id in active_plan_ids or plan_id in peer_plan_ids:
                    continue
                handback_dir = repo_dir / 'docs' / 'handbacks' / plan_id
                if (handback_dir / 'LOCATION.json').is_file() or any(n.startswith(plan_id) for n in spooled_names):
                    continue
                archive = repo_dir / 'state' / 'interrupted_stale' / f'orphan-{plan_id}-{stamp}'
                archive.mkdir(parents=True, exist_ok=True)
                shutil.move(str(plan_file.parent), str(archive / plan_id))
                if handback_dir.is_dir() and not (handback_dir / 'LOCATION.json').is_file():
                    shutil.move(str(handback_dir), str(archive / 'handback'))
                retired.append(f'orphan ({plan_id})')

    return retired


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


def _triage_drive_path(cygnus, rel):
    root = Path(cygnus).resolve()
    path = root / rel
    if not path.resolve().is_relative_to(root):
        raise ValueError('Triage Drive path must stay inside Cygnus/')
    return path


def restore_triage_state(repo_dir, cygnus, config):
    """Restore journals and the active batch's compact receipts."""
    local = Path(repo_dir) / 'state' / 't2_triage'
    drive_state = _triage_drive_path(cygnus, config['TRIAGE_STATE_REL'])
    local.mkdir(parents=True, exist_ok=True)
    drive_state.mkdir(parents=True, exist_ok=True)
    ledger = local / 't2_triage_ledger.json'
    progress = local / 't2_triage_progress.json'
    source_ledger = _triage_drive_path(cygnus, drive_state / ledger.name)
    checkpoint = json.loads(source_ledger.read_bytes()) if source_ledger.is_file() else None

    def restore_journal(src, dst, payload=None):
        temporary = dst.with_suffix('.restore')
        if payload is None:
            shutil.copy2(src, temporary)
        else:
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            shutil.copystat(src, temporary)
        temporary.replace(dst)

    if checkpoint is not None and 'checkpoint_progress' in checkpoint:
        if not ledger.is_file() or source_ledger.stat().st_mtime > ledger.stat().st_mtime:
            committed_progress = checkpoint.pop('checkpoint_progress')
            if committed_progress is not None:
                restore_journal(source_ledger, progress, committed_progress)
            else:
                progress.unlink(missing_ok=True)
            restore_journal(source_ledger, ledger, checkpoint)
    elif checkpoint is not None:
        source_progress = _triage_drive_path(cygnus, drive_state / progress.name)
        ledger_mtime = source_ledger.stat().st_mtime
        if (source_progress.is_file() and source_progress.stat().st_mtime <= ledger_mtime
                and (not progress.is_file() or source_progress.stat().st_mtime > progress.stat().st_mtime)):
            restore_journal(source_progress, progress)
        if not ledger.is_file() or ledger_mtime > ledger.stat().st_mtime:
            restore_journal(source_ledger, ledger)
    else:
        for stale in (ledger, progress, local / 'live_workers_t2_triage.json'):
            stale.unlink(missing_ok=True)
        shutil.rmtree(local / 'reports', ignore_errors=True)
    active = (json.loads(ledger.read_text(encoding='utf-8')).get('active') or {}) if ledger.is_file() else {}
    cycle = active.get('cycle', '')
    if re.fullmatch(r't2-triage-[A-Za-z0-9_-]+-b[0-9]+', cycle):
        source = _triage_drive_path(cygnus, f"{config['TRIAGE_STATE_REL']}/reports/{cycle}")
        if source.is_dir():
            for path in source.rglob('*'):
                if path.is_file() and path.suffix in {'.json', '.md', '.npz', '.csv'}:
                    rel = path.relative_to(source)
                    src = _triage_drive_path(cygnus, path.relative_to(Path(cygnus).resolve()))
                    dst = local / 'reports' / cycle / rel
                    if not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        temporary = dst.with_suffix('.restore')
                        shutil.copy2(src, temporary)
                        temporary.replace(dst)
    return local, drive_state


def triage_handback_paths(cygnus, config):
    """Add the actual Cygnus delivery locations recorded by the shard runner."""
    paths = list(config['TRIAGE_HANDBACKS_RELS'])
    shard_progress = _triage_drive_path(cygnus, f"{config['DRIVE_STATE_REL']}/sweep_1000_progress_colab.json")
    if shard_progress.is_file():
        data = json.loads(shard_progress.read_text(encoding='utf-8'))
        for batch in data.get('batches', []):
            location = batch.get('location')
            if (batch.get('exit_code') in (0, 75) and isinstance(location, str)
                    and re.fullmatch(r'(?:colab_runs|cloud_runs|handbacks)/[A-Za-z0-9_-]+', location)):
                paths.append(location)
    return [rel for rel in dict.fromkeys(paths) if _triage_drive_path(cygnus, rel).is_dir()]


def ensure_triage_spoc_index(repo_dir, cygnus, local, config, *, run=None):
    """Reuse a local or clean Drive index, or build the v7 index from MAST manifests."""
    import sqlite3
    from contextlib import closing

    db = local / 'spoc_lc.sqlite'
    scratch = os.environ.get('CYGNUS_SCRATCH')
    if not db.exists():
        local_cache = Path(scratch) / 'indexes/spoc_lc.sqlite' if scratch else None
        if local_cache and local_cache.is_file():
            db = local_cache
        else:
            for rel in (f"{config['TRIAGE_STATE_REL']}/spoc_lc.sqlite", 'indexes/spoc_lc.sqlite'):
                cached = _triage_drive_path(cygnus, rel)
                if cached.is_file():
                    # SQLite writes the WAL on the local filesystem.
                    temporary = db.with_suffix('.restore')
                    temporary.unlink(missing_ok=True)
                    shutil.copy2(cached, temporary)
                    wal = _triage_drive_path(cygnus, rel + '-wal')
                    if wal.is_file():
                        shutil.copy2(wal, db.with_suffix('.restore-wal'))
                    with closing(sqlite3.connect(temporary)) as conn:
                        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    temporary.replace(db)
                    break
    last = config['TRIAGE_SPOC_LAST_SECTOR']
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            covered = {row[0] for row in conn.execute('SELECT sector FROM manifests')}
        if covered:
            return db

    print(f'Building the local SPOC index from MAST sector manifests 1–{last}.', flush=True)
    command = (
        "import sqlite3, sys; from pathlib import Path; from cygnus.spoc_index import fetch_and_index_sectors; "
        "db = Path(sys.argv[1]); end = int(sys.argv[2]); "
        "print(fetch_and_index_sectors(range(1, end + 1), db_path=db), flush=True)"
    )
    build = db.with_suffix('.building')
    (run or _run_streamed)(['.venv/bin/python', '-c', command, str(build), str(last)], repo_dir)
    build.replace(db)
    return db


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    if (os.environ.get('COLAB_TPU_ADDR') or
            (shutil.which('nvidia-smi') and
             subprocess.run(['nvidia-smi'], check=False, capture_output=True).returncode == 0)):
        print('GPU or TPU runtime detected; Cygnus runs on CPU only, so a CPU runtime conserves quota.', flush=True)

    config = globals()['CONFIG']
    run_label = 'T2 triage' if config['MODE'] == 't2_triage' else f"shard {config['SHARD']}"
    print(f"Cygnus v7 shard runner {globals()['NOTEBOOK_REVISION']} ({run_label})", flush=True)

    from google.colab import drive
    drive.mount('/content/drive')

    CYGNUS_DIR = ensure_drive_cygnus('/content/drive/MyDrive', config['CYGNUS_FOLDER_ID'])
    if config['MODE'] == 't2_triage':
        REPO_DIR = ensure_checkout('/content/ad_astra', config['REPO_URL'], config['GIT_REF'])
        if not (REPO_DIR / 'tools/run_t2_triage.py').is_file():
            raise FileNotFoundError(f"tools/run_t2_triage.py is missing from {config['GIT_REF']}.")
        os.environ['CYGNUS_DRIVE'] = str(CYGNUS_DIR)
        run_setup(REPO_DIR)
        TRIAGE_LOCAL_DIR, DRIVE_STATE_DIR = restore_triage_state(REPO_DIR, CYGNUS_DIR, config)
        TRIAGE_SPOC_DB = ensure_triage_spoc_index(REPO_DIR, CYGNUS_DIR, TRIAGE_LOCAL_DIR, config)
        TRIAGE_HANDBACKS = triage_handback_paths(CYGNUS_DIR, config)
        print(f'T2 triage ready to read summaries in {len(TRIAGE_HANDBACKS)} Drive locations.', flush=True)
    else:
        DRIVE_STATE_DIR = CYGNUS_DIR / config['DRIVE_STATE_REL']
        (DRIVE_STATE_DIR / 'plans').mkdir(parents=True, exist_ok=True)
        PEER_PLANS_DIR = (CYGNUS_DIR / config['PEER_PLANS_REL']) if config.get('PEER_PLANS_REL') else None

        REPO_DIR = ensure_checkout('/content/ad_astra', config['REPO_URL'], config['GIT_REF'])
        if not (REPO_DIR / config['RECIPE']).is_file():
            raise FileNotFoundError(f"{config['RECIPE']} is missing from {config['GIT_REF']}.")

        run_setup(REPO_DIR)
        restored_plans, processed_targets = restore_state_from_drive(
            REPO_DIR, DRIVE_STATE_DIR, peer_plans_dir=PEER_PLANS_DIR,
        )
        retired = retire_stale_local_cycles(REPO_DIR)
        if retired:
            print(f'Retired stale interrupted state: {", ".join(retired)}', flush=True)
        print(
            f'Ready: restored {restored_plans} prior PLAN.json files '
            f'({processed_targets} completed targets so far on shard {config["SHARD"]}).',
            flush=True,
        )
