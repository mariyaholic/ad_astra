"""Poll sweep progress and run due T1 recovery batches."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

if __package__:
    from . import run_sweep_1000 as sweep
else:
    import run_sweep_1000 as sweep

ROOT = sweep.ROOT
_run_batch = sweep._run_batch
_STOP_EVENT = threading.Event()
_TEMPFAIL = 75


def _request_stop(_signum, _frame) -> None:
    _STOP_EVENT.set()


def _wait(seconds: int) -> None:
    _STOP_EVENT.wait(seconds)


def _clear_active_workers(workers_file: Path) -> None:
    from cygnus.fileio import atomic_write_json

    try:
        state = json.loads(workers_file.read_text(encoding="utf-8"))
        if isinstance(state, dict):
            state["workers"] = []
            atomic_write_json(workers_file, state)
    except (OSError, ValueError):
        # The recovery ledger can run without live telemetry.
        pass


def _load_progress(path: Path) -> dict:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        saved = {}
    return {
        "schema": "cygnus.sweep_progress/1",
        "started_utc": sweep._utc(),
        "processed_targets": 0,
        "tier_totals": {},
        "incomplete_total": 0,
        "batches": [],
        **saved,
    }


def _save_progress(path: Path, progress: dict) -> None:
    from cygnus.fileio import atomic_write_json

    progress["updated_utc"] = sweep._utc()
    atomic_write_json(path, progress)


def _next_batch_number(batches: list[dict]) -> int:
    return 1 + max(
        (int(match[1]) for batch in batches if (match := re.search(r"-b(\d+)$", batch["cycle"]))),
        default=0,
    )


def _has_spooled_handback(root: Path, capsule: Path) -> bool:
    from cygnus.tier import DELIVERY_SPOOL

    spool = root / DELIVERY_SPOOL
    if any(path.is_file() for path in spool.glob(f"{capsule.name}*")):
        return True
    if any(spool.glob(f"jobs/*/{capsule.relative_to(root).as_posix()}")):
        return True
    for receipt in (*spool.glob("jobs/*/JOB.json"), *spool.glob("delivered/*.json")):
        try:
            row = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(row, dict):
            continue
        ingest = row.get("ingest")
        if row.get("capsule") == capsule.name or (isinstance(ingest, dict) and ingest.get("id") == capsule.name):
            return True
    return False


def _retire_mismatched_cycle(root: Path, cycle: str, staged_recipe_path: Path) -> bool:
    """Archive an undelivered cycle with an obsolete recipe or an empty plan."""
    from cygnus import cloud, handback
    from cygnus.fileio import sha256_file
    from cygnus.storage import LOCATION_FILE

    cycle_dir = cloud.inside(root, f"state/tier_cycles/{handback.safe_id(cycle)}")
    try:
        state = json.loads((cycle_dir / "CYCLE.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return False
    steps = state.get("steps") if isinstance(state, dict) else None
    if not isinstance(steps, dict) or (steps.get("deliver") or {}).get("state") == "done":
        return False

    reason = "staged recipe changed" if state.get("recipe_sha256") != sha256_file(staged_recipe_path) else None
    plan_path = capsule = None
    if plan_rel := (steps.get("plan") or {}).get("plan"):
        try:
            plan_path = cloud.inside(root, plan_rel)
            plan_id = handback.safe_id(plan_path.parent.name)
            if plan_path != root / "state/cloud_runs" / plan_id / "PLAN.json":
                return False
            capsule = cloud.inside(root, f"{cloud.HANDBACK_BASE}/{plan_id}")
            if reason is None:
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
                if isinstance(plan, dict) and plan.get("targets") in ({}, []):
                    reason = "saved plan selected zero targets"
        except (FileNotFoundError, ValueError):
            return False

    if reason is None or (capsule is not None and (
        (capsule / LOCATION_FILE).exists() or _has_spooled_handback(root, capsule)
    )):
        return False

    stale = root / "state/interrupted_stale"
    stale.mkdir(parents=True, exist_ok=True)
    stamp = sweep._utc().replace(":", "")
    archive = Path(tempfile.mkdtemp(prefix=f"{cycle}-{stamp}-", dir=stale))
    shutil.move(cycle_dir, archive / "cycle")
    if plan_path is not None and plan_path.parent.is_dir():
        shutil.move(plan_path.parent, archive / plan_path.parent.name)
    if capsule is not None and capsule.is_dir():
        shutil.move(capsule, archive / "handback")
    print(f"[{sweep._utc()}] Retired {cycle} ({reason}) to {archive.relative_to(root).as_posix()}.",
          file=sys.stderr, flush=True)
    return True


def _stop_batch(proc: subprocess.Popen) -> None:
    with suppress(ProcessLookupError):
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        proc.wait()


def _launch_batch(args: argparse.Namespace, recipe: Path, cycle: str) -> subprocess.CompletedProcess[str]:
    py = ROOT / ".venv/bin/python"
    cmd = [
        str(py) if py.is_file() else sys.executable,
        str(Path(__file__).resolve()), "_batch", "auto", recipe.relative_to(ROOT).as_posix(),
        "--name", cycle,
        "--workers", str(args.workers),
        "--deliver", args.deliver,
        "--harness", "cloud-agent",
        "--cleanup",
    ]
    if args.spool_deliver:
        cmd.append("--spool-deliver")
    env = {
        **os.environ,
        "CYGNUS_LIVE_CYCLE": cycle,
        "CYGNUS_LIVE_WORKERS_PATH": str(args.live_workers_file.resolve()),
    }
    # The staged queue already contains the recovery selection.
    env.pop("CYGNUS_SHARD_INDEX", None)
    env.pop("CYGNUS_SHARD_TOTAL", None)
    # Capture output on disk so the child can write while the parent waits.
    with (tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stdout,
          tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stderr):
        with subprocess.Popen(cmd, cwd=ROOT, stdout=stdout, stderr=stderr, env=env,
                              start_new_session=os.name == "posix") as proc:
            while True:
                try:
                    proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if _STOP_EVENT.is_set():
                        _stop_batch(proc)
                        break
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout.read(), stderr.read())


def _recover(args: argparse.Namespace) -> int:
    from cygnus import t1_recovery

    queue = (ROOT / args.queue).resolve()
    base_recipe = (ROOT / args.recipe).resolve()
    progress_sources = args.progress_source or [ROOT / "state/sweep_1000_progress.json"]
    ledger = t1_recovery.load_ledger(args.ledger_file)
    progress = _load_progress(args.progress_file)
    if not args.progress_file.is_file():
        _save_progress(args.progress_file, progress)
    batch_number = _next_batch_number(progress["batches"])
    attempted = 0
    consecutive_outages = 0

    while not _STOP_EVENT.is_set() and (not args.max_batches or attempted < args.max_batches):
        ingested = sorted(args.ingest_dir.glob("*.progress.json")) if args.ingest_dir else []
        sources = [*progress_sources, *(path for path in ingested if path.is_file())]
        t1_recovery.discover_t1_targets(sources, queue, ledger)
        t1_recovery.save_ledger(args.ledger_file, ledger)
        entries = t1_recovery.select_due_batch(ledger, limit=args.batch_size)
        if not entries:
            if args.once:
                break
            _wait(args.poll_interval_s)
            continue

        if _STOP_EVENT.is_set():
            break
        cycle = f"{args.prefix}{batch_number:02d}"
        staged_recipe, _ = t1_recovery.stage_recovery_batch(ROOT, cycle, base_recipe, queue, entries)
        _retire_mismatched_cycle(ROOT, cycle, staged_recipe)
        if _STOP_EVENT.is_set():
            break
        attempted += 1
        print(f"[{sweep._utc()}] Starting {cycle} with {len(entries)} due targets.", flush=True)
        started = time.monotonic()
        proc = _launch_batch(args, ROOT / staged_recipe, cycle)
        elapsed_s = round(time.monotonic() - started, 1)

        streams = [stream.strip() for stream in (proc.stderr, proc.stdout) if stream.strip()]
        combined = "\n".join(streams).lower()
        diagnostics = "\n".join(stream[-250:] for stream in streams)
        if proc.returncode == 1 and ("no target selected" in combined or "no targets" in combined):
            _retire_mismatched_cycle(ROOT, cycle, staged_recipe)
            t1_recovery.discover_t1_targets(sources, queue, ledger)
            pending = [row["slug"] for row in entries if ledger["targets"][row["slug"]]["status"] == "pending"]
            if pending:
                t1_recovery.record_batch_outcome(
                    ledger, cycle, pending, targets=[], incomplete=pending, max_attempts=args.max_attempts,
                )
            t1_recovery.save_ledger(args.ledger_file, ledger)
            print(f"[{sweep._utc()}] Empty plan for {cycle}. {diagnostics}", flush=True)
            if args.once or attempted == args.max_batches:
                break
            _wait(args.poll_interval_s)
            continue

        payload = sweep._extract_json(proc.stdout)
        if payload is None or payload["cycle"] != cycle or proc.returncode not in (0, _TEMPFAIL):
            payload = {}
        if _STOP_EVENT.is_set() and not payload:
            break
        exit_code = proc.returncode
        if exit_code == 0 and not payload:
            exit_code = 1
            diagnostics = f"Missing result JSON for {cycle}. {diagnostics}".rstrip()

        counts = payload.get("counts", {})
        incomplete = payload.get("incomplete", [])
        handback = payload.get("handback")
        delivery = payload.get("delivery") or {}
        location = delivery.get("location") or delivery.get("spool_id")
        targets = sweep._extract_public_targets(handback, cycle) if payload else []
        batch_done = sum(int(value) for tier, value in counts.items() if tier != "incomplete")
        entry = {
            "cycle": cycle,
            "finished_utc": sweep._utc(),
            "elapsed_s": elapsed_s,
            "exit_code": proc.returncode,
            "counts": counts,
            "incomplete": incomplete,
            "handback": handback,
            "location": location,
            "spooled": args.spool_deliver,
            "stderr_tail": diagnostics if exit_code else "",
        }
        if targets:
            entry["targets"] = targets
        progress["batches"].append(entry)
        progress["processed_targets"] += batch_done
        progress["incomplete_total"] += len(incomplete)
        for tier, value in counts.items():
            progress["tier_totals"][tier] = progress["tier_totals"].get(tier, 0) + int(value)
        _save_progress(args.progress_file, progress)
        batch_number += 1

        if payload:
            t1_recovery.record_batch_outcome(
                ledger, cycle, [row["slug"] for row in entries], targets, incomplete,
                handback=handback, location=location, max_attempts=args.max_attempts,
            )
            t1_recovery.save_ledger(args.ledger_file, ledger)
            if (args.purge_handbacks and not args.spool_deliver and delivery.get("location")
                    and delivery.get("mode", args.deliver) == "drive" and delivery.get("ok", True)):
                sweep._purge_handbacks(handback)

        if exit_code:
            print(f"[{sweep._utc()}] {cycle} exited {exit_code} after {elapsed_s}s. {diagnostics}",
                  file=sys.stderr, flush=True)
        else:
            print(f"[{sweep._utc()}] Finished {cycle} in {elapsed_s}s with {batch_done} completed "
                  f"and {len(incomplete)} incomplete.", flush=True)
        if _STOP_EVENT.is_set():
            break
        if exit_code not in (0, _TEMPFAIL):
            return exit_code
        if batch_done == 0 and (incomplete or counts.get("incomplete") or exit_code == _TEMPFAIL):
            consecutive_outages += 1
            print(f"[{sweep._utc()}] Upstream outage in {cycle} "
                  f"({consecutive_outages}/{args.max_consecutive_outages}).", flush=True)
            if consecutive_outages >= args.max_consecutive_outages:
                return _TEMPFAIL
            if attempted != args.max_batches:
                _wait(args.outage_backoff_s)
        else:
            consecutive_outages = 0
            if batch_done == 0:
                if args.once:
                    break
                if attempted != args.max_batches:
                    _wait(args.poll_interval_s)

    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recipe", type=Path, default="cloud/t1_recovery_small.yaml")
    ap.add_argument("--queue", type=Path, default="campaigns/tess-sweep-1000/target_queue.csv")
    ap.add_argument("--progress-source", type=Path, action="append", help="sweep progress to discover T1 targets from")
    ap.add_argument("--ingest-dir", type=Path, help="poll for additional *.progress.json files")
    ap.add_argument("--ledger-file", type=Path, default=ROOT / "state/t1_recovery_ledger.json")
    ap.add_argument("--progress-file", type=Path, default=ROOT / "state/t1_recovery_progress.json")
    ap.add_argument("--live-workers-file", type=Path, default=ROOT / "state/live_workers_t1.json")
    ap.add_argument("--prefix", default="t1-recovery-v7-b", help="cycle prefix (ends in -b before the batch number)")
    ap.add_argument("--batch-size", type=int, default=5)
    ap.add_argument("--max-batches", type=int, default=0, help="maximum batches per invocation (0 for unlimited)")
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--deliver", default="drive", choices=("drive", "git", "auto"))
    ap.add_argument("--spool-deliver", action="store_true")
    ap.add_argument("--purge-handbacks", action="store_true")
    ap.add_argument("--once", action="store_true", help="exit when no batches are due")
    ap.add_argument("--poll-interval-s", type=int, default=300)
    ap.add_argument("--outage-backoff-s", type=int, default=120)
    ap.add_argument("--max-consecutive-outages", type=int, default=5)
    args = ap.parse_args(argv)
    for name in ("batch_size", "max_attempts", "workers", "max_consecutive_outages"):
        if getattr(args, name) < 1:
            ap.error(f"--{name.replace('_', '-')} must be positive")
    for name in ("max_batches", "poll_interval_s", "outage_backoff_s"):
        if getattr(args, name) < 0:
            ap.error(f"--{name.replace('_', '-')} must be nonnegative")

    from cygnus.handback import safe_id

    if not args.prefix.endswith("-b"):
        args.prefix = args.prefix.removesuffix("-") + "-b"
    try:
        safe_id(f"{args.prefix}01")
    except ValueError as exc:
        ap.error(str(exc))

    _STOP_EVENT.clear()
    previous_handlers = {sig: signal.signal(sig, _request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        _clear_active_workers(args.live_workers_file)
        return _recover(args)
    finally:
        _clear_active_workers(args.live_workers_file)
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_batch"]:
        raise SystemExit(_run_batch(sys.argv[2:]))
    raise SystemExit(main())
