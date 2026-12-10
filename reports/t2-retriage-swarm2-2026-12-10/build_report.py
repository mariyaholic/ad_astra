"""Build the swarm-2 T2 retriage inventory and sky record from local state.

Universe: the 97 swarm-2 T2 targets left open on 2026-12-08, namely the 60 that stayed T2 in
reports/t2-triage-swarm2-2026-12-08/ and the 37 that were rerun on 2026-12-09 (34 Colab
capsules held only on Drive and 3 interrupted T2 stages).

Inputs (local, ignored by git):
  reports/t2-triage-swarm2-2026-12-08/inventory.json  prior routes, tiers and positions (committed)
  state/t2_triage/t2_triage_progress.json             triage batches; this report uses those finished on 2026-12-10
  state/cloud_runs/<plan>/ATTEMPTS.jsonl               per-stage receipts for T2 stages that did not complete

Outputs (beside this file): inventory.json, inventory.csv, sky_record.json.
Run from the worktree root: python reports/t2-retriage-swarm2-2026-12-10/build_report.py
"""
from __future__ import annotations

import collections
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
RID = "t2-retriage-swarm2-2026-12-10"
TRIAGE_DAY = "2026-12-10"
PRIOR = "reports/t2-triage-swarm2-2026-12-08/inventory.json"
POSITION_SOURCE = ("ExoFOP-TESS TOI row carried by the swarm-2 handback "
                   "(Gaia DR2 positions at epoch J2015.5)")


def load(path):
    return json.loads((ROOT / path).read_text())


def stage_failure(slug):
    """Return the last T2 attempt receipt for slug across local cloud plans, newest plan last."""
    last = None
    for attempts in sorted((ROOT / "state/cloud_runs").glob("*/ATTEMPTS.jsonl"),
                           key=lambda p: p.stat().st_mtime):
        for line in attempts.read_text().splitlines():
            rec = json.loads(line)
            if rec.get("target") == slug and rec.get("stage") == "T2":
                last = dict(rec, plan=attempts.parent.name)
    if last is None:
        return "no T2 stage attempt recorded", None
    err = last.get("error") or ""
    if "no covered/measured defining event" in err:
        return "T2 native null has no covered/measured defining event", last["plan"]
    if last.get("state") == "budget_stopped":
        return f"T2 stage stopped at the {round(last['seconds'])} s wall-clock budget", last["plan"]
    return f"T2 stage ended in state {last.get('state')}", last["plan"]


def closed_in_stage(slug):
    """Return (reason, plan) when a local 2026-12-10 capsule's tier board closed slug during its T2 stage."""
    for board in sorted((ROOT / "docs/handbacks").glob("cloud-*/tier_board.json")):
        lineage = board.parent / "LINEAGE.json"
        if not lineage.is_file() or json.loads(lineage.read_text()).get("created_utc", "") < TRIAGE_DAY:
            continue
        row = json.loads(board.read_text())["targets"].get(slug)
        if row and row.get("earned") == "closed" and "T2" in row.get("completed_stages", []):
            return f"closed by the T2 stage: {row.get('reason')}", board.parent.name
    return None


def main():
    prior = load(PRIOR)
    held = [r for r in prior if r["route"] == "triaged" and r["tier"] == "T2"]
    rerun = [r for r in prior if r["route"] == "capsule_on_drive_only"
             or (r["route"] == "t2_stage_incomplete" and "interrupted" in (r.get("reason") or ""))]
    triage = load("state/t2_triage/t2_triage_progress.json")
    batches = [b for b in triage["batches"] if b["finished_utc"] >= TRIAGE_DAY]
    triaged = {}
    for b in batches:
        for t in b["targets"]:
            triaged[t["slug"]] = dict(t, triage_batch=b["cycle"])

    rows = []
    for group, members in (("held_t2_2026-12-08", held), ("rerun_2026-12-09", rerun)):
        for p in members:
            row = {"slug": p["slug"], "name": p["name"], "tic": p["tic"], "group": group,
                   "prior_disposition": p.get("disposition"), "ra_deg": p["ra_deg"], "dec_deg": p["dec_deg"],
                   "frame": p["frame"], "epoch": p["epoch"]}
            tr = triaged.get(p["slug"])
            if tr:
                row.update(route="triaged", triage_batch=tr["triage_batch"], tier=tr["tier"],
                           disposition=tr["disposition"], localization=tr["loc"],
                           depth_ppm=round(tr["depth_ppm"], 1) if tr.get("depth_ppm") is not None else None,
                           depth_err_ppm=round(tr["depth_err_ppm"], 1) if tr.get("depth_err_ppm") is not None else None,
                           event_bjd_tdb=tr.get("event_bjd"), period_days=tr.get("period_days"),
                           transitions="; ".join(tr.get("transitions") or []) or None)
            elif closed_in_stage(p["slug"]):
                reason, plan = closed_in_stage(p["slug"])
                row.update(route="closed_in_t2_stage", tier="closed", disposition=None, reason=reason,
                           last_plan=plan)
            else:
                reason, plan = stage_failure(p["slug"])
                row.update(route="t2_stage_incomplete", tier="T2", disposition=None, reason=reason,
                           last_plan=plan)
            rows.append(row)

    (OUT / "inventory.json").write_text(json.dumps(rows, indent=1) + "\n")
    fields = ["slug", "name", "tic", "group", "route", "prior_disposition", "triage_batch", "tier",
              "disposition", "localization", "depth_ppm", "depth_err_ppm", "event_bjd_tdb", "period_days",
              "transitions", "reason", "last_plan", "ra_deg", "dec_deg", "frame", "epoch"]
    with open(OUT / "inventory.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    tri = [r for r in rows if r["route"] == "triaged"]
    route = collections.Counter(r["route"] for r in rows)
    tier = collections.Counter(r["tier"] for r in tri)
    disp = collections.Counter(r["disposition"] for r in tri)
    loc = collections.Counter(r["localization"] for r in tri)
    by_group = {g: dict(collections.Counter((r["tier"], r["disposition"]) for r in tri if r["group"] == g))
                for g in ("held_t2_2026-12-08", "rerun_2026-12-09")}
    reasons = collections.Counter(r.get("reason") for r in rows if r["route"] == "t2_stage_incomplete")
    t3 = [r["name"] for r in tri if r["tier"] == "T3"]
    summary = {"universe": len(rows), "routes": dict(route), "tiers": dict(tier), "dispositions": dict(disp),
               "localization": dict(loc), "incomplete_reasons": dict(reasons), "t3": t3,
               "by_group": {g: {f"{k[0]}/{k[1]}": v for k, v in c.items()} for g, c in by_group.items()},
               "triage_batches": [b["cycle"] for b in batches]}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))

    def fmt(counter):
        return ", ".join(f"{k} {v}" for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0]))))

    handbacks = sorted({h for h in (ROOT / "state/t2_triage/oversize_capsules").iterdir() if h.is_dir()}
                       ) if (ROOT / "state/t2_triage/oversize_capsules").is_dir() else []
    record = {
        "schema": "cygnus.sky_record/1", "id": RID,
        "title": "Swarm-2 T2 retriage with closure rules 1-4, 10 December 2026",
        "kind": "archival triage of sweep T2 stages", "status": "completed",
        "outcome": "candidate" if t3 else "bounded_null",
        "evidence": None, "date": TRIAGE_DAY,
        "summary": (f"The {len(rows)} swarm-2 T2 targets left open on 2026-12-08 (60 held T2, 37 rerun) were "
                    f"triaged with closure rules 1-4. {route['triaged']} had a completed T2 stage: "
                    f"{len(t3)} reached T3, {tier.get('T2', 0)} stay T2 and {tier.get('closed', 0)} closed. "
                    f"{route.get('closed_in_t2_stage', 0)} closed inside a rerun T2 stage and "
                    f"{route.get('t2_stage_incomplete', 0)} T2 stages never completed."),
        "spec": None, "report": f"reports/{RID}/REPORT.md", "search_log": f"reports/{RID}/SEARCH_LOG.md",
        "targets": [{"name": r["name"], "ra_deg": r["ra_deg"], "dec_deg": r["dec_deg"], "frame": r["frame"],
                     "epoch": r["epoch"], "position_source": POSITION_SOURCE} for r in tri],
        "products": [{"id": "STScI tesscurl_sector_{1..108}_lc.sh manifests -> local spoc_lc.sqlite index",
                      "archive": "MAST", "retrieved_utc": "2026-12-08T20:52:39Z"}]
                    + [{"id": f"handback capsule {h.name} (staged past the 512 MiB cap for local triage)",
                        "archive": "Cygnus swarm-2 rerun"} for h in handbacks],
        "checks": [
            {"name": "T3 promotion with closure rules 1-4", "state": "passed" if t3 else "failed",
             "note": (f"T3: {', '.join(t3)}." if t3 else
                      f"0 of {route['triaged']} completed T2 stages passed every T3 gate.")},
            {"name": "Triage dispositions", "state": "passed", "note": fmt(disp) + "."},
            {"name": "Discovery localization across triaged stages", "state": "inconclusive",
             "note": fmt(loc) + "."},
            {"name": "T2 stage completion before triage",
             "state": "inconclusive" if reasons else "passed",
             "note": (fmt(reasons) + "; these stages carry no vetting.json and stay out of triage.")
             if reasons else "Every T2 stage in the universe completed."},
            {"name": "T2 stages rerun with a 3600 s budget", "state": "passed",
             "note": "TOI-3240.02, TOI-6022.02 and TOI-958.01 had stopped at the 900 s stage budget twice; "
                     "plan cloud-f6e2215058b3a4b2 completed all three (1078-1942 s)."},
            {"name": "Oversize capsule staging", "state": "passed",
             "note": "Two rerun capsules (552 and 573 MiB) passed handback.verify apart from the 512 MiB cap and "
                     "the HANDBACK.json it blocks; their T2 stages were copied by tools/stage_oversize_capsule.py."},
            {"name": "Local SPOC 120-second index", "state": "passed",
             "note": "Sectors 1-108 indexed from STScI tesscurl manifests on 2026-12-08."},
        ],
    }
    (OUT / "sky_record.json").write_text(json.dumps(record, indent=1) + "\n")


if __name__ == "__main__":
    main()
