"""Rank held T2 triage results and promote the week's top targets to T3 (weekly rank route).

Usage:
    python tools/run_t3_weekly.py RESULTS... --receipts-dir DIR [--week 2026-W50] [--quota 3]
                                  [--ledger state/t2_triage/t2_triage_ledger.json --apply]

``RESULTS`` are ``TRIAGE.json`` files or directories searched for them. The
receipt goes to ``DIR/t3-weekly-<week>.json``; earlier receipts in ``DIR``
stop a week from running twice and a target from being promoted twice.
Without ``--apply`` the ledger is not touched. See docs/T3_WEEKLY_PROMOTION.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cygnus import t3_weekly
from cygnus.fileio import atomic_write_json
from cygnus.ledger import now_utc


def _results(paths):
    for path in paths:
        files = sorted(path.rglob("TRIAGE.json")) if path.is_dir() else [path]
        for file in files:
            yield json.loads(file.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--receipts-dir", type=Path, required=True)
    parser.add_argument("--week", default=None, help="ISO week, e.g. 2026-W50 (default: current UTC week)")
    parser.add_argument("--quota", type=int, default=t3_weekly.DEFAULT_QUOTA)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--apply", action="store_true", help="Write the promotions into --ledger")
    args = parser.parse_args(argv)
    if args.apply and not args.ledger:
        parser.error("--apply requires --ledger")
    week = args.week or t3_weekly.iso_week()
    args.receipts_dir.mkdir(parents=True, exist_ok=True)
    prior = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.receipts_dir.glob("t3-weekly-*.json"))]
    receipt = t3_weekly.weekly_promotion(_results(args.results), week=week, quota=args.quota,
                                         prior_receipts=prior, utc=now_utc())
    out = args.receipts_dir / f"t3-weekly-{week}.json"
    if args.apply:
        ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
        receipt["applied_to_ledger"] = t3_weekly.apply_to_ledger(ledger, receipt)
        atomic_write_json(args.ledger, ledger)
    atomic_write_json(out, receipt)
    print(f"{week}: screened {receipt['screened']}, eligible {receipt['eligible']}, promoted "
          f"{len(receipt['promoted'])} -> {out}")
    for row in receipt["promoted"]:
        print(f"  #{row['rank']} {row['name']}: {row['passed_gates']}/9 strict gates, {row['failed_notes']} failed "
              f"note(s), S/N {row['rank_snr']:.2f} ({row['rank_source']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
