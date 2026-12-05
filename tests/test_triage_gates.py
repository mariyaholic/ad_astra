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
