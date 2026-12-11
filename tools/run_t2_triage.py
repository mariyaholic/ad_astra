"""Run resumable T2-to-T3 batches against verified handback summaries."""
from __future__ import annotations

import argparse
import os
import signal
from pathlib import Path
from threading import Event, Thread

for _thread_var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_thread_var, "1")

from cygnus import live_stream, t2_triage  # noqa: E402
from cygnus.config import scratch_dir  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="v7")
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--max-batches", type=int, default=0, help="0 drains the current inventory")
    parser.add_argument("--once", action="store_true", help="Run at most one batch")
    parser.add_argument("--workers", type=int, default=6)
    prf = parser.add_mutually_exclusive_group()
    prf.add_argument("--run-prf", dest="run_prf", action="store_true", default=True)
    prf.add_argument("--no-prf", dest="run_prf", action="store_false")
    parser.add_argument("--exhaustive", action="store_true", help="Consider every unresolved defining dip for Stage B")
    parser.add_argument("--no-hlsp", action="store_true",
                        help="Restrict held-out discovery to the local 120-second SPOC index")
    parser.add_argument("--no-revet-discovery", action="store_true",
                        help="Disable Stage A+ targeted discovery light-curve re-vetting")
    parser.add_argument("--no-tesscut", action="store_true",
                        help="Disable Stage C+ TESScut FFI pixel cutout fallback")
    parser.add_argument("--no-external-archives", action="store_true",
                        help="Disable Stage B+/D external archive and ephemeris checks")
    parser.add_argument("--max-held-out-sectors", type=int, default=4, choices=range(61))
    parser.add_argument("--top-inconclusive", type=int, default=4)
    parser.add_argument("--exofop-max-age-hours", type=float, default=24, help="0 refreshes the CSV")
    parser.add_argument("--keep-scratch", action="store_true", help="Retain downloaded FITS in the scratch directory")
    parser.add_argument("--handbacks-dir", type=Path, action="append", default=[])
    parser.add_argument("--peer-plans-dir", type=Path)
    parser.add_argument("--spoc-db", type=Path)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "state/t2_triage")
    parser.add_argument("--progress-file", type=Path)
    parser.add_argument("--workers-file", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--drive-handbacks-dir", action="append", default=[], metavar="CYGNUS_REL")
    parser.add_argument("--relay-url")
    parser.add_argument("--relay-token-file", type=Path)
    parser.add_argument("--relay-peer", default="colab-t2-triage")
    parser.add_argument("--relay-interval", type=int, default=5)
    parser.add_argument("--eb-max-period-days", type=float, default=t2_triage.Options.eb_max_period_days,
                        help="Suspected eclipsing binary: host TOI period below this (days)")
    parser.add_argument("--eb-min-depth-ppm", type=float, default=t2_triage.Options.eb_min_depth_ppm,
                        help="Suspected eclipsing binary: dip depth at least this (ppm)")
    parser.add_argument("--eb-max-half-phase-offset", type=float,
                        default=t2_triage.Options.eb_max_half_phase_offset,
                        help="Suspected eclipsing binary: dip within this phase of the TOI's phase 0.5")
    parser.add_argument("--bkg-implied-fail-fraction", type=float,
                        default=t2_triage.Options.bkg_implied_fail_fraction,
                        help="Background guard fails when the background-implied flux shift is at least this "
                             "fraction of the dip depth")
    parser.add_argument("--bkg-implied-inconclusive-fraction", type=float,
                        default=t2_triage.Options.bkg_implied_inconclusive_fraction,
                        help="Background guard is inconclusive from this fraction of the dip depth")
    parser.add_argument("--no-moving-object-lookup", action="store_true",
                        help="Skip the SkyBoT known-moving-object lookup on discovery dips")
    parser.add_argument("--moving-object-radius-arcsec", type=float,
                        default=t2_triage.Options.moving_object_radius_arcsec,
                        help="SkyBoT cone radius around the target at the dip time (arcsec)")
    args = parser.parse_args(argv)
    if args.relay_interval < 2:
        parser.error("--relay-interval must be at least 2 seconds")
    if args.relay_token_file and not args.relay_url:
        parser.error("--relay-token-file requires --relay-url")

    state_dir = args.state_dir.resolve()
    progress = args.progress_file or state_dir / "t2_triage_progress.json"
    workers = args.workers_file or state_dir / "live_workers_t2_triage.json"
    output = (args.output_dir or state_dir / "reports").resolve()
    spoc_db = args.spoc_db or scratch_dir("indexes") / "spoc_lc.sqlite"
    if not spoc_db.is_file():
        parser.error(f"SPOC index is missing at {spoc_db}; supply a local spoc_lc.sqlite via --spoc-db")
    handbacks = args.handbacks_dir or [ROOT / "docs/handbacks"]
    token = ""
    if args.relay_url:
        if args.relay_token_file:
            token = live_stream.load_ingest_token(args.relay_token_file)
        else:
            token = os.environ.get("CYGNUS_LIVE_INGEST_TOKEN", "").strip()
        if not token:
            parser.error("--relay-url requires --relay-token-file or CYGNUS_LIVE_INGEST_TOKEN")

    stop, stop_relay = Event(), Event()
    interrupted_by = None

    def request_stop(signum, _frame):
        nonlocal interrupted_by
        interrupted_by = signum
        stop.set()

    def send_update():
        try:
            return live_stream.push_peer_snapshot(
                args.relay_url, token, args.relay_peer, progress_path=progress,
                workers_path=workers, run=args.run, timeout=5,
            )
        except (OSError, ValueError):
            return False

    def relay():
        warned = False
        while not stop_relay.wait(args.relay_interval):
            ok = send_update()
            if not ok and not warned:
                print("Live relay temporarily unreachable.", flush=True)
            warned = not ok

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    relay_thread = None
    try:
        if args.drive_handbacks_dir and not stop.is_set():
            handbacks.extend(t2_triage.sync_drive_summaries(args.drive_handbacks_dir, state_dir / "handback_summaries"))
        if token:
            relay_thread = Thread(target=relay, daemon=True)
            relay_thread.start()
        batches = t2_triage.run_batches(
            root=ROOT, run=args.run, handbacks_dirs=handbacks, peer_plans_dir=args.peer_plans_dir,
            spoc_db=spoc_db, state_dir=state_dir, progress_file=progress, workers_file=workers,
            output_dir=output, batch_size=args.batch_size, max_batches=1 if args.once else args.max_batches,
            workers=args.workers, options=t2_triage.Options(
                run_prf=args.run_prf, exhaustive=args.exhaustive, max_held_out_sectors=args.max_held_out_sectors,
                top_inconclusive=args.top_inconclusive, purge_scratch=not args.keep_scratch, use_hlsp=not args.no_hlsp,
                revet_discovery=not args.no_revet_discovery, use_tesscut=not args.no_tesscut,
                use_external_archives=not args.no_external_archives,
                eb_max_period_days=args.eb_max_period_days, eb_min_depth_ppm=args.eb_min_depth_ppm,
                eb_max_half_phase_offset=args.eb_max_half_phase_offset,
                bkg_implied_fail_fraction=args.bkg_implied_fail_fraction,
                bkg_implied_inconclusive_fraction=args.bkg_implied_inconclusive_fraction,
                moving_object_lookup=not args.no_moving_object_lookup,
                moving_object_radius_arcsec=args.moving_object_radius_arcsec,
            ),
            stop=stop, exofop_max_age_hours=args.exofop_max_age_hours, notify=lambda text: print(text, flush=True),
        )
        if not batches and not stop.is_set():
            print("T2 triage queue exhausted.", flush=True)
        return 128 + interrupted_by if interrupted_by is not None else 0
    finally:
        if relay_thread is not None:
            stop_relay.set()
            relay_thread.join()
            send_update()
        for sig, prior in previous.items():
            signal.signal(sig, prior)


if __name__ == "__main__":
    raise SystemExit(main())
