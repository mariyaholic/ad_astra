import json

import pytest

from cygnus import t3_weekly as weekly
from cygnus import triage_gates
from cygnus.campaign import tiers

UTC = "2026-12-11T00:00:00+00:00"


def _doc(tic, *, unmet=(), snr=6.0, events=None, tier="T2", conflicts=None, checks=None, loc="inconclusive"):
    best = {"label": "E1", "depth_ppm": 600.0 * snr / 6, "depth_err_ppm": 100.0, "snr": snr, "mid_bjd": 2460000.0,
            "duration_h": 2.0, "checks": checks or {}}
    return {"schema": "cygnus.t2_triage_target/1",
            "target": {"tic": tic, "slug": f"toi-{tic}-01", "name": f"TOI-{tic}.01", "tier": tier, "loc": loc,
                       "batch": "t2-triage-v7-b40"},
            "transitions": [{"utc": "2026-12-10T00:00:00+00:00"}],
            "discovery": {"best_event": best, "events": events if events is not None else [best]},
            "diagnostics": {"unmet_promotion_gates": list(unmet), "gate_conflicts": conflicts or {}}}


def _ev(label, mid, depth, err, duration=2.0, **extra):
    return {"label": label, "mid_bjd": mid, "depth_ppm": depth, "depth_err_ppm": err, "duration_h": duration, **extra}


def test_rank_orders_by_passed_gates_then_failed_notes_then_snr():
    docs = [
        _doc(1, unmet=["crowding", "localization", "guarded_independent_repeat"], snr=9),
        _doc(2, unmet=["guarded_independent_repeat"], snr=5),
        _doc(3, unmet=["guarded_independent_repeat"], snr=7, checks={"background": "failed"}),
        _doc(4, unmet=["guarded_independent_repeat"], snr=6),
    ]
    receipt = weekly.weekly_promotion(docs, week="2026-W50", quota=3, utc=UTC)
    assert [row["tic"] for row in receipt["promoted"]] == [4, 2, 3]
    assert [row["rank"] for row in receipt["promoted"]] == [1, 2, 3]
    assert receipt["eligible"] == 4 and receipt["ranked"][-1]["key"] == "tic:1"


def test_failed_checks_become_notes_and_evidence_stays_unverified():
    doc = _doc(5, unmet=["clean_discovery_null"], conflicts={"clean_discovery_null": "triage null 2/50"},
               checks={"red_noise": "failed", "gap": "inconclusive"}, loc="failed")
    row = weekly.weekly_promotion([doc], week="2026-W50", quota=1, utc=UTC)["promoted"][0]
    assert row["tier"] == "T3" and row["disposition"] == "promoted_t3_weekly"
    assert row["evidence"] == "Unverified lead" and row["strict_gates_passed"] is False
    states = {(n["check"], n["state"]) for n in row["notes"]}
    assert {("clean_discovery_null", "failed"), ("discovery red_noise", "failed"), ("discovery gap", "inconclusive"),
            ("discovery localization", "failed")} <= states
    assert row["failed_notes"] == 3


def test_closed_and_subfloor_targets_are_not_ranked():
    docs = [_doc(6, tier="closed"), _doc(7, unmet=["x"] * 5, snr=2.0, events=[_ev("E1", 2460000, 200, 100)])]
    receipt = weekly.weekly_promotion(docs, week="2026-W50", utc=UTC)
    assert receipt["promoted"] == [] and receipt["screened"] == 1
    assert receipt["ineligible"][0]["key"] == "tic:7"


def test_near_miss_stack_lifts_rank_snr_over_the_floor():
    events = [_ev("E1", 2460000.0, 300, 100), _ev("E2", 2460010.0, 330, 100), _ev("E3", 2460020.0, 280, 100)]
    doc = _doc(8, unmet=["x"] * 6, snr=3.0, events=events)
    row = weekly.weekly_promotion([doc], week="2026-W50", utc=UTC)["promoted"][0]
    assert row["near_miss"] and row["rank_source"] == "stack"
    assert row["stack"]["n_epochs"] == 3 and row["rank_snr"] > triage_gates.BUCKET_MIN_SNR


def test_stack_refuses_inconsistent_depths_short_series_and_mismatched_durations():
    assert weekly.stack_events([_ev("E1", 1, 300, 50)])["state"] == "refused"
    assert weekly.stack_events([_ev("E1", 1, 300, 20), _ev("E2", 9, 1200, 20)])["state"] == "refused"
    mixed = weekly.stack_events([_ev("E1", 1, 300, 50, duration=1), _ev("E2", 9, 300, 50, duration=3)])
    assert mixed["state"] == "refused" and "factor" in mixed["note"]
    closed = weekly.stack_events([_ev("E1", 1, 300, 50), _ev("E2", 9, 300, 50, closure="closed_known_toi")])
    assert closed["state"] == "refused"


def test_stack_merges_one_transit_seen_in_two_products():
    stack = weekly.stack_events([_ev("E1", 100.0, 300, 80), _ev("E1b", 100.01, 310, 60), _ev("E2", 110.0, 290, 70)])
    assert stack["state"] == "stacked" and stack["n_epochs"] == 2
    assert [e["label"] for e in stack["events"]] == ["E1b", "E2"]


def test_chi2_survival_matches_reference_values():
    assert weekly._chi2_sf(3.841, 1) == pytest.approx(0.05, abs=1e-3)
    assert weekly._chi2_sf(5.991, 2) == pytest.approx(0.05, abs=1e-3)
    assert weekly._chi2_sf(7.815, 3) == pytest.approx(0.05, abs=1e-3)


def test_one_receipt_per_week_and_no_repeat_promotion():
    docs = [_doc(9, unmet=["x"]), _doc(10, unmet=["x", "y"])]
    first = weekly.weekly_promotion(docs, week="2026-W50", quota=1, utc=UTC)
    with pytest.raises(ValueError, match="already has"):
        weekly.weekly_promotion(docs, week="2026-W50", prior_receipts=[first], utc=UTC)
    second = weekly.weekly_promotion(docs, week="2026-W51", quota=1, prior_receipts=[first], utc=UTC)
    assert [r["tic"] for r in first["promoted"]] == [9] and [r["tic"] for r in second["promoted"]] == [10]
    assert second["skipped_already_promoted"] == 1


def test_apply_to_ledger_keeps_history():
    ledger = {"targets": {"tic:11": {"cycle": "b40", "target": {"tier": "T2", "disposition": "t2_held_inconclusive"}},
                          "tic:12": {"target": {"tier": "closed"}}}}
    receipt = weekly.weekly_promotion([_doc(11, unmet=["x"])], week="2026-W50", utc=UTC)
    receipt["promoted"].append({**receipt["promoted"][0], "key": "tic:12"})
    assert weekly.apply_to_ledger(ledger, receipt) == ["tic:11"]
    entry = ledger["targets"]["tic:11"]
    assert entry["target"]["tier"] == "T3" and entry["target"]["disposition"] == "promoted_t3_weekly"
    assert entry["history"][0]["target"]["tier"] == "T2" and entry["promotion"]["route"] == "weekly_rank"
    assert ledger["targets"]["tic:12"]["target"]["tier"] == "closed"


def test_t4_stays_strict_for_weekly_rank_entries():
    assert tiers.weekly_rank_t4_blockers(None) == []
    assert tiers.weekly_rank_t4_blockers({"route": "strict"}) == []
    blockers = tiers.weekly_rank_t4_blockers({"route": "weekly_rank", "strict_gates_passed": False,
                                              "unmet_gates": ["crowding"],
                                              "notes": [{"check": "discovery red_noise", "state": "failed"}]})
    assert len(blockers) == 2 and "crowding" in blockers[0] and "red_noise" in blockers[1]
    assert tiers.weekly_rank_t4_blockers({"route": "weekly_rank", "strict_gates_passed": True, "notes": []}) == []


def test_cli_writes_receipt_and_applies(tmp_path):
    from tools import run_t3_weekly
    results = tmp_path / "results" / "tic-13"
    results.mkdir(parents=True)
    (results / "TRIAGE.json").write_text(json.dumps(_doc(13, unmet=["x"])))
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"targets": {"tic:13": {"target": {"tier": "T2"}}}}))
    receipts = tmp_path / "weekly"
    assert run_t3_weekly.main([str(tmp_path / "results"), "--receipts-dir", str(receipts), "--week", "2026-W50",
                               "--ledger", str(ledger), "--apply"]) == 0
    receipt = json.loads((receipts / "t3-weekly-2026-W50.json").read_text())
    assert receipt["applied_to_ledger"] == ["tic:13"]
    assert json.loads(ledger.read_text())["targets"]["tic:13"]["target"]["tier"] == "T3"
