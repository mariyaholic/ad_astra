import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path


def build_sweep_argv(repo_dir, config, progress_file, workers_file=None):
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
    if workers_file is not None:
        argv.extend(['--live-workers-file', str(workers_file)])
    if config['PURGE_HANDBACKS']:
        argv.append('--purge-handbacks')
    return argv


def resolve_relay_token(config, drive_state_dir, *, env=None, secret_getter=None):
    """Resolve the live relay bearer token without embedding it in logs or git."""
    direct = (config.get('LIVE_RELAY_TOKEN') or '').strip()
    if len(direct) >= 16:
        return direct
    env_map = os.environ if env is None else env
    from_env = (env_map.get('CYGNUS_LIVE_INGEST_TOKEN') or '').strip()
    if len(from_env) >= 16:
        return from_env
    if secret_getter is None:
        try:
            from google.colab import userdata
            secret_getter = userdata.get
        except Exception:
            secret_getter = None
    if secret_getter is not None:
        try:
            secret = (secret_getter('CYGNUS_LIVE_INGEST_TOKEN') or '').strip()
            if len(secret) >= 16:
                return secret
        except Exception:
            pass
    token_file = Path(drive_state_dir) / 'live_ingest_token.txt'
    if token_file.is_file():
        try:
            from_drive = token_file.read_text(encoding='utf-8').strip()
            if len(from_drive) >= 16:
                return from_drive
        except OSError:
            pass
    return ''


def push_live_update(repo_dir, config, token, progress_file, workers_file, *, run=subprocess.run):
    """Push sanitized progress and live worker state to the cloud SSE relay."""
    if not token or not config.get('LIVE_RELAY_URL'):
        return False
    env = os.environ.copy()
    env['CYGNUS_LIVE_INGEST_TOKEN'] = token
    cmd = [
        str(Path(repo_dir) / '.venv/bin/python'), '-m', 'cygnus.live_stream', 'push',
        '--url', config['LIVE_RELAY_URL'],
        '--peer', config['LIVE_RELAY_PEER'],
        '--run', 'v7',
        '--progress-file', str(progress_file),
        '--live-workers-file', str(workers_file),
    ]
    res = run(cmd, cwd=repo_dir, env=env, check=False, capture_output=True, text=True, timeout=15)
    return res.returncode == 0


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


def _completed_plan_ids(progress):
    ids = set()
    for row in progress.get('batches', []):
        if not isinstance(row, dict) or row.get('exit_code') != 0:
            continue
        handback = row.get('handback')
        if isinstance(handback, str) and re.fullmatch(r'docs/handbacks/cloud-[0-9a-f]{16}', handback):
            ids.add(Path(handback).name)
    return ids


def sync_state_to_drive(repo_dir, drive_state_dir, progress_file):
    """Persist progress JSON and completed local PLAN.json files to Google Drive."""
    repo_dir = Path(repo_dir)
    drive_state_dir = Path(drive_state_dir)
    progress_file = Path(progress_file)
    plans_dst = drive_state_dir / 'plans'
    plans_dst.mkdir(parents=True, exist_ok=True)
    completed_ids = _completed_plan_ids(_read_progress(progress_file))

    synced_plans = 0
    for src in sorted((repo_dir / 'state' / 'cloud_runs').glob('*/PLAN.json')):
        run_id = src.parent.name
        if not re.fullmatch(r'[A-Za-z0-9._-]+', run_id):
            continue
        if run_id not in completed_ids:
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


def run_shard_loop(repo_dir, drive_state_dir, config, *, popen=subprocess.Popen,
                   sleep_fn=time.sleep, push_fn=push_live_update, secret_getter=None):
    """Run one batch at a time, stream live worker updates, and persist state to Drive after each batch."""
    repo_dir = Path(repo_dir)
    drive_state_dir = Path(drive_state_dir)
    progress_file = repo_dir / 'state' / 'sweep_1000_progress_colab.json'
    workers_file = repo_dir / 'state' / 'live_workers_colab.json'
    argv = build_sweep_argv(repo_dir, config, progress_file, workers_file=workers_file)
    relay_token = resolve_relay_token(config, drive_state_dir, secret_getter=secret_getter)
    stop_relay = threading.Event()
    relay_thread = None

    if relay_token and config.get('LIVE_RELAY_URL'):
        print(
            f"[Live relay] streaming {config['LIVE_RELAY_PEER']} updates every "
            f"{config['LIVE_RELAY_INTERVAL_S']}s to {config['LIVE_RELAY_URL']}.",
            flush=True,
        )

        def _relay_worker():
            warned = False
            while not stop_relay.wait(config['LIVE_RELAY_INTERVAL_S']):
                try:
                    ok = push_fn(repo_dir, config, relay_token, progress_file, workers_file)
                    if ok:
                        warned = False
                    elif not warned:
                        print('[Live relay] relay push returned non-200; will keep retrying.', flush=True)
                        warned = True
                except Exception:
                    if not warned:
                        print('[Live relay] relay temporarily unreachable; will keep retrying.', flush=True)
                        warned = True

        relay_thread = threading.Thread(target=_relay_worker, daemon=True)
        relay_thread.start()
    else:
        print(
            '[Live relay] token not found (set Colab Secret CYGNUS_LIVE_INGEST_TOKEN or save '
            f"{config['DRIVE_STATE_REL']}/live_ingest_token.txt in Drive); running Drive-only.",
            flush=True,
        )

    max_batches = config['MAX_BATCHES_PER_SESSION']
    batches_run = 0
    consecutive_outages = 0

    try:
        while max_batches == 0 or batches_run < max_batches:
            before = _read_progress(progress_file)
            if int(before.get('processed_targets') or 0) >= config['TARGET_GOAL']:
                print(f"Reached target goal ({before['processed_targets']}/{config['TARGET_GOAL']}).", flush=True)
                break
            done_before = _done_cycles(before)
            saw_exhausted = False

            sweep_env = {**os.environ, 'MPLBACKEND': 'Agg'}
            proc = popen(argv, cwd=repo_dir, env=sweep_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            try:
                if proc.stdout is not None:
                    for line in proc.stdout:
                        print(line, end='', flush=True)
                        low = line.lower()
                        if 'queue exhausted' in low or 'no targets' in low or 'no target selected' in low:
                            saw_exhausted = True
                rc = proc.wait()
            finally:
                synced = sync_state_to_drive(repo_dir, drive_state_dir, progress_file)
                print(f'[Drive sync] persisted progress and {synced} new PLAN.json files.', flush=True)
                if relay_token and config.get('LIVE_RELAY_URL'):
                    try:
                        push_fn(repo_dir, config, relay_token, progress_file, workers_file)
                    except Exception:
                        pass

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
    finally:
        stop_relay.set()
        if relay_thread is not None:
            relay_thread.join(timeout=2)

    return _read_progress(progress_file)


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    FINAL_PROGRESS = run_shard_loop(globals()['REPO_DIR'], globals()['DRIVE_STATE_DIR'], globals()['CONFIG'])
