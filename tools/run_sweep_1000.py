"""Resumable multi-batch driver for automated T0 -> T1 -> T2 target sweeps (>= 1,000 targets)."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRESS_PATH = ROOT / "state" / "sweep_1000_progress.json"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_progress() -> dict:
    if PROGRESS_PATH.is_file():
        return json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
    return {
        "schema": "cygnus.sweep_progress/1",
        "started_utc": _utc(),
        "updated_utc": _utc(),
        "target_goal": 1000,
        "processed_targets": 0,
        "tier_totals": {},
        "incomplete_total": 0,
        "batches": [],
    }


def _save_progress(data: dict) -> None:
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    data["updated_utc"] = _utc()
    tmp = PROGRESS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(PROGRESS_PATH)


def _extract_json(stdout: str) -> dict | None:
    idx = stdout.rfind("{")
    while idx != -1:
        try:
            obj = json.loads(stdout[idx:])
            if isinstance(obj, dict) and "cycle" in obj:
                return obj
        except json.JSONDecodeError:
            pass
        idx = stdout.rfind("{", 0, idx)
    return None


def _purge_handbacks(handback: str | None) -> None:
    from cygnus.handback import report_slug

    if not isinstance(handback, str) or not re.fullmatch(r"docs/handbacks/cloud-[0-9a-f]{16}", handback):
        return
    capsule_id = Path(handback).name
    for path in (ROOT / "docs/handbacks" / capsule_id, ROOT / "reports" / report_slug(capsule_id)):
        if path.resolve() != path or not path.is_dir():
            continue
        try:
            shutil.rmtree(path)
        except OSError as exc:
            print(f"Could not purge {path.relative_to(ROOT)}: {exc}", file=sys.stderr, flush=True)


def _run_batch(argv: list[str]) -> int:
    from cygnus import cloud, tier

    cycle = os.environ["CYGNUS_LIVE_CYCLE"]
    deliver = tier.deliver_handback

    def tracked_delivery(root, capsule, **options):
        cloud._emit_worker_event(root, 0, cycle, "deliver")
        try:
            return deliver(root, capsule, **options)
        finally:
            cloud._emit_worker_event(root, 0, cycle, None)

    # The tier CLI owns packing, verification and delivery. Observe its actual delivery call.
    tier.deliver_handback = tracked_delivery
    try:
        return tier.main(argv)
    finally:
        tier.deliver_handback = deliver


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recipe", default="cloud/sweep_1000_batch.yaml")
    ap.add_argument("--target-goal", type=int, default=1000)
    ap.add_argument("--max-batches", type=int, default=30)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--deliver", default="drive", choices=("drive", "git", "auto"))
    ap.add_argument("--spool-deliver", action="store_true",
                    help="spool verified capsules locally so a separate spool-drain worker uploads to Drive")
    ap.add_argument("--purge-handbacks", action="store_true",
                    help="remove local handbacks and imported reports after verified Drive delivery")
    ap.add_argument("--live-workers-file", type=Path, help="override CYGNUS_LIVE_WORKERS_PATH")
    ap.add_argument("--prefix", default="sweep-1000-b")
    ap.add_argument("--outage-backoff-s", type=int, default=120,
                    help="seconds to sleep after a zero-completion batch before continuing")
    ap.add_argument("--max-consecutive-outages", type=int, default=5,
                    help="stop with exit code 75 after this many consecutive zero-completion batches")
    args = ap.parse_args(argv)

    env = os.environ.copy()
    if args.live_workers_file is not None:
        env["CYGNUS_LIVE_WORKERS_PATH"] = str(args.live_workers_file.resolve())

    progress = _load_progress()
    progress["target_goal"] = args.target_goal
    done_cycles = {b["cycle"] for b in progress["batches"] if b.get("exit_code") == 0}

    py = str(ROOT / ".venv" / "bin" / "python")
    if not Path(py).is_file():
        py = sys.executable

    batch_num = 1
    consecutive_outages = 0
    while progress["processed_targets"] < args.target_goal and batch_num <= args.max_batches:
        cycle = f"{args.prefix}{batch_num:02d}"
        batch_num += 1
        if cycle in done_cycles:
            continue

        started = time.monotonic()
        print(
            f"[{_utc()}] Starting {cycle} (processed so far: {progress['processed_targets']}/{args.target_goal})",
            flush=True,
        )
        cmd = [
            py, str(Path(__file__).resolve()), "_batch", "auto", args.recipe,
            "--name", cycle,
            "--workers", str(args.workers),
            "--deliver", args.deliver,
            "--harness", "cloud-agent",
            "--cleanup",
        ]
        if args.spool_deliver:
            cmd.append("--spool-deliver")
        proc = subprocess.run(cmd, check=False, cwd=ROOT, capture_output=True, text=True,
                              env={**env, "CYGNUS_LIVE_CYCLE": cycle})
        elapsed_s = round(time.monotonic() - started, 1)
        payload = _extract_json(proc.stdout)
        delivery = (payload or {}).get("delivery") or {}

        entry = {
            "cycle": cycle,
            "finished_utc": _utc(),
            "elapsed_s": elapsed_s,
            "exit_code": proc.returncode,
            "counts": (payload or {}).get("counts", {}),
            "incomplete": (payload or {}).get("incomplete", []),
            "handback": (payload or {}).get("handback"),
            "location": delivery.get("location") or delivery.get("spool_id"),
            "spooled": bool(args.spool_deliver),
            "stderr_tail": proc.stderr[-500:] if proc.returncode != 0 else "",
        }
        progress["batches"].append(entry)

        if proc.returncode == 0 and payload:
            batch_done = sum(int(v) for k, v in entry["counts"].items() if k != "incomplete")
            progress["processed_targets"] += batch_done
            for k, v in entry["counts"].items():
                progress["tier_totals"][k] = progress["tier_totals"].get(k, 0) + int(v)
            progress["incomplete_total"] += len(entry["incomplete"])
            done_cycles.add(cycle)
            _save_progress(progress)
            if (args.purge_handbacks and not args.spool_deliver and delivery.get("location")
                    and delivery.get("mode", args.deliver) == "drive"):
                _purge_handbacks(entry["handback"])
            print(
                f"[{_utc()}] Finished {cycle} in {elapsed_s}s: counts={entry['counts']}, "
                f"completed={batch_done}, incomplete={len(entry['incomplete'])}, "
                f"cumulative={progress['processed_targets']}/{args.target_goal}",
                flush=True,
            )
            if batch_done == 0 and not entry["incomplete"]:
                print(f"[{_utc()}] Queue exhausted after {cycle}.", flush=True)
                break
            if batch_done == 0 and entry["incomplete"]:
                consecutive_outages += 1
                print(
                    f"[{_utc()}] Upstream outage detected in {cycle} "
                    f"({consecutive_outages}/{args.max_consecutive_outages}): "
                    f"0 completed, {len(entry['incomplete'])} incomplete.",
                    flush=True,
                )
                if consecutive_outages >= args.max_consecutive_outages:
                    print(f"[{_utc()}] Stopping after {consecutive_outages} consecutive outage batches.", flush=True)
                    return 75
                if args.outage_backoff_s > 0:
                    print(f"[{_utc()}] Backing off {args.outage_backoff_s}s before next batch.", flush=True)
                    time.sleep(args.outage_backoff_s)
            else:
                consecutive_outages = 0
        else:
            _save_progress(progress)
            print(
                f"[{_utc()}] {cycle} exited {proc.returncode} after {elapsed_s}s: {proc.stderr[-300:]}",
                flush=True,
            )
            if proc.returncode == 1 and "no targets" in (proc.stdout + proc.stderr).lower():
                break
            if proc.returncode != 75:
                return proc.returncode
            time.sleep(15)

    _save_progress(progress)
    print(
        f"[{_utc()}] Sweep finished: processed={progress['processed_targets']}/{args.target_goal}, "
        f"tier_totals={progress['tier_totals']}, incomplete={progress['incomplete_total']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["_batch"]:
        raise SystemExit(_run_batch(sys.argv[2:]))
    raise SystemExit(main())
