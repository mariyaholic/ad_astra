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


def _parse_shard(spec: str) -> tuple[int, int]:
    match = re.fullmatch(r"([0-9]+)/([0-9]+)", spec.strip())
    if not match:
        raise ValueError("--shard must be formatted as INDEX/TOTAL (for example 0/2 or 1/2)")
    idx, total = int(match.group(1)), int(match.group(2))
    if not 1 <= total <= 64 or not 0 <= idx < total:
        raise ValueError("--shard requires 1 <= TOTAL <= 64 and 0 <= INDEX < TOTAL")
    return idx, total


def _finite_float(value) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num and abs(num) != float("inf") else None


def _extract_public_targets(handback: str | None, cycle: str) -> list[dict]:
    if not isinstance(handback, str) or not re.fullmatch(r"docs/handbacks/cloud-[0-9a-f]{16}", handback):
        return []
    capsule = ROOT / handback
    hb_path, lin_path = capsule / "HANDBACK.json", capsule / "LINEAGE.json"
    if not hb_path.is_file() or not lin_path.is_file():
        return []
    try:
        hb = json.loads(hb_path.read_text(encoding="utf-8"))
        lin = json.loads(lin_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    hb_targets = hb.get("targets") if isinstance(hb, dict) else None
    lin_targets = lin.get("targets") if isinstance(lin, dict) else None
    if not isinstance(hb_targets, dict) or not isinstance(lin_targets, dict):
        return []
    extracted = []
    for slug, status_row in hb_targets.items():
        if not isinstance(status_row, dict) or status_row.get("status") != "completed":
            continue
        tier = status_row.get("earned")
        if tier not in {"T0", "T1", "T2", "T3", "closed"}:
            continue
        meta = lin_targets.get(slug)
        if not isinstance(meta, dict):
            continue
        ra = _finite_float(meta.get("ra_deg"))
        dec = _finite_float(meta.get("dec_deg"))
        name = meta.get("name")
        raw_tic = str(meta.get("tic") or "").removeprefix("TIC").strip()
        if not name or not raw_tic.isdigit() or ra is None or dec is None or not (0 <= ra < 360 and -90 <= dec <= 90):
            continue
        tic_int = int(raw_tic)
        extracted.append({
            "slug": slug,
            "name": str(name),
            "tic": tic_int,
            "batch": cycle,
            "ra_deg": round(ra, 6),
            "dec_deg": round(dec, 6),
            "frame": "ICRS",
            "epoch": "J2015.5",
            "tier": tier,
            "disposition": None,
            "time_scale": "BJD_TDB",
            "loc": None,
            "source_url": f"https://exofop.ipac.caltech.edu/tess/target.php?id={tic_int}",
            "depth_ppm": _finite_float(meta.get("depth_ppm")),
            "depth_err_ppm": None,
            "event_bjd": _finite_float(meta.get("t0_bjd")),
            "tmag": _finite_float(meta.get("tmag")),
            "period_days": _finite_float(meta.get("period_days")),
        })
    return extracted


def _retire_stale_cycle(root: Path, cycle: str) -> bool:
    """Archive an undelivered cycle whose saved PLAN.json fails code/queue checks on restart."""
    from cygnus import cloud, handback

    try:
        safe_cycle = handback.safe_id(cycle)
    except ValueError:
        return False
    cycle_dir = root / "state" / "tier_cycles" / safe_cycle
    cycle_json = cycle_dir / "CYCLE.json"
    if not cycle_json.is_file():
        return False
    try:
        state = json.loads(cycle_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    steps = state.get("steps") if isinstance(state, dict) else None
    if not isinstance(steps, dict):
        return False
    if (steps.get("deliver") or {}).get("state") == "done":
        return False
    plan_rel = (steps.get("plan") or {}).get("plan")
    if not isinstance(plan_rel, str) or not plan_rel:
        return False
    try:
        plan_path = cloud.inside(root, plan_rel)
    except ValueError:
        return False
    reason = None
    if not plan_path.is_file():
        reason = "saved PLAN.json is missing"
    else:
        try:
            plan = cloud.load_plan(root, plan_path)
        except ValueError as exc:
            msg = str(exc)
            if "version changed" in msg or "queue changed" in msg:
                reason = msg
            else:
                return False
        else:
            if isinstance(plan, dict) and "targets" in plan and not plan["targets"]:
                reason = "saved plan selected zero targets"
            elif isinstance(plan, dict) and isinstance(plan.get("config"), dict) and (
                os.environ.get("CYGNUS_SHARD_INDEX") or os.environ.get("CYGNUS_SHARD_TOTAL")
            ):
                try:
                    cur_shard = {
                        "index": int(os.environ.get("CYGNUS_SHARD_INDEX", "0")),
                        "total": int(os.environ.get("CYGNUS_SHARD_TOTAL", "1")),
                    }
                except ValueError:
                    cur_shard = None
                if cur_shard is not None and plan["config"].get("shard") != cur_shard:
                    reason = "shard assignment changed"
    if reason is None:
        return False
    plan_id = plan_path.parent.name
    if not re.fullmatch(r"cloud-[0-9a-f]{16}", plan_id):
        return False
    handback_dir = root / "docs" / "handbacks" / plan_id
    if (handback_dir / "LOCATION.json").is_file():
        return False
    spool_dir = root / "state" / "delivery_spool"
    if spool_dir.is_dir():
        handback_rel = handback_dir.relative_to(root).as_posix()
        if any(p.name.startswith(plan_id) for p in spool_dir.iterdir()):
            return False
        if any(spool_dir.glob(f"jobs/*/{handback_rel}")):
            return False
        for receipt in (*spool_dir.glob("jobs/*/JOB.json"), *spool_dir.glob("delivered/*.json")):
            try:
                row = json.loads(receipt.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(row, dict):
                continue
            ingest = row.get("ingest")
            if row.get("capsule") == plan_id or (isinstance(ingest, dict) and ingest.get("id") == plan_id):
                return False

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = root / "state" / "interrupted_stale" / f"{safe_cycle}-{stamp}"
    suffix = 1
    while archive.exists():
        suffix += 1
        archive = root / "state" / "interrupted_stale" / f"{safe_cycle}-{stamp}-{suffix}"
    archive.mkdir(parents=True, exist_ok=True)
    shutil.move(str(cycle_dir), str(archive / "cycle"))
    run_dir = root / "state" / "cloud_runs" / plan_id
    if run_dir.is_dir():
        shutil.move(str(run_dir), str(archive / plan_id))
    if handback_dir.is_dir() and not (handback_dir / "LOCATION.json").is_file():
        shutil.move(str(handback_dir), str(archive / "handback"))
    print(
        f"[{_utc()}] Retired stale interrupted cycle {safe_cycle} ({plan_id}: {reason}) "
        f"to {archive.relative_to(root).as_posix()}; starting a fresh plan.",
        file=sys.stderr,
        flush=True,
    )
    return True


def _run_batch(argv: list[str]) -> int:
    from cygnus import cloud, tier

    cycle = os.environ["CYGNUS_LIVE_CYCLE"]
    _retire_stale_cycle(ROOT, cycle)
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
    global PROGRESS_PATH
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recipe", default="cloud/sweep_1000_batch.yaml")
    ap.add_argument("--target-goal", type=int, default=1000)
    ap.add_argument("--max-batches", type=int, default=30)
    ap.add_argument("--start-batch", type=int, default=1,
                    help="starting batch index (use distinct ranges like 1 vs 101 across simultaneous runtimes)")
    ap.add_argument("--shard", default="0/1",
                    help="deterministic disjoint queue shard INDEX/TOTAL (e.g. 0/2 on cloud VM, 1/2 on Colab)")
    ap.add_argument("--progress-file", type=Path, help="override state/sweep_1000_progress.json path")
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
    try:
        shard_idx, shard_total = _parse_shard(args.shard)
    except ValueError as exc:
        ap.error(str(exc))
    if args.start_batch < 1:
        ap.error("--start-batch must be >= 1")
    if args.progress_file is not None:
        PROGRESS_PATH = args.progress_file.resolve()

    env = os.environ.copy()
    if args.live_workers_file is not None:
        env["CYGNUS_LIVE_WORKERS_PATH"] = str(args.live_workers_file.resolve())
    if shard_total > 1:
        env["CYGNUS_SHARD_INDEX"] = str(shard_idx)
        env["CYGNUS_SHARD_TOTAL"] = str(shard_total)
    else:
        env.pop("CYGNUS_SHARD_INDEX", None)
        env.pop("CYGNUS_SHARD_TOTAL", None)

    progress = _load_progress()
    progress["target_goal"] = args.target_goal
    if shard_total > 1:
        progress["shard"] = {"index": shard_idx, "total": shard_total}
    done_cycles = {b["cycle"] for b in progress["batches"] if b.get("exit_code") == 0}

    py = str(ROOT / ".venv" / "bin" / "python")
    if not Path(py).is_file():
        py = sys.executable

    batch_num = args.start_batch
    batches_attempted = 0
    consecutive_outages = 0
    while progress["processed_targets"] < args.target_goal and batches_attempted < args.max_batches:
        cycle = f"{args.prefix}{batch_num:02d}"
        batch_num += 1
        if cycle in done_cycles:
            continue
        batches_attempted += 1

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
        targets = _extract_public_targets((payload or {}).get("handback"), cycle) if proc.returncode == 0 else []

        combined_err = "\n".join(part for part in (proc.stderr.strip(), proc.stdout.strip()) if part)
        combined_low = combined_err.lower()
        if proc.returncode == 1 and ("no target selected" in combined_low or "no targets" in combined_low):
            print(f"[{_utc()}] Queue exhausted before {cycle}: {combined_err[-300:]}", flush=True)
            break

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
            "stderr_tail": combined_err[-500:] if proc.returncode != 0 else "",
        }
        if targets:
            entry["targets"] = targets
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
                f"[{_utc()}] {cycle} exited {proc.returncode} after {elapsed_s}s: {combined_err[-300:]}",
                flush=True,
            )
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
