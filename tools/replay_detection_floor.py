"""Replay the detection-floor closure on stored T2 triage results.

Reads the triage ledger and any number of TRIAGE.json files, keeps each file
whose bytes match the ledger's ``result_sha256`` for a target still held at T2,
and applies ``triage_gates.detection_floor_closure`` with the same inputs that
``t2_triage._triage_target`` passes. Prints one JSON line per target and a
summary; nothing is written.

    python tools/replay_detection_floor.py LEDGER.json TRIAGE.json [TRIAGE.json ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cygnus import triage_gates  # noqa: E402


def floor_inputs(result: dict) -> tuple[list, dict] | None:
    """Rebuild the rule's inputs from a stored result; None when triage would not run the rule."""
    discovery = result.get("discovery") or {}
    best = discovery.get("best_event")
    if best is None or (best.get("depth_ppm") or 0) <= 0:
        return None
    events = list(discovery.get("events") or [])
    known = {(ev.get("label"), ev.get("product")) for ev in events}
    revet = result.get("discovery_revet") or {}
    events += [ev for ev in revet.get("open_events") or []
               if isinstance(ev, dict) and (ev.get("label"), ev.get("product")) not in known]
    flags = {
        "repeated": bool((result.get("diagnostics") or {}).get("guarded_repeat")),
        "blocks_closure": bool((discovery.get("discovery_forensics") or {}).get("blocks_target_closure")),
        "revet_retryable": bool(revet.get("retryable")),
    }
    return events, flags


def replay(ledger: dict, paths) -> list[dict]:
    by_sha = {entry.get("result_sha256"): (key, entry) for key, entry in ledger["targets"].items()}
    rows = []
    for path in paths:
        blob = Path(path).read_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha not in by_sha:
            rows.append({"file": str(path), "state": "no_ledger_match", "sha256": sha})
            continue
        key, entry = by_sha[sha]
        target = entry.get("target") or {}
        row = {"key": key, "name": target.get("name"), "cycle": entry.get("cycle"),
               "ledger_disposition": target.get("disposition")}
        if target.get("tier") != "T2":
            rows.append({**row, "state": "not_held"})
            continue
        inputs = floor_inputs(json.loads(blob))
        if inputs is None:
            rows.append({**row, "state": "rule_not_run"})
            continue
        review = triage_gates.detection_floor_closure(inputs[0], **inputs[1])
        peak = max(review["open_dips"], key=lambda r: r["snr"], default=None)
        rows.append({**row, "state": review["state"], "reasons": review.get("reasons", []),
                     "peak_dip": peak and {"label": peak["label"], "snr": round(peak["snr"], 2)},
                     "combined_snr": review["combined"] and round(review["combined"]["snr"], 2),
                     "closed_event_closures": review["closed_event_closures"]})
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ledger", type=Path)
    parser.add_argument("results", type=Path, nargs="+")
    args = parser.parse_args(argv)
    rows = replay(json.loads(args.ledger.read_text()), args.results)
    for row in rows:
        print(json.dumps(row, sort_keys=True))
    print(json.dumps({"summary": dict(Counter(row["state"] for row in rows)), "files": len(rows)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
