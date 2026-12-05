import csv

from cygnus import triage_gates as gates


def _followup(**kw):
    record = {"state": "passed", "covered_windows": 25, "exceedances": 0, "n_trials": 200,
              "injected": 50, "recovered": 48}
    record.update(kw)
    return {"null_and_injection": record}


def test_followup_null_needs_distinct_windows_and_campaign_recovery():
    ok = gates.followup_null_gate(_followup())
    assert ok["clean_null"] and ok["injection"] == "passed"
    few = gates.followup_null_gate(_followup(covered_windows=19))
    assert not few["clean_null"]  # 200 resampled trials over 19 windows is not a 20-window null
    weak = gates.followup_null_gate(_followup(recovered=30))
    assert weak["injection"] == "failed"  # the receipt's 50% label is below the 90% campaign rule
    assert gates.followup_null_gate(_followup(injected=5, recovered=5))["injection"] == "inconclusive"
    assert not gates.followup_null_gate(_followup(exceedances=1))["clean_null"]
    assert gates.followup_null_gate(None)["injection"] == "not_tested"
    assert not gates.followup_null_gate(_followup(covered_windows="25"))["clean_null"]


NO_OVERLAP = "no 1-d published-ephemeris overlap in answered catalogue rows; missing ephemerides and TTVs remain untested"


def test_time_review_requires_every_triage_component():
    timing = {"state": "passed", "shifted_sequences": [], "missing_expected_tois": [],
              "external_ephemerides": {"state": "passed", "ephemeris_competitors": [], "comparisons": []}}
    event = {"label": "E1", "mid_bjd": 2460000.5}
    review = gates.triage_time_review(upstream_state="inconclusive", upstream_note=NO_OVERLAP,
                                      timing=timing, repeat_timing=[], event=event)
    assert review["reviewed"]
    overlap = gates.triage_time_review(upstream_state="inconclusive", upstream_note="2 possible published-ephemeris "
                                       "overlap(s) within 1 d", timing=timing, repeat_timing=[], event=event)
    assert not overlap["reviewed"]
    shifted = dict(timing, shifted_sequences=[{"source": "TOI-1.01"}])
    assert not gates.triage_time_review(upstream_state="inconclusive", upstream_note=NO_OVERLAP,
                                        timing=shifted, repeat_timing=[], event=event)["reviewed"]
    single = dict(timing, external_ephemerides={"state": "passed", "ephemeris_competitors": [], "comparisons": [
        {"event_label": "E1", "event_mid_bjd": 2460000.5, "source": "ExoClock", "state": "uncertain"}]})
    assert not gates.triage_time_review(upstream_state="inconclusive", upstream_note=NO_OVERLAP,
                                        timing=single, repeat_timing=[], event=event)["reviewed"]
    failed_repeat = gates.triage_time_review(upstream_state="inconclusive", upstream_note=NO_OVERLAP,
                                             timing=timing, repeat_timing=[{"state": "failed"}], event=event)
    assert failed_repeat["state"] == "failed"
    assert gates.triage_time_review(upstream_state="failed", upstream_note="", timing=timing,
                                    repeat_timing=[], event=event)["state"] == "inconclusive"


def _census(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["source_id", "ra", "dec", "pmra", "pmdec", "g", "separation"])
        writer.writeheader()
        writer.writerows(rows)
    return path


def _row(sid, g, sep_arcsec):
    return {"source_id": sid, "ra": 10, "dec": -5, "pmra": 0, "pmdec": 0, "g": g, "separation": sep_arcsec / 3600}


def test_crowding_counts_only_sources_able_to_mimic_the_depth(tmp_path):
    # 10,000 ppm allows delta G <= 5.0; a 6-mag-fainter neighbour cannot produce it.
    field = _census(tmp_path / "a.csv", [_row("1", 12.0, 0.1), _row("2", 18.0, 20), _row("3", 14.0, 80)])
    result = gates.crowding_from_census(field, "1", 10_000)
    assert result["state"] == "passed" and result["max_delta_g_for_depth"] == 5.0
    assert [n["source_id"] for n in result["neighbours"]] == ["2"]
    field = _census(tmp_path / "b.csv", [_row("1", 12.0, 0.1), _row("2", 16.5, 30)])
    assert gates.crowding_from_census(field, "1", 10_000)["state"] == "inconclusive"
    field = _census(tmp_path / "c.csv", [_row("1", 12.0, 0.1), _row("2", "", 30)])
    assert gates.crowding_from_census(field, "1", 10_000)["state"] == "inconclusive"
    assert gates.crowding_from_census(field, "9", 10_000)["state"] == "inconclusive"
    assert gates.crowding_from_census(field, "1", -5)["state"] == "not_tested"
    capped = _census(tmp_path / "d.csv", [_row(str(i), 12 + i / 10, i) for i in range(1, 101)])
    assert gates.crowding_from_census(capped, "1", 10_000)["state"] == "inconclusive"


def test_fleet_gate_lift_separates_archive_limited_targets():
    docs = [
        {"target": {"name": "A"}, "diagnostics": {"unmet_promotion_gates": ["guarded_independent_repeat"]}},
        {"target": {"name": "B"}, "diagnostics": {"unmet_promotion_gates": ["crowding", "one_preselected_alias"]}},
        {"target": {"name": "C"}, "diagnostics": {}},
    ]
    summary = gates.fleet_gate_lift(docs)
    assert summary["targets"] == 2 and summary["archive_only_targets"] == 1
    assert summary["targets_by_lift_class"] == {"archive": 2, "method": 1}
    assert summary["nearest_to_t3"][0] == {"name": "A", "unmet": ["guarded_independent_repeat"]}


def _toi(**kw):
    row = {"toi": "2648.01", "period_days": 4.77375, "t0_bjd": 2460157.4334, "epoch_err_days": 0.0017,
           "period_err_days": 0.0005, "depth_ppm": 11156.0, "duration_h": 1.71}
    row.update(kw)
    return row


def test_stale_ephemeris_twins_need_shape_and_a_near_forecast():
    # TOI-2648.01 geometry: 159 cycles on, 8.45 h from the catalogue transit, forecast sigma 1.92 h.
    event = {"mid_bjd": 2460157.4334 + 159 * 4.77375 + 8.45 / 24, "depth_ppm": 10697.0, "duration_h": 1.7}
    twins = gates.stale_ephemeris_twins(event, [_toi()])
    assert [t["toi"] for t in twins] == ["2648.01"] and twins[0]["offset_over_sigma"] < gates.STALE_SIGMA
    assert gates.stale_ephemeris_twins(event, [_toi(depth_ppm=40000.0)]) == []          # depth differs
    assert gates.stale_ephemeris_twins(event, [_toi(duration_h=6.0)]) == []             # duration differs
    assert gates.stale_ephemeris_twins(event, [_toi(period_err_days=1e-6)]) == []       # far outside forecast
    assert gates.stale_ephemeris_twins(event, [_toi(epoch_err_days=None, period_err_days=None)])  # no error: open


def test_time_review_holds_stale_twins_until_an_sg1_refit_clears_them():
    timing = {"state": "passed", "shifted_sequences": [], "missing_expected_tois": [],
              "external_ephemerides": {"state": "passed", "ephemeris_competitors": [], "comparisons": []}}
    event = {"label": "E1", "mid_bjd": 2460000.5}
    twin = [{"toi": "2648.01", "depth_ratio": 0.96, "offset_h": 8.45, "offset_over_sigma": 4.4}]
    kw = dict(upstream_state="inconclusive", upstream_note=NO_OVERLAP, timing=timing, repeat_timing=[], event=event)
    held = gates.triage_time_review(**kw, stale_twins=twin)
    assert not held["reviewed"] and "stale ephemeris" in held["note"]
    cleared = gates.triage_time_review(**kw, stale_twins=twin, sg1_identity={"clear": ["TOI 2648.01"]})
    assert cleared["reviewed"]
    uncertain = gates.triage_time_review(**kw, sg1_identity={"uncertain": ["TOI 9.01"], "clear": []})
    assert not uncertain["reviewed"]


def test_merge_check_states_fills_untested_and_lets_failures_override_passes():
    frozen = {"gap": "not_tested", "background": "passed", "red_noise": "inconclusive", "scattered_light": "failed"}
    measured = {"gap": "passed", "background": "failed", "red_noise": "passed", "scattered_light": "passed",
                "detrending": "passed"}
    merged, filled, conflicts = gates.merge_check_states(frozen, measured)
    assert merged == {"gap": "passed", "background": "failed", "red_noise": "inconclusive",
                      "scattered_light": "failed", "detrending": "passed"}
    assert filled == {"gap": "passed", "detrending": "passed"} and list(conflicts) == ["background"]
    assert gates.merge_check_states(frozen, None) == (frozen, {}, {})


def test_rederived_bucket_applies_the_inventory_rule():
    passed = {"background": "passed", "gap": "passed", "scattered_light": "passed"}
    kw = dict(frozen_bucket="ARTIFACT_OR_WEAK", snr=8.0)
    assert gates.rederive_bucket(**kw, localization="passed", checks=passed, null_exceed=1, null_covered=40) \
        == "T3_PRIORITY_1"
    assert gates.rederive_bucket(**kw, localization="inconclusive", checks=passed, null_exceed=0, null_covered=25) \
        == "TOP_INCONCLUSIVE"
    assert gates.rederive_bucket(**kw, localization="inconclusive", checks=passed, null_exceed=0, null_covered=19) \
        == "ARTIFACT_OR_WEAK"
    assert gates.rederive_bucket(**kw, localization="passed", checks=dict(passed, red_noise="failed"),
                                 null_exceed=0, null_covered=40) == "ARTIFACT_OR_WEAK"
    assert gates.rederive_bucket(frozen_bucket="ARTIFACT_OR_WEAK", snr=3.0, localization="passed", checks=passed,
                                 null_exceed=0, null_covered=40) == "ARTIFACT_OR_WEAK"
    assert gates.rederive_bucket(frozen_bucket="KNOWN_OR_SECONDARY", snr=9.0, localization="passed", checks=passed,
                                 null_exceed=0, null_covered=40) == "KNOWN_OR_SECONDARY"


def test_bucket_null_counts_prefer_the_triage_null_with_a_window_floor():
    event = {"null_exceed": 0, "null_covered": 30}
    assert gates.bucket_null_counts(None, event) == (0, 30)
    assert gates.bucket_null_counts({"exceedances": 3, "n_trials": 200, "covered_windows": 25}, event) == (3, 200)
    assert gates.bucket_null_counts({"exceedances": 0, "n_trials": 200, "covered_windows": 12}, event) == (0, 12)


def test_near_t3_queue_orders_held_targets_by_unmet_gates():
    ledger = {
        "tic:1": {"target": {"tier": "T2", "name": "A"}, "diagnostics": {"unmet_promotion_gates": ["x"] * 5}},
        "tic:2": {"target": {"tier": "T2", "name": "B"}, "diagnostics": {"unmet_promotion_gates": ["x"] * 3}},
        "tic:3": {"target": {"tier": "closed", "name": "C"}, "diagnostics": {"unmet_promotion_gates": []}},
        "tic:4": {"target": {"tier": "T2", "name": "D"}, "diagnostics": {"unmet_promotion_gates": ["x"] * 9}},
    }
    assert [row["name"] for row in gates.near_t3_queue(ledger)] == ["B", "A"]
    assert gates.near_t3_rank(ledger["tic:3"]) == float("inf") and gates.near_t3_rank(None) == float("inf")
    assert gates.toi_key("TOI 2648.01") == gates.toi_key("TOI-2648.01") == gates.toi_key("2648.01") == "2648.01"
