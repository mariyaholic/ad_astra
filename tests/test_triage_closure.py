"""Closure rules approved 2026-12-09: TESS self-refit, one-row match, duplicate dips, screen-dip guard."""
import pytest

from cygnus import t2_triage as triage
from cygnus import triage_closure as closure
from cygnus import triage_ephemeris as timing

TRUE_P, T0 = 2.657642, 2460000.30
CATALOG_P = 2.667242  # miscounted by one orbit across a two-year gap (TOI-4650.01 pattern)


def toi(**changes):
    row = {"toi": "4650.01", "disp": "PC", "period_days": CATALOG_P, "t0_bjd": T0, "depth_ppm": 11000.0,
           "duration_h": 2.9, "epoch_err_days": 0.0005, "period_err_days": 0.00001}
    return row | changes


def dip(mid, label, product="s1_lc.fits", depth=10000.0, duration=2.9, snr=12.0, **extra):
    return {"label": label, "product": product, "mid_bjd": mid, "duration_h": duration, "depth_ppm": depth,
            "depth_err_ppm": depth / snr, "snr": snr, "closure": None, "checks": {}, **extra}


def transits(cycles, period=TRUE_P, jitter=()):
    jitter = list(jitter) + [0.0] * len(cycles)
    return [dip(T0 + n * period + jitter[i] / 24, f"E{i}", product=f"s{n // 100}_lc.fits")
            for i, n in enumerate(cycles)]


def test_refit_closes_dips_of_a_drifted_catalogue_period():
    events = transits([250, 262, 270, 400], jitter=[0.1, -0.2, 0.05, 0.1])
    report = closure.self_refit_closures(events, [toi()])
    attempt = report["attempts"][0]
    assert attempt["state"] == "match"
    assert attempt["refit_period_days"] == pytest.approx(TRUE_P, abs=1e-4)
    assert abs(attempt["catalog_epoch_offset_h"]) < 1
    assert {c["label"] for c in report["closures"]} == {"E0", "E1", "E2", "E3"}
    closed = closure.apply_closures(events, report["closures"])
    assert all(ev["closure"] == "closed_known_ephemeris" for ev in closed)


def test_refit_needs_three_distinct_dips():
    report = closure.self_refit_closures(transits([250, 262]), [toi()])
    assert report["attempts"] == [] and report["closures"] == []


def test_refit_rejects_scattered_times():
    events = [dip(T0 + d, f"E{i}") for i, d in enumerate((700.13, 731.91, 755.47, 1060.71))]
    report = closure.self_refit_closures(events, [toi()])
    assert report["closures"] == []
    assert all(a["state"] == "no_match" for a in report["attempts"])


def test_refit_ignores_dips_whose_duration_disagrees_with_the_toi():
    # TOI-1987.01 pattern: 9-13 h dips against a ~2 h transit.
    events = [dict(ev, duration_h=11.0) for ev in transits([250, 262, 270, 400])]
    assert closure.self_refit_closures(events, [toi(duration_h=1.8)])["closures"] == []


def test_refit_must_land_on_the_catalogue_epoch():
    events = transits([250, 262, 270, 400])
    report = closure.self_refit_closures(events, [toi(t0_bjd=T0 + 0.4)])
    assert report["closures"] == []


def test_matched_refit_closes_a_wide_box_dip_inside_a_transit_window():
    events = transits([250, 262, 270]) + [dip(T0 + 300 * TRUE_P + 0.2 / 24, "SC1", duration=8.6, depth=7600.0)]
    report = closure.self_refit_closures(events, [toi()])
    assert "SC1" in {c["label"] for c in report["closures"]}
    assert report["attempts"][0]["n_events"] == 3


def test_weak_dips_cannot_define_the_refit_but_close_on_a_matched_transit():
    events = transits([250, 262, 270, 400])
    weak = [dict(ev, snr=2.0) for ev in events]
    assert closure.self_refit_closures(weak[:2] + events[2:3], [toi()])["closures"] == []
    events[3] = weak[3]
    report = closure.self_refit_closures(events, [toi()])
    assert report["attempts"][0]["n_events"] == 3
    assert "E3" in {c["label"] for c in report["closures"]}
    already = dict(events[0], closure="closed_gap_artifact")
    assert "E0" not in {c["label"] for c in closure.self_refit_closures([already, *events[1:]], [toi()])["closures"]}


def test_duplicate_dip_on_the_same_light_curve_inherits_the_closure():
    closed = dip(2460100.0, "E1", closure="closed_known_ephemeris")
    twin = dip(2460100.0 + 20 / 1440, "SC1")
    other_lc = dip(2460100.0, "SC2", product="other_lc.fits")
    far = dip(2460100.5, "SC3")
    events, inherited = closure.inherit_closures([closed, twin, other_lc, far])
    assert [ev["closure"] for ev in events] == ["closed_known_ephemeris", "closed_known_ephemeris", None, None]
    assert inherited[0]["from_label"] == "E1" and inherited[0]["offset_min"] == pytest.approx(20)


def ephemeris_source(**changes):
    row = dict.fromkeys(timing._COLUMNS["toi"], "0")
    row.update(tid="52", toi="3713.01", pl_trandurh="2", pl_tranmid="2459000", pl_orbper="5",
               pl_tranmiderr1="0.001", pl_tranmiderr2="-0.001", pl_orbpererr1="0.0001", pl_orbpererr2="-0.0001")
    return row | changes


def records(*rows):
    return {"toi": {"state": "passed", "rows": list(rows)}, "pscomppars": {"state": "passed", "rows": []}}


def event(mid):
    return {"product": "d.fits", "label": "E1", "mid_bjd": mid, "depth_ppm": 2000, "duration_h": 2}


def test_match_on_one_row_closes_despite_a_sibling_without_a_period():
    sibling = ephemeris_source(toi="3713.02", pl_orbper="", pl_trandurh="2")
    result = timing.assess_event(event(2459010), records(ephemeris_source(), sibling))
    assert result["state"] == "failed"


def test_sibling_without_a_period_alone_stays_inconclusive():
    sibling = ephemeris_source(toi="3713.02", pl_orbper="")
    assert timing.assess_event(event(2459012.5), records(sibling))["state"] == "inconclusive"


def test_match_with_a_partially_overlapping_sibling_stays_inconclusive():
    # A sibling whose forecast window partly overlaps the event can still own it.
    sibling = ephemeris_source(toi="3713.02", pl_tranmid="2459000.06", pl_orbper="5")
    result = timing.assess_event(event(2459010), records(ephemeris_source(), sibling))
    assert result["state"] == "inconclusive"


def test_screen_dip_guard_fills_untested_checks_and_rebuckets(monkeypatch):
    best = dip(2460100.0, "E1", snr=20.0, bucket="T3_PRIORITY_1", localization="passed",
               checks={"gap": "passed", "scattered_light": "passed", "background": "passed", "red_noise": "passed"})
    screen = dip(2460105.0, "SC1", snr=9.0, bucket="ARTIFACT_OR_WEAK", localization="not_tested",
                 checks={key: "not_tested" for key in triage.GUARD_CHECKS})
    target = {"tic": 7, "events": [best, screen], "catalog_tois": [], "best_event": best, "bucket": "T3_PRIORITY_1"}
    loaded = []

    def loader(product, sector, tgt):
        loaded.append(product)
        return object(), {"sha256": "abc"}

    monkeypatch.setattr(triage, "_discovery_guard", lambda lc, ev, seed=0, **kw: {"states": {
        "gap": "failed", "scattered_light": "passed", "background": "passed", "red_noise": "inconclusive"}})
    receipt = triage._apply_closure_rules(target, triage.Options(), loader)
    assert loaded == ["s1_lc.fits"]  # the best event keeps its own guard pass later
    guarded = next(ev for ev in target["events"] if ev["label"] == "SC1")
    assert guarded["checks"]["gap"] == "failed" and guarded["bucket"] == "ARTIFACT_OR_WEAK"
    assert guarded["period_eligible"] is False and guarded["closure"] is None
    assert receipt["screen_dip_guards"][0]["states"]["gap"] == "failed"
    assert target["best_event"]["label"] == "E1"


def test_closure_rules_stamp_requeues_a_parked_target_once():
    target = {"best_event": {"depth_ppm": 900, "closure": None, "period_eligible": True}, "tic": 7,
              "catalog_tois": [], "inputs": {}, "follow_held_out": False}
    caps = triage._triage_capabilities(target, triage.Options())
    assert caps["closure_rules"] == triage.CLOSURE_RULES
    entry = {"target": {"tier": "T2", "disposition": "t2_held_inconclusive"},
             "capabilities": dict(caps, closure_rules=0)}
    assert triage._triage_needs_retry(entry, caps)
    assert not triage._triage_needs_retry(dict(entry, capabilities=caps), caps)
