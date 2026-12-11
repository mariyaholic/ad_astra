"""Phase every swarm-2 and 2026-11-27 T2 dip in its host TOI ephemeris and apply the suspected-EB rule.

Inputs (all committed): ``reports/t2-triage-swarm2-2026-12-08/inventory.csv``,
``reports/t2-t3-triage-2026-11-27/t2_v6_inventory.json`` and
``archive_toi_ephemerides.csv`` (NASA Exoplanet Archive ``toi`` table, retrieved 2026-12-11).
Outputs beside this file: ``phases.csv``, ``summary.json`` and ``sky_record.json``.

The phase, forecast bound and rule mirror ``cygnus.t2_triage.secondary_review`` with its
default thresholds; this script stays standalone so it runs without the light-curve stack.
"""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RID = HERE.name
MAX_PERIOD_DAYS, MIN_DEPTH_PPM, MAX_OFFSET = 4.0, 1000.0, 0.05
SWARM2 = ROOT / "reports/t2-triage-swarm2-2026-12-08/inventory.csv"
NOV27 = ROOT / "reports/t2-t3-triage-2026-11-27/t2_v6_inventory.json"


def number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def phase(mid, period, t0, period_err=None, t0_err=None):
    cycles = (mid - t0) / period
    sigma = None if period_err is None or t0_err is None else (t0_err + abs(round(cycles)) * period_err) / period
    return cycles % 1.0, sigma


def flagged(period, depth, ph, sigma, need_sigma=True):
    return (period < MAX_PERIOD_DAYS and depth is not None and depth >= MIN_DEPTH_PPM
            and abs(ph - 0.5) <= MAX_OFFSET and (sigma is not None and sigma <= MAX_OFFSET or not need_sigma))


def expected(rows, key="event_phase"):
    return {"n": len(rows), "near_half": sum(abs(r[key] - 0.5) <= MAX_OFFSET for r in rows),
            "near_zero": sum(min(r[key], 1 - r[key]) <= MAX_OFFSET for r in rows),
            "expected_by_chance": round(len(rows) * 2 * MAX_OFFSET, 1)}


def main():
    eph = {}
    for row in csv.DictReader((HERE / "archive_toi_ephemerides.csv").open()):
        eph[f"{float(row['toi']):.2f}"] = row
    out, swarm = [], []
    for row in csv.DictReader(SWARM2.open()):
        if row["route"] != "triaged":
            continue
        toi = row["name"].removeprefix("TOI-")
        e, mid, depth = eph.get(toi), number(row["event_bjd_tdb"]), number(row["depth_ppm"])
        if e is None or mid is None:
            continue
        period, t0 = float(e["pl_orbper"]), float(e["pl_tranmid"])
        ph, sigma = phase(mid, period, t0, number(e["pl_orbpererr1"]), number(e["pl_tranmiderr1"]))
        rec = {"inventory": "swarm-2 2026-12-08", "name": row["name"], "tic": row["tic"],
               "ra_deg": float(row["ra_deg"]), "dec_deg": float(row["dec_deg"]),
               "period_days": round(period, 6), "event_bjd_tdb": mid, "depth_ppm": depth,
               "event_phase": round(ph, 4), "phase_sigma": None if sigma is None else round(sigma, 4),
               "triage_state": row["disposition"], "localization": row["localization"],
               "suspected_eb": flagged(period, depth, ph, sigma)}
        swarm.append(rec)
    nov, nov27 = json.loads(NOV27.read_text())["targets"], []
    for t in nov:
        ev = t.get("best_event") or {}
        period, ph, depth = number(t.get("toi_period_days")), number(ev.get("toi_phase")), number(ev.get("depth_ppm"))
        if period is None or ph is None:
            continue
        nov27.append({"inventory": "v6 2026-11-27", "name": t["name"], "tic": t["tic"],
                      "ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"], "period_days": period,
                      "event_bjd_tdb": ev.get("mid_bjd"), "depth_ppm": None if depth is None else round(depth, 1), "event_phase": ph,
                      "phase_sigma": None, "triage_state": t.get("bucket"),
                      "localization": ev.get("diff_img_state"),
                      # The v6 inventory carries no ephemeris errors, so the forecast bound is not applied.
                      "suspected_eb": flagged(period, depth, ph, None, need_sigma=False)})
    for rows in (swarm, nov27):
        out.extend(sorted(rows, key=lambda r: (not r["suspected_eb"], r["period_days"])))
    fields = list(out[0])
    with (HERE / "phases.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(out)

    def split(rows):
        short = [r for r in rows if r["period_days"] < MAX_PERIOD_DAYS and (r["depth_ppm"] or 0) >= MIN_DEPTH_PPM]
        rest = [r for r in rows if r not in short]
        return {"all": expected(rows), "short_period_deep": expected(short), "rest": expected(rest),
                "suspected_eb": [r["name"] for r in rows if r["suspected_eb"]]}

    summary = {"rule": {"max_period_days": MAX_PERIOD_DAYS, "min_depth_ppm": MIN_DEPTH_PPM,
                        "max_half_phase_offset": MAX_OFFSET},
               "swarm2_2026_12_08": split(swarm), "v6_2026_11_27": split(nov27)}
    (HERE / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")

    s, v = summary["swarm2_2026_12_08"], summary["v6_2026_11_27"]
    flagged_rows = [r for r in out if r["suspected_eb"]]
    record = {
        "schema": "cygnus.sky_record/1", "id": RID,
        "title": "Secondary-eclipse audit of T2 dips on short-period hosts, 11 December 2026",
        "kind": "archival re-analysis of T2 triage inventories", "status": "completed",
        "outcome": "bounded_null", "evidence": None, "date": "2026-12-11",
        "summary": (f"Each triaged T2 dip was phased in its host TOI ephemeris. In the 2026-12-08 swarm-2 "
                    f"inventory {s['short_period_deep']['near_half']} of {s['short_period_deep']['n']} deep dips on "
                    f"hosts under {MAX_PERIOD_DAYS:g} d sit within {MAX_OFFSET} of phase 0.5 against "
                    f"{s['short_period_deep']['expected_by_chance']} expected; the other dips show no excess. "
                    f"The 2026-11-27 inventory shows no excess ({v['short_period_deep']['near_half']} of "
                    f"{v['short_period_deep']['n']} against {v['short_period_deep']['expected_by_chance']}). "
                    f"{len(s['suspected_eb'])} swarm-2 and {len(v['suspected_eb'])} 2026-11-27 host TOIs fire the "
                    "suspected eclipsing-binary rule; no dip moved toward T3."),
        "spec": None, "report": f"reports/{RID}/REPORT.md", "search_log": f"reports/{RID}/SEARCH_LOG.md",
        "targets": [{"name": r["name"], "ra_deg": r["ra_deg"], "dec_deg": r["dec_deg"], "frame": "ICRS",
                     "epoch": "J2015.5", "position_source": "ExoFOP-TESS TOI row carried by the T2 inventory"}
                    for r in flagged_rows],
        "products": [{"id": "NASA Exoplanet Archive toi table rows for the swarm-2 hosts (archive_toi_ephemerides.csv)",
                      "archive": "NASA Exoplanet Archive"}],
        "checks": [
            {"name": "Phase-0.5 excess on short-period deep dips (swarm-2)", "state": "failed",
             "reported_as": "secondary-eclipse contamination",
             "note": f"{s['short_period_deep']['near_half']} near phase 0.5 against "
                     f"{s['short_period_deep']['expected_by_chance']} expected; near phase 0: "
                     f"{s['short_period_deep']['near_zero']}."},
            {"name": "Phase-0.5 excess on the remaining dips (swarm-2)", "state": "passed",
             "note": f"{s['rest']['near_half']} of {s['rest']['n']} against {s['rest']['expected_by_chance']} expected."},
            {"name": "Phase-0.5 excess on short-period deep dips (2026-11-27)", "state": "passed",
             "note": f"{v['short_period_deep']['near_half']} of {v['short_period_deep']['n']} against "
                     f"{v['short_period_deep']['expected_by_chance']} expected; that inventory already routed "
                     "near-secondary dips to KNOWN_OR_SECONDARY."},
            {"name": "Secondary-eclipse depth and shape from the light curves", "state": "not_tested",
             "note": "The rule uses phase, period and depth only; no light curve was refolded."},
            {"name": "Phase forecast bound for the 2026-11-27 dips", "state": "not_tested",
             "note": "That inventory stores no ephemeris errors; its rule hits skip the bound."},
        ],
    }
    (HERE / "sky_record.json").write_text(json.dumps(record, indent=1) + "\n")


if __name__ == "__main__":
    main()
