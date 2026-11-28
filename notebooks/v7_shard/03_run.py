import json
import re
import shutil
import subprocess
import time
from pathlib import Path


def build_sweep_argv(repo_dir, config, progress_file):
    """Build the single-batch run_sweep_1000.py argv for this shard."""
    argv = [
        str(Path(repo_dir) / '.venv/bin/python'),
        'tools/run_sweep_1000.py',
        '--recipe', config['RECIPE'],
        '--prefix', config['PREFIX'],
        '--shard', config['SHARD'],
        '--start-batch', str(config['START_BATCH']),
        '--target-goal', str(config['TARGET_GOAL']),
        '--max-batches', '1',
        '--workers', str(config['WORKERS']),
        '--deliver', config['DELIVER'],
        '--progress-file', str(progress_file),
        '--outage-backoff-s', str(config['OUTAGE_BACKOFF_S']),
        '--max-consecutive-outages', str(config['MAX_CONSECUTIVE_OUTAGES']),
    ]
    if config['PURGE_HANDBACKS']:
        argv.append('--purge-handbacks')
    return argv


def _read_progress(path):
    path = Path(path)
    if not path.is_file():
        return {'processed_targets': 0, 'batches': []}
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'processed_targets': 0, 'batches': []}


def _done_cycles(progress):
    return {b['cycle'] for b in progress.get('batches', []) if isinstance(b, dict) and b.get('exit_code') == 0}


def sync_state_to_drive(repo_dir, drive_state_dir, progress_file):
    """Persist progress JSON and every local PLAN.json to Google Drive."""
    repo_dir = Path(repo_dir)
    drive_state_dir = Path(drive_state_dir)
    progress_file = Path(progress_file)
    plans_dst = drive_state_dir / 'plans'
    plans_dst.mkdir(parents=True, exist_ok=True)

    synced_plans = 0
    for src in sorted((repo_dir / 'state' / 'cloud_runs').glob('*/PLAN.json')):
        run_id = src.parent.name
        if not re.fullmatch(r'[A-Za-z0-9._-]+', run_id):
            continue
        dst = plans_dst / run_id / 'PLAN.json'
        if not dst.is_file() or dst.read_bytes() != src.read_bytes():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            synced_plans += 1

    if progress_file.is_file():
        dst_progress = drive_state_dir / 'sweep_1000_progress_colab.json'
        tmp_progress = drive_state_dir / 'sweep_1000_progress_colab.json.tmp'
        try:
            shutil.copy2(progress_file, tmp_progress)
            tmp_progress.replace(dst_progress)
        except OSError:
            shutil.copy2(progress_file, dst_progress)
            if tmp_progress.exists():
                tmp_progress.unlink(missing_ok=True)

    return synced_plans


def run_shard_loop(repo_dir, drive_state_dir, config, *, popen=subprocess.Popen, sleep_fn=time.sleep):
    """Run one batch at a time and persist state to Drive after each batch."""
    repo_dir = Path(repo_dir)
    drive_state_dir = Path(drive_state_dir)
    progress_file = repo_dir / 'state' / 'sweep_1000_progress_colab.json'
    argv = build_sweep_argv(repo_dir, config, progress_file)
    max_batches = config['MAX_BATCHES_PER_SESSION']
    batches_run = 0
    consecutive_outages = 0

    while max_batches == 0 or batches_run < max_batches:
        before = _read_progress(progress_file)
        if int(before.get('processed_targets') or 0) >= config['TARGET_GOAL']:
            print(f"Reached target goal ({before['processed_targets']}/{config['TARGET_GOAL']}).", flush=True)
            break
        done_before = _done_cycles(before)
        saw_exhausted = False

        proc = popen(argv, cwd=repo_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    print(line, end='', flush=True)
                    low = line.lower()
                    if 'queue exhausted' in low or 'no targets' in low:
                        saw_exhausted = True
            rc = proc.wait()
        finally:
            synced = sync_state_to_drive(repo_dir, drive_state_dir, progress_file)
            print(f'[Drive sync] persisted progress and {synced} new PLAN.json files.', flush=True)

        after = _read_progress(progress_file)
        done_after = _done_cycles(after)
        processed = int(after.get('processed_targets') or 0)

        if rc == 0:
            consecutive_outages = 0
            batches_run += 1
            if saw_exhausted or processed >= config['TARGET_GOAL'] or done_after == done_before:
                print(
                    f'Shard {config["SHARD"]} finished cleanly after {batches_run} session batch(es) '
                    f'({processed} total targets).',
                    flush=True,
                )
                break
        elif rc == 75:
            consecutive_outages += 1
            print(
                f'Upstream archive outage ({consecutive_outages}/{config["MAX_CONSECUTIVE_OUTAGES"]}).',
                flush=True,
            )
            if consecutive_outages >= config['MAX_CONSECUTIVE_OUTAGES']:
                print('Stopping after consecutive upstream outages; re-run when archives recover.', flush=True)
                break
            if config['OUTAGE_BACKOFF_S'] > 0:
                sleep_fn(config['OUTAGE_BACKOFF_S'])
        else:
            raise RuntimeError(f'run_sweep_1000.py exited with status {rc}')

    return _read_progress(progress_file)


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    FINAL_PROGRESS = run_shard_loop(globals()['REPO_DIR'], globals()['DRIVE_STATE_DIR'], globals()['CONFIG'])
