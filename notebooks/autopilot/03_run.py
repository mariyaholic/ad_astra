import hashlib
import os
import subprocess
from pathlib import Path


def build_tier_auto_argv(repo_dir, cfg):
    """Build the argument vector from validated notebook options."""
    python = str(Path(repo_dir) / '.venv/bin/python')
    argv = [python, '-m', 'cygnus.tier', 'auto', cfg['RECIPE'], '--env', 'colab',
            '--deliver', cfg['DELIVER'], '--workers', str(cfg['WORKERS'])]
    for key, flag in (('SCOUT', '--scout'), ('RUN_NAME', '--name')):
        if cfg.get(key) is not None:
            argv.extend([flag, cfg[key]])
    if cfg.get('CACHE_PATH') is not None:
        argv.extend(['--pull-cache', cfg['CACHE_PATH'], '--push-cache', cfg['CACHE_PATH']])
    argv.append('--cleanup' if cfg['CLEANUP'] else '--no-cleanup')
    return argv


def interpret_exit_code(code):
    """Translate the tier CLI exit code without losing the numeric result."""
    statuses = {0: 'delivered', 75: 'transient_retryable'}
    return {'exit_code': code, 'status': statuses.get(code, 'blocked')}


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    config = globals()['CONFIG']
    repo_dir = globals()['REPO_DIR']
    os.environ['CYGNUS_DRIVE'] = str(globals()['check_drive_cygnus']())
    # The runner uses the recipe stem and digest when no name is supplied.
    CYCLE_NAME = config['RUN_NAME']
    if CYCLE_NAME is None:
        recipe_path = (repo_dir / config['RECIPE']).resolve()
        recipe_digest = hashlib.sha256(recipe_path.read_bytes()).hexdigest()[:10]
        CYCLE_NAME = f'{recipe_path.stem}-{recipe_digest}'
    result = subprocess.run(build_tier_auto_argv(repo_dir, config), cwd=repo_dir, check=False)
    RUN_STATUS = interpret_exit_code(result.returncode)
    print(f"Cycle {CYCLE_NAME} exited with code {RUN_STATUS['exit_code']} ({RUN_STATUS['status']}).", flush=True)
