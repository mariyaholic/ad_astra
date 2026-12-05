"""Prior-art check for the held T2 targets nearest to T3.

Usage:
    python reports/t3-near-targets-2026-12-05/run_near_t3_prior_art.py LEDGER.json CACHE_DIR OUT.json

Reads a ``cygnus.t2_triage_ledger/1`` document (read-only), selects held T2
targets with at most ``MAX_UNMET`` unmet promotion gates, and for each one:

1. queries the ExoFOP target record and every same-TIC TOI row;
2. compares the event with each TOI's catalogue ephemeris (offset in hours and
   in units of the propagated catalogue forecast sigma) and depth ratio;
3. runs ``cygnus.triage_sg1.review``: SG1 mid-times, a refit of each TOI's
   ephemeris and the refit forecast at the event.

The ledger summary carries no event duration, so the TOI catalogue duration
stands in for both durations. That assumption is written to every row.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from cygnus import triage_external, triage_sg1, triage_gates
from cygnus.ledger import now_utc

MAX_UNMET = 5


def _f(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def main(ledger_path: str, cache_dir: str, out_path: str) -> int:
    ledger = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    queue = triage_gates.near_t3_queue(ledger.get("targets", {}), max_unmet=MAX_UNMET)
    rows = []
    for item in queue:
        target = ledger["targets"][item["key"]]["target"]
        tic, mid, depth = target.get("tic"), _f(target.get("event_bjd")), _f(target.get("depth_ppm"))
        receipt = triage_external.query_exofop_target(tic, Path(cache_dir), max_age_hours=24)
        data = receipt.get("data") or {}
        tois = [r for r in data.get("planet_parameters", []) if r.get("provider") == "toi"]
        catalogue = []
        for r in tois:
            p, t0 = _f(r.get("period_days")), _f(r.get("t0_bjd"))
            if not p or t0 is None or mid is None:
                continue
            n = round((mid - t0) / p)
            sigma = (_f(r.get("epoch_err_days")) or 0) + abs(n) * (_f(r.get("period_err_days")) or 0)
            offset = mid - (t0 + n * p)
            catalogue.append({"toi": r.get("toi"), "period_days": p, "cycle": n, "offset_h": offset * 24,
                              "forecast_sigma_h": sigma * 24,
                              "offset_over_sigma": abs(offset) / sigma if sigma > 0 else None,
                              "depth_ratio": depth / _f(r["depth_ppm"]) if depth and _f(r.get("depth_ppm")) else None,
                              "duration_h": _f(r.get("duration_h"))})
        duration = next((c["duration_h"] for c in catalogue if c["duration_h"]), None)
        event = {"mid_bjd": mid, "duration_h": duration, "depth_ppm": depth}
        sg1 = triage_sg1.review(event=event, exofop_receipt=receipt, cache_dir=Path(cache_dir))
        rows.append({
            "name": target.get("name"), "tic": tic, "unmet": item["unmet"], "disposition": target.get("disposition"),
            "event_bjd_tdb": mid, "event_depth_ppm": depth,
            "duration_assumption": "TOI catalogue duration used for the event (ledger summary has none)",
            "exofop": {k: receipt.get(k) for k in ("state", "endpoint", "retrieved_utc", "raw_sha256", "error")},
            "catalogue_comparison": catalogue,
            "sg1": sg1, "sg1_identity": triage_sg1.event_identity(sg1),
        })
    doc = {"schema": "cygnus.near_t3_prior_art/1", "generated_utc": now_utc(), "ledger": Path(ledger_path).name,
           "max_unmet": MAX_UNMET, "targets": rows}
    Path(out_path).write_text(json.dumps(doc, indent=2, default=float) + "\n", encoding="utf-8")
    for row in rows:
        ident = row["sg1_identity"]
        refits = [(e["toi"], (e.get("refit") or {}).get("state"), (e.get("event") or {}).get("state"))
                  for e in row["sg1"].get("ephemerides", [])]
        print(row["name"], len(row["unmet"]), "| SG1 obs", len(row["sg1"].get("observations", [])),
              "| refits", refits, "| match", ident["matches"])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
