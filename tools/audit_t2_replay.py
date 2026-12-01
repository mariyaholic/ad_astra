"""Compare the local T2 replay with the settled entries of a read-only Drive ledger."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from cygnus.fileio import sha256_file
from cygnus.skyrecord import validate
from cygnus.t2_triage import LEDGER_SCHEMA


def _next_test(result, event):
    timing = result["exact_event_time_prior_art"]
    if result["disposition"] == "closed_artifact_guard":
        return "Recheck the in-event quality bits and background shift in the identified discovery product."
    if timing.get("shifted_sequences"):
        return "Compare the offset sequence with published individual transit times and timing conventions."
    if result["diagnostics"]["reason"] in {"discovery_artifact_warning", "nonpositive_discovery_depth"}:
        return "Refit and inspect raw and corrected flux at every original screen epoch."
    if event.get("localization") != "passed" and result["prf"].get("preference") != "target_preferred":
        return "Localize the event with a calibrated difference image and an epoch-matched neighbor census."
    if not event.get("null_covered"):
        return "Measure coverage-matched null windows and injection recovery at the fitted duration."
    return "Resolve dilution and compare an independently covered predicted window against the reference ephemerides."


def summarize(ledger_path, historical_dir, replay_dir, target_table=None):
    ledger = json.loads(ledger_path.read_bytes())
    if ledger.get("schema") != LEDGER_SCHEMA:
        raise ValueError("Expected a version 1 T2 triage ledger")
    counts = Counter()
    stages = Counter()
    dispositions = Counter()
    reasons = Counter()
    prf = Counter()
    reviews = Counter()
    closures = []
    table = []
    morphology = Counter()
    for entry in ledger["targets"].values():
        target = entry["target"]
        tic = target["tic"]
        path = historical_dir / f"tic-{tic}.json"
        if sha256_file(path) != entry["result_sha256"]:
            raise ValueError(f"Historical receipt mismatch for TIC {tic}")
        old = json.loads(path.read_bytes())
        if old["target"] != target:
            raise ValueError(f"Historical identity mismatch for TIC {tic}")
        counts[target["tier"]] += 1
        if target["tier"] != "T2":
            continue
        folder = replay_dir / f"tic-{tic}"
        new = json.loads((folder / "TRIAGE.json").read_bytes())
        if new["target"]["tic"] != tic or new["from_tier"] != "T2":
            raise ValueError(f"Replay identity mismatch for TIC {tic}")
        if any(new["discovery"]["inputs"].get(k) != digest for k, digest in old["discovery"]["inputs"].items()):
            raise ValueError(f"Discovery source changed for TIC {tic}")
        sky = json.loads((folder / "sky_record.json").read_bytes())
        problems = validate(sky, folder)
        if problems:
            raise ValueError(f"Invalid replay sky record for TIC {tic}: {problems}")
        diag = new["diagnostics"]
        dispositions[new["disposition"]] += 1
        reasons[diag["reason"] or "none"] += 1
        stages["sectors_analyzed"] += diag["analyzed_sectors"]
        stages["targets_with_analyzed_sectors"] += int(diag["analyzed_sectors"] > 0)
        stages["guarded_independent_repeats"] += int(diag["guarded_repeat"])
        packet = new["prf"].get("packet")
        if packet and sha256_file(folder / packet["path"]) != packet["sha256"]:
            raise ValueError(f"Calibrated PRF packet mismatch for TIC {tic}")
        if packet:
            stages["calibrated_prf_packets"] += 1
        prf[new["prf"].get("preference", "inconclusive") if packet else "not_tested"] += 1
        for sector in new["held_out"]:
            for alias in sector.get("phase_diagnostics", {}).get("aliases", []):
                for key in ("odd_even", "shape", "secondary"):
                    if alias.get(key, {}).get("state", "not_tested") != "not_tested":
                        morphology[key] += 1
        ev = new["discovery"].get("best_event") or {}
        checks = ev.get("checks", {})
        failed = [name for name, state in checks.items() if state == "failed"]
        unresolved = [name for name, state in checks.items() if state in ("inconclusive", "not_tested")]
        table.append({"bucket": new.get("bucket"), "evidence_level": sky["evidence"],
                      "failed_discovery_checks": ",".join(failed), "unresolved_discovery_checks": ",".join(unresolved),
                      "localization": ev.get("localization"), "selection_reason": diag["reason"],
                      "next_test": _next_test(new, ev), "name": target["name"], "tic": tic,
                      "ra_deg": target.get("ra_deg"), "dec_deg": target.get("dec_deg"),
                      "frame": target.get("frame"), "epoch": target.get("epoch"),
                      "disposition": new["disposition"], "product": ev.get("product"),
                      "mid_bjd_tdb": ev.get("mid_bjd"), "depth_ppm": ev.get("depth_ppm"),
                      "depth_err_ppm": ev.get("depth_err_ppm"), "null_exceed": ev.get("null_exceed"),
                      "null_covered": ev.get("null_covered"), "guarded_repeat": diag["guarded_repeat"],
                      "unmet_gates": ",".join(diag["unmet_promotion_gates"]),
                      "report": str(folder / "REPORT.md"), "evidence": str(folder / "TRIAGE.json")})
        reviews[diag["exact_tic_timing"]] += 1
        if new["target"]["tier"] == "closed":
            closures.append({"tic": tic, "name": target["name"], "disposition": new["disposition"],
                             "receipt_sha256": sha256_file(folder / "TRIAGE.json")})
    if target_table and table:
        from cygnus.t2_triage import BUCKETS

        table.sort(key=lambda row: (row["disposition"] != "t2_held_inconclusive",
                                    BUCKETS.index(row["bucket"]) if row["bucket"] in BUCKETS else len(BUCKETS),
                                    row["tic"]))
        with target_table.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=table[0])
            writer.writeheader()
            writer.writerows(table)
    return {"historical_tiers": dict(counts), "replay_dispositions": dict(dispositions),
            "stage_b_reasons": dict(reasons), "measurements": dict(stages),
            "tested_sector_alias_diagnostics": dict(morphology), "prf_preferences": dict(prf), "exact_tic_timing": dict(reviews), "closures": closures}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("historical_receipts", type=Path)
    parser.add_argument("replay_receipts", type=Path)
    parser.add_argument("--target-table", type=Path, help="Write one row per replayed TIC in discovery priority order")
    args = parser.parse_args()
    print(json.dumps(summarize(args.ledger, args.historical_receipts, args.replay_receipts, args.target_table),
                     indent=2, sort_keys=True))
