import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def check_drive_cygnus(drive_root='/content/drive/MyDrive'):
    """Require the Cygnus directory at the mounted root."""
    cygnus = Path(drive_root).resolve() / 'Cygnus'
    if cygnus.is_symlink():
        raise ValueError('Cygnus/ must be a real directory, without a symbolic link')
    if not cygnus.is_dir():
        raise FileNotFoundError('Create Cygnus/ in My Drive and confirm it is visible in the Colab mount')
    return cygnus


def ensure_checkout(work_dir, repo_url, git_ref, run=subprocess.run):
    """Fetch the selected ref and use it as a detached checkout on the VM."""
    work_dir = Path(work_dir)
    git_dir = work_dir / '.git'
    if work_dir.is_symlink() or git_dir.is_symlink():
        raise ValueError('The Colab checkout must use real directories on the VM')

    tracked_changes = ''
    if git_dir.is_dir():
        origin = run(['git', 'remote', 'get-url', 'origin'], cwd=work_dir, check=True,
                     capture_output=True, text=True).stdout.strip()
        if origin != repo_url:
            raise ValueError('The checkout uses a different origin. Start a fresh runtime to change REPO_URL.')
        tracked_changes = run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=work_dir, check=True,
                              capture_output=True, text=True).stdout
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

    if tracked_changes:
        current, selected = run(['git', 'rev-parse', 'HEAD', f'{target}^{{commit}}'], cwd=work_dir, check=True,
                                capture_output=True, text=True).stdout.splitlines()
        if current != selected:
            raise RuntimeError('The checkout has tracked changes. Start a fresh Colab runtime or clean the checkout '
                               'before switching GIT_REF.')
    run(['git', 'checkout', '--detach', target], cwd=work_dir, check=True)
    return work_dir


def run_setup(repo_dir, run=subprocess.run):
    """Prepare the venv and show the environment and storage route."""
    run([sys.executable, 'tools/setup_cloud.py', '--ensure'], cwd=repo_dir, check=True)
    run(['.venv/bin/python', '-m', 'cygnus.tier', 'env'], cwd=repo_dir, check=True)
    run(['.venv/bin/python', '-m', 'cygnus.storage', 'where'], cwd=repo_dir, check=True)


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    if (os.environ.get('COLAB_TPU_ADDR') or
            (shutil.which('nvidia-smi') and
             subprocess.run(['nvidia-smi'], check=False, capture_output=True).returncode == 0)):
        raise RuntimeError('Switch to a Colab CPU runtime before running the notebook.')

    config = globals()['CONFIG']
    print(f"Cygnus autopilot {globals()['NOTEBOOK_REVISION']}", flush=True)
    REPO_DIR = ensure_checkout('/content/cygnus_autopilot', config['REPO_URL'], config['GIT_REF'])
    for option in ('RECIPE', 'SCOUT'):
        if config[option] is not None and not (REPO_DIR / config[option]).is_file():
            raise FileNotFoundError(f'{config[option]} is missing from the selected GIT_REF. Check {option} and GIT_REF.')

    from google.colab import drive

    drive.mount('/content/drive')
    CYGNUS_ROOT = check_drive_cygnus()
    os.environ['CYGNUS_DRIVE'] = str(CYGNUS_ROOT)
    os.environ['CYGNUS_SCRATCH'] = '/content/cygnus_autopilot_scratch'
    os.environ['CYGNUS_CACHE'] = '/content/cygnus_autopilot_scratch/product_cache'
    os.environ['CYGNUS_LEDGER'] = str(REPO_DIR / 'state/ledger.sqlite')
    run_setup(REPO_DIR)
