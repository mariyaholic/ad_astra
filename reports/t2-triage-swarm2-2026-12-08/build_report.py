"""Build the swarm-2 T2 triage inventory and sky record from local state.

Inputs (local, ignored by git):
  state/sweep_progress_cloud.json        swarm-2 batch progress (sweep-1000-v7-b501..b602)
  state/t2_triage/t2_triage_progress.json triage batches; this report uses those finished on 2026-12-08
  state/cloud_runs/<plan>/ATTEMPTS.jsonl   per-stage attempt receipts for T2 stages that did not complete
  docs/handbacks/<plan>/                   handback capsules present in this worktree

Outputs (beside this file): inventory.json, inventory.csv, sky_record.json.
Run from the worktree root: python reports/t2-triage-swarm2-2026-12-08/build_report.py
"""
from __future__ import annotations

import collections
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
RID = "t2-triage-swarm2-2026-12-08"
TRIAGE_DAY = "2026-12-08"
POSITION_SOURCE = ("ExoFOP-TESS TOI row carried by the swarm-2 handback "
                   "(Gaia DR2 positions at epoch J2015.5)")


def load(path):
    return json.loads((ROOT / path).read_text())


PHASE_FIELDS = ("event_phase", "phase_sigma", "phase_reference_toi", "secondary_assessment",
                "suspected_eb_tois")


def main():
    sweep = load("state/sweep_progress_cloud.json")
    triage = load("state/t2_triage/t2_triage_progress.json")
    batches = [b for b in triage["batches"] if b["finished_utc"] >= TRIAGE_DAY]
    triaged = {t["slug"]: dict(t, triage_batch=b["cycle"],
                           diagnostics=(b.get("diagnostics") or {}).get(f"tic:{t['tic']}") or {})
               for b in batches for t in b["targets"]}

    rows = []
    for b in sweep["batches"]:
        hb = (b.get("handback") or "").rstrip("/").split("/")[-1]
        local = bool(hb) and (ROOT / "docs/handbacks" / hb).is_dir()
        for t in b.get("targets", []):
            if t["tier"] != "T2":
                continue
            row = {"slug": t["slug"], "name": t["name"], "tic": t["tic"], "sweep_batch": b["cycle"],
                   "handback": hb or None, "ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"],
                   "frame": t["frame"], "epoch": t["epoch"]}
            if t["slug"] in triaged:
                tr = triaged[t["slug"]]
                row.update(route="triaged", triage_batch=tr["triage_batch"], tier=tr["tier"],
                           disposition=tr["disposition"], localization=tr["loc"],
                           depth_ppm=round(tr["depth_ppm"], 1) if tr.get("depth_ppm") is not None else None,
                           depth_err_ppm=round(tr["depth_err_ppm"], 1) if tr.get("depth_err_ppm") is not None else None,
                           event_bjd_tdb=tr.get("event_bjd"), period_days=tr.get("period_days"),
                           # Batches from before the phase review carry no phase fields.
                           **{key: tr["diagnostics"].get(key) for key in PHASE_FIELDS})
            elif not local:
                row.update(route="capsule_on_drive_only", tier="T2", disposition=None)
            else:
                attempts = ROOT / "state/cloud_runs" / hb / "ATTEMPTS.jsonl"
                reason = "no T2 stage attempt recorded"
                if attempts.is_file():
                    mine = [json.loads(line) for line in attempts.read_text().splitlines()
                            if f'"{t["slug"]}"' in line and '"stage": "T2"' in line]
                    if mine:
                        err = mine[-1].get("error") or ""
                        reason = ("T2 native null has no covered/measured defining event"
                                  if "no covered/measured defining event" in err
                                  else "T2 stage interrupted before completion")
                row.update(route="t2_stage_incomplete", tier="T2", disposition=None, reason=reason)
            rows.append(row)

    (OUT / "inventory.json").write_text(json.dumps(rows, indent=1) + "\n")
    fields = ["slug", "name", "tic", "sweep_batch", "handback", "route", "triage_batch", "tier", "disposition",
              "localization", "depth_ppm", "depth_err_ppm", "event_bjd_tdb", "period_days", *PHASE_FIELDS, "reason",
              "ra_deg", "dec_deg", "frame", "epoch"]
    with open(OUT / "inventory.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    route = collections.Counter(r["route"] for r in rows)
    tri = [r for r in rows if r["route"] == "triaged"]
    tier = collections.Counter(r["tier"] for r in tri)
    disp = collections.Counter(r["disposition"] for r in tri)
    loc = collections.Counter(r["localization"] for r in tri)
    reasons = collections.Counter(r.get("reason") for r in rows if r["route"] == "t2_stage_incomplete")
    summary = {"t2_total": len(rows), "routes": dict(route), "triaged_tiers": dict(tier),
               "dispositions": dict(disp), "localization": dict(loc), "incomplete_reasons": dict(reasons),
               "triage_batches": [b["cycle"] for b in batches]}
    print(json.dumps(summary, indent=1))

    def fmt(counter):
        return ", ".join(f"{k} {v}" for k, v in sorted(counter.items(), key=lambda kv: -kv[1]))

    record = {
        "schema": "cygnus.sky_record/1", "id": RID,
        "title": "Swarm-2 T2-to-T3 triage, 8 December 2026",
        "kind": "archival triage of sweep T2 stages", "status": "completed", "outcome": "bounded_null",
        "evidence": None, "date": TRIAGE_DAY,
        "summary": (f"Swarm 2 (sweep-1000-v7-b501 to b602, 2002 targets) earned {len(rows)} T2 targets. "
                    f"{route['triaged']} completed T2 stages were triaged under unchanged gates: "
                    f"0 reached T3, {tier.get('T2', 0)} stay T2 and {tier.get('closed', 0)} closed. "
                    f"{route['t2_stage_incomplete']} T2 stages never completed and "
                    f"{route['capsule_on_drive_only']} sit in Colab capsules held only on Drive."),
        "spec": None, "report": f"reports/{RID}/REPORT.md", "search_log": f"reports/{RID}/SEARCH_LOG.md",
        "targets": [{"name": r["name"], "ra_deg": r["ra_deg"], "dec_deg": r["dec_deg"], "frame": r["frame"],
                     "epoch": r["epoch"], "position_source": POSITION_SOURCE} for r in tri],
        "products": [{"id": "STScI tesscurl_sector_{1..108}_lc.sh manifests -> local spoc_lc.sqlite index",
                      "archive": "MAST", "retrieved_utc": "2026-12-08T20:52:39Z"}]
                    + [{"id": f"handback capsule {h}", "archive": "Cygnus swarm-2 cloud run"}
                       for h in sorted({r["handback"] for r in tri})],
        "checks": [
            {"name": "T3 promotion under unchanged gates", "state": "failed",
             "note": f"0 of {route['triaged']} completed T2 stages passed every T3 gate."},
            {"name": "Triage dispositions", "state": "passed",
             "note": fmt(disp) + "."},
            {"name": "Discovery localization across triaged stages", "state": "inconclusive",
             "note": fmt(loc) + "."},
            {"name": "T2 stage completion before triage", "state": "inconclusive",
             "note": fmt(reasons) + "; these stages carry no vetting.json and stay out of triage."},
            {"name": "Colab batches b501-b515 T2 stages", "state": "not_tested",
             "note": f"{route['capsule_on_drive_only']} T2 targets; capsules sit under Drive Cygnus/colab_runs/ "
                     "and are absent from this worktree."},
            {"name": "Local SPOC 120-second index", "state": "passed",
             "note": "Sectors 1-108 indexed from STScI tesscurl manifests on 2026-12-08."},
        ],
    }
    (OUT / "sky_record.json").write_text(json.dumps(record, indent=1) + "\n")


if __name__ == "__main__":
    main()
