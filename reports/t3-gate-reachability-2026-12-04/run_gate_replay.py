"""Replay the committed Colab T2 export through T2 triage and measure T3 gate lift.

The export ``docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06`` stores each
completed T2 stage under ``campaigns/<slug>/``. Triage reads cloud capsules
with ``targets/<slug>/T2/``, so this script copies (never links) the four
stage inputs into a scratch capsule, indexes only the SPOC 120-s sector
manifests that TESScut lists for those targets, and runs one triage batch.

The baseline (gates before re-derivation) is recovered from each receipt:
a gate named in ``diagnostics.gate_sources`` was unmet under the frozen rules,
and a gate named in ``diagnostics.gate_conflicts`` passed under them.

    python reports/t3-gate-reachability-2026-12-04/run_gate_replay.py SCRATCH OUT.json
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
import sys
from pathlib import Path
from threading import Event

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from cygnus import spoc_index, t2_triage, triage_gates, triage_tesscut  # noqa: E402

EXPORT = ROOT / "docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06"


def build_capsule(scratch: Path) -> Path:
    handback = json.loads((EXPORT / "HANDBACK.json").read_text())
    capsule = scratch / "capsules" / handback["id"]
    if capsule.exists():
        shutil.rmtree(capsule)
    rows = {}
    skipped = {}
    for slug, status in handback["targets"].items():
        if status.get("status") != "completed" or status.get("earned") != "T2":
            continue
        source = EXPORT / "campaigns" / slug
        missing = [name for name in t2_triage.STAGE_FILES if not (source / name).is_file()]
        if missing:
            # Files over 1 MiB stayed in Drive at ingest; this replay does not substitute them.
            skipped[slug] = missing
            continue
        stage = capsule / "targets" / slug / "T2"
        for name in t2_triage.STAGE_FILES:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, stage / name)
        # The export keeps the stage's source spec, not SOURCE_ROW.json. Its first
        # target block was written from that catalogue row (cloud.py, spec_for), so
        # it supplies the TIC, position and catalogue ephemeris triage reads.
        spec_target = (yaml.safe_load((source / "SOURCE_SPEC.yaml").read_text()).get("targets") or [{}])[0]
        if not spec_target.get("tic"):
            skipped[slug] = ["SOURCE_SPEC.yaml target TIC"]
            shutil.rmtree(capsule / "targets" / slug)
            continue
        (stage / "SOURCE_ROW.json").write_text(json.dumps({**spec_target, "source": "SOURCE_SPEC.yaml targets[0]"}))
        rows[slug] = status
    # The export's LINEAGE.json lists slugs only; triage treats lineage as optional.
    (capsule / "HANDBACK.json").write_text(json.dumps({**handback, "targets": rows}))
    return capsule, skipped


def main(scratch: Path, out_file: Path):
    scratch.mkdir(parents=True, exist_ok=True)
    capsule, skipped = build_capsule(scratch)
    targets = t2_triage.discover_targets([capsule.parent])
    sectors = set()
    receipts = {}
    for target in targets:
        if target.get("ra_deg") is None:
            continue
        found = triage_tesscut.query_tesscut_sectors(target["ra_deg"], target["dec_deg"])
        receipts[target["slug"]] = {k: v for k, v in found.items() if k != "raw"}
        sectors.update(int(s) for s in found.get("sectors", []) if int(s) <= 108)
    db = scratch / "spoc_lc.sqlite"
    done = scratch / "spoc_index.done.json"
    if done.is_file() and set(json.loads(done.read_text())) >= {str(s) for s in sectors}:
        indexed = json.loads(done.read_text())  # reuse an index this script completed earlier
    else:
        indexed = spoc_index.fetch_and_index_sectors(sorted(sectors), db_path=db)
        done.write_text(json.dumps({str(k): v for k, v in indexed.items()}))
    state = scratch / "state"
    options = t2_triage.Options(run_prf=False, exhaustive=True, max_held_out_sectors=2, use_tesscut=False,
                                use_hlsp=False, use_external_archives=True, rederive_gates=True, use_gaia_dr4=True)
    t2_triage.run_batches(root=ROOT, handbacks_dirs=[capsule.parent], peer_plans_dir=None, spoc_db=db,
                          state_dir=state, progress_file=state / "progress.json",
                          workers_file=state / "workers.json", output_dir=state / "reports",
                          options=options, workers=3, batch_size=50, max_batches=1, run="gate-replay",
                          stop=Event(), notify=lambda _: None)
    docs = [json.loads(p.read_text()) for p in sorted((state / "reports").rglob("TRIAGE.json"))]
    rows = []
    for doc in docs:
        diag = doc.get("diagnostics", {})
        after = list(diag.get("unmet_promotion_gates") or [])
        lifted = sorted(diag.get("gate_sources") or {})
        conflicts = diag.get("gate_conflicts") or {}
        rows.append({"name": doc["target"]["name"], "tic": doc["target"]["tic"], "tier": doc["target"]["tier"],
                     "disposition": doc["disposition"], "unmet_before": sorted((set(after) | set(lifted)) - set(conflicts)),
                     "gate_conflicts": conflicts,
                     "unmet_after": after, "lifted": lifted, "gate_sources": diag.get("gate_sources"),
                     "gaia_dr4_state": diag.get("gaia_dr4_state"),
                     "crowding_census": (doc.get("crowding_census") or {}).get("note"),
                     "time_review": (doc.get("triage_time_review") or {}).get("note"),
                     "followup_null": (doc.get("followup_null_gate") or {}).get("note"),
                     "errors": doc.get("errors")})
    before = [{"target": {"name": r["name"]}, "diagnostics": {"unmet_promotion_gates": r["unmet_before"]}}
              for r in rows if r["unmet_after"] is not None]
    summary = {"export": EXPORT.name, "skipped_missing_inputs": skipped, "options": asdict(options),
               "sectors_indexed": {str(k): v for k, v in indexed.items()}, "tesscut_receipts": receipts,
               "targets": rows, "fleet_before": triage_gates.fleet_gate_lift(before),
               "fleet_after": triage_gates.fleet_gate_lift(docs)}
    out_file.write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps({"before": summary["fleet_before"], "after": summary["fleet_after"]}, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
