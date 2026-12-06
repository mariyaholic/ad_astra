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
    if config.get('SPOOL_DELIVER'):
        argv.append('--spool-deliver')
    if config['PURGE_HANDBACKS']:
        argv.append('--purge-handbacks')
    return argv


def sibling_token_dirs(drive_state_dir):
    """Other run-state folders under colab_runs/, then the Cygnus folder, for a token saved by an earlier swarm."""
    if not drive_state_dir:
        return []
    state = Path(drive_state_dir)
    runs = state.parent
    siblings = sorted(p for p in runs.glob('*_state') if p.is_dir() and p != state) if runs.is_dir() else []
    return [*siblings, runs.parent]


def resolve_relay_token(config, drive_state_dir, *, env=None, secret_getter=None, extra_dirs=()):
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
    for candidate_dir in (drive_state_dir, *extra_dirs):
        if not candidate_dir:
            continue
        token_file = Path(candidate_dir) / 'live_ingest_token.txt'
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
    relay_token = resolve_relay_token(config, drive_state_dir, secret_getter=secret_getter,
                                      extra_dirs=sibling_token_dirs(drive_state_dir))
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


def build_triage_argv(repo_dir, local, config, spoc_db, handback_paths, *, relay=False):
    """Build the unattended triage command with logical Cygnus handback locations."""
    argv = [
        str(Path(repo_dir) / '.venv/bin/python'), 'tools/run_t2_triage.py',
        '--run', 'v7', '--state-dir', str(local), '--spoc-db', str(spoc_db),
        '--batch-size', str(config['TRIAGE_BATCH_SIZE']), '--max-batches', str(config['TRIAGE_MAX_BATCHES']),
        '--workers', str(config['TRIAGE_WORKERS']),
        '--max-held-out-sectors', str(config['TRIAGE_MAX_HELD_OUT_SECTORS']),
        '--run-prf' if config['TRIAGE_RUN_PRF'] else '--no-prf',
    ]
    if config['TRIAGE_EXHAUSTIVE']:
        argv.append('--exhaustive')
    if not config.get('TRIAGE_USE_HLSP', True):
        argv.append('--no-hlsp')
    if config.get('TRIAGE_REVET_DISCOVERY', True) is False:
        argv.append('--no-revet-discovery')
    if config.get('TRIAGE_USE_TESSCUT', True) is False:
        argv.append('--no-tesscut')
    if config.get('TRIAGE_USE_EXTERNAL_ARCHIVES', True) is False:
        argv.append('--no-external-archives')
    for path in handback_paths:
        argv.extend(['--drive-handbacks-dir', path])
    if relay:
        argv.extend(['--relay-url', config['LIVE_RELAY_URL'], '--relay-peer', 'colab-t2-triage',
                     '--relay-interval', str(config['LIVE_RELAY_INTERVAL_S'])])
    return argv


def sync_triage_to_drive(local, drive_state, cygnus, *, live_ingest=False):
    """Publish a frozen checkpoint after verifying its target receipts on Drive."""
    import hashlib

    cygnus = Path(cygnus).resolve()
    drive_state = Path(drive_state)
    local = Path(local)

    def read(path):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def sha256(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1 << 20), b''):
                digest.update(chunk)
        return digest.hexdigest()

    def inside_cygnus(dst):
        if not dst.resolve().is_relative_to(cygnus):
            raise ValueError('Triage output path must stay inside Cygnus/')

    def publish(dst, expected, write):
        inside_cygnus(dst)
        if dst.is_file() and sha256(dst) == expected:
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        temp = dst.with_name(f'.{dst.name}.tmp')
        inside_cygnus(temp)
        try:
            write(temp)
            if sha256(temp) != expected:
                raise OSError(f'Drive mirror failed its SHA-256 check for {dst.name}')
            temp.replace(dst)
        finally:
            temp.unlink(missing_ok=True)

    def copy(src, dst, expected=None):
        if expected is not None or src.is_file():
            publish(dst, expected if expected is not None else sha256(src), lambda temp: shutil.copyfile(src, temp))

    def write_json_bytes(dst, data):
        if data is not None:
            publish(dst, hashlib.sha256(data).hexdigest(), lambda temp: temp.write_bytes(data))

    def receipt_digest(path, target, expected):
        data = read(path)
        if data is None or json.loads(data).get('target') != target:
            return None
        digest = hashlib.sha256(data).hexdigest()
        return digest if expected is None or digest == expected else None

    ledger_name = 't2_triage_ledger.json'
    progress_name = 't2_triage_progress.json'
    ledger_path = local / ledger_name
    # The runner replaces both journals atomically and writes progress before clearing the active batch.
    while True:
        ledger_bytes = read(ledger_path)
        progress_bytes = read(local / progress_name)
        if ledger_bytes == read(ledger_path):
            break
    ledger = json.loads(ledger_bytes) if ledger_bytes is not None else {}
    progress = json.loads(progress_bytes) if progress_bytes is not None else None

    receipts = {}

    def register(cycle, target, digest=None):
        tic = target.get('tic')
        key = target['slug'] if tic is None else str(tic)
        key_pattern = r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}' if tic is None else r'[1-9][0-9]{0,59}'
        if (not re.fullmatch(r't2-triage-[A-Za-z0-9_-]+-b[0-9]+', cycle)
                or not re.fullmatch(key_pattern, key)):
            raise ValueError('Invalid triage receipt path in frozen checkpoint')
        folder = f'slug-{key}' if tic is None else f'tic-{key}'
        rel = Path('reports', cycle, folder, 'TRIAGE.json')
        previous = receipts.get(rel)
        if previous is not None:
            registered_target, registered_digest = previous
            if registered_target != target or (
                    registered_digest is not None and digest is not None and registered_digest != digest):
                raise ValueError(f'Conflicting triage receipt registrations for {rel.as_posix()}')
            if digest is None:
                digest = registered_digest
        receipts[rel] = target, digest

    for batch in (progress or {}).get('batches', []):
        for target in batch.get('targets', []):
            register(batch['cycle'], target)
    active = ledger.get('active') or {}
    for target in active.get('results', {}).values():
        register(active['cycle'], target)
    for entry in ledger.get('targets', {}).values():
        for old in entry.get('history', []):
            register(old['cycle'], old['target'], old['result_sha256'])
        register(entry['cycle'], entry['target'], entry['result_sha256'])

    # Copy older slug receipts before their bare folders can be reused.
    for rel in sorted(receipts, key=lambda path: len(path.parent.name), reverse=True):
        target, expected = receipts[rel]
        src, dst = local / rel, drive_state / rel
        inside_cygnus(dst)
        source_on_drive = False
        if target.get('tic') is None:
            if receipt_digest(dst, target, expected) is not None:
                continue
            legacy_rel = rel.parent.with_name(target['slug']) / rel.name
            legacy_drive = drive_state / legacy_rel
            inside_cygnus(legacy_drive)
            for candidate in (src, local / legacy_rel, legacy_drive):
                digest = receipt_digest(candidate, target, expected)
                if digest is not None:
                    src, expected = candidate, digest
                    source_on_drive = candidate == legacy_drive
                    break
            else:
                raise OSError(f'Drive mirror cannot verify the checkpointed receipt {rel.as_posix()}')
        has_source = src.is_file()
        if expected is None:
            data = read(src if has_source else dst)
            if data is None or json.loads(data).get('target') != target:
                raise OSError(f'Drive mirror cannot verify the checkpointed receipt {rel.as_posix()}')
            expected = hashlib.sha256(data).hexdigest()
        if dst.is_file() and sha256(dst) == expected:
            continue
        if not has_source:
            raise OSError(f'Drive mirror cannot verify the checkpointed receipt {rel.as_posix()}')
        for artifact in sorted(src.parent.rglob('*')):
            if artifact != src and artifact.suffix in {'.json', '.md', '.npz', '.csv'}:
                if source_on_drive:
                    inside_cygnus(artifact)
                copy(artifact, dst.parent / artifact.relative_to(src.parent))
        copy(src, dst, expected)

    for batch in (progress or {}).get('batches', []):
        cycle = batch['cycle']
        if re.fullmatch(r't2-triage-[A-Za-z0-9_-]+-b[0-9]+', cycle):
            rel = Path('reports', cycle, 'BATCH.json')
            copy(local / rel, drive_state / rel)

    write_json_bytes(drive_state / progress_name, progress_bytes)
    workers = read(local / 'live_workers_t2_triage.json')
    write_json_bytes(drive_state / 'live_workers_t2_triage.json', workers)
    if live_ingest:
        write_json_bytes(cygnus / 'live_ingest/colab-t2-triage.progress.json', progress_bytes)
        write_json_bytes(cygnus / 'live_ingest/colab-t2-triage.workers.json', workers)
    if ledger_bytes is not None:
        # Restore uses the progress committed with this ledger after an interrupted mirror.
        ledger['checkpoint_progress'] = progress
        write_json_bytes(drive_state / ledger_name, json.dumps(ledger, ensure_ascii=False).encode('utf-8'))


def run_triage_loop(repo_dir, drive_state, local, cygnus, config, spoc_db, handback_paths, *,
                    popen=subprocess.Popen, secret_getter=None, sync=sync_triage_to_drive):
    """Stream the triage runner and persist its per-target and per-batch checkpoints."""
    local, repo_dir, cygnus_dir = Path(local), Path(repo_dir), Path(cygnus)
    extra_token_dirs = [cygnus_dir / config['DRIVE_STATE_REL'], cygnus_dir] if config.get('DRIVE_STATE_REL') else [cygnus_dir]
    extra_token_dirs += sibling_token_dirs(drive_state)
    token = resolve_relay_token(config, drive_state, secret_getter=secret_getter, extra_dirs=extra_token_dirs)
    relay = bool(config.get('LIVE_RELAY_URL') and token)
    if relay:
        print(
            f"[Live relay] streaming colab-t2-triage updates every {config['LIVE_RELAY_INTERVAL_S']}s to {config['LIVE_RELAY_URL']}.",
            flush=True,
        )
    elif config.get('LIVE_RELAY_URL'):
        print(
            '[Live relay] token not found (set Colab Secret CYGNUS_LIVE_INGEST_TOKEN or save '
            f"{config['TRIAGE_STATE_REL']}/live_ingest_token.txt or {config['DRIVE_STATE_REL']}/live_ingest_token.txt in Drive); running Drive-only.",
            flush=True,
        )
    argv = build_triage_argv(repo_dir, local, config, spoc_db, handback_paths, relay=relay)
    env = {**os.environ, 'MPLBACKEND': 'Agg', 'CYGNUS_DRIVE': str(cygnus)}
    if relay:
        env['CYGNUS_LIVE_INGEST_TOKEN'] = token
    proc = popen(argv, cwd=repo_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        if proc.stdout is not None:
            for line in proc.stdout:
                print(line, end='', flush=True)
                checkpoint = re.match(
                    r'^(?:Checkpointed [A-Za-z0-9_-]+ in|Completed) (t2-triage-[A-Za-z0-9_-]+-b[0-9]+) ',
                    line,
                )
                if checkpoint:
                    sync(local, drive_state, cygnus, live_ingest=config['TRIAGE_LIVE_INGEST'])
        rc = proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise
    finally:
        sync(local, drive_state, cygnus, live_ingest=config['TRIAGE_LIVE_INGEST'])
    if rc != 0:
        raise RuntimeError(f'run_t2_triage.py exited with status {rc}')
    return _read_progress(local / 't2_triage_progress.json')


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    if globals()['CONFIG']['MODE'] == 't2_triage':
        FINAL_PROGRESS = run_triage_loop(
            globals()['REPO_DIR'], globals()['DRIVE_STATE_DIR'], globals()['TRIAGE_LOCAL_DIR'],
            globals()['CYGNUS_DIR'], globals()['CONFIG'], globals()['TRIAGE_SPOC_DB'], globals()['TRIAGE_HANDBACKS'],
        )
    else:
        FINAL_PROGRESS = run_shard_loop(globals()['REPO_DIR'], globals()['DRIVE_STATE_DIR'], globals()['CONFIG'])
