"""Evidence and completeness guards for event-level triage dispositions."""
from copy import deepcopy

import pytest
import numpy as np

from cygnus.triage_forensics import assess_event, assess_target

SHA = "a" * 64
EVENT = {"label": "E1", "product": "sector-lc.fits", "mid_bjd": 2460000.0,
         "duration_h": 2.0, "depth_ppm": -4000.0, "depth_err_ppm": 1000.0,
         "localization": "not_tested", "screen_event_bjds": [2460000.0]}


def target(**changes):
    values = {"event_count": 1, "alias_count": 1, "exclusions": {},
              "identity_slugs": ["toi-1-01"], "footprints": [{"complete": True}],
              "source_inputs": {"vetting/vetting.json": SHA}, "source_census_complete": True}
    values.update(changes)
    return assess_target(**values)


def test_negative_fit_requires_significance_and_full_provenance():
    result = assess_event(EVENT, source_sha256=SHA)
    assert result["disposition"] == "closed_brightening_artifact"
    assert result["evidence"]["depth_ppm"] == -4000
    for edit in ({"depth_ppm": 0}, {"depth_ppm": -1000}, {"depth_err_ppm": None},
                 {"depth_err_ppm": float("nan")}, {"product": None}, {"mid_bjd": None}):
        assert assess_event({**EVENT, **edit}, source_sha256=SHA)["disposition"] is None
    assert assess_event(EVENT, source_sha256="missing")["disposition"] is None


def test_localization_failure_requires_significance_and_angular_offset():
    ev = {**EVENT, "depth_ppm": 4000, "localization": "failed",
          "displacement_sigma": 3.1, "displacement_arcsec": 18.0}
    assert assess_event(ev, source_sha256=SHA)["disposition"] == "closed_failed_localization"
    for edit in ({"localization": "inconclusive"}, {"localization": "not_tested"},
                 {"localization": "passed"}, {"displacement_sigma": 2.9},
                 {"displacement_arcsec": None}, {"displacement_arcsec": 0}):
        assert assess_event({**ev, **edit}, source_sha256=SHA)["disposition"] is None


def test_empty_selected_event_is_not_proof_of_empty_census():
    assert target(event_count=0, alias_count=0, source_census_complete=False)["target_disposition"] is None
    assert target(event_count=0, alias_count=0, exclusions={"no_matching_product_and_epoch_in_alias_table": 1})["blocks_target_closure"]
    assert target(event_count=0, alias_count=0)["target_disposition"] == "closed_no_defining_event"


@pytest.mark.parametrize("changes", [
    {"exclusions": {"missing_fit": 1}},
    {"exclusions": {"missing_fit": None}},
    {"identity_slugs": ["one", "two"]},
    {"footprints": [{"complete": True}, {"complete": True}]},
    {"footprints": [{"complete": False}]},
    {"source_inputs": {"vetting/vetting.json": "broken"}},
    {"source_census_complete": False},
])
def test_unexamined_evidence_blocks_target_closure(changes):
    assert target(**deepcopy(changes))["blocks_target_closure"]


def test_reconstruct_uses_runner_cluster_instead_of_shifted_fit():
    from cygnus.triage_forensics import reconstruct_screen_groups
    candidates = [{"product": "p", "event_bjd": 2460000., "depth_ppm": 1000, "n_allowed": 0}]
    vetted = [{"label": "E1", "product": "p", "given_by_hand": False, "screen_candidates": 1,
               "screen_span_h": 0.0, "fit": {"mid_bjd": 2460000. - 1 / 24}}]
    assert reconstruct_screen_groups(candidates, vetted, 1.5) == {"E1": candidates}
    broken = deepcopy(vetted)
    broken[0]["screen_candidates"] = 2
    assert reconstruct_screen_groups(candidates, broken, 1.5) == {}
    broken = deepcopy(vetted)
    broken[0]["fit"]["mid_bjd"] -= 1 / 24
    assert reconstruct_screen_groups(candidates, broken, 1.5) == {}


def test_artifact_guard_needs_in_event_bits_and_corroborating_shift_for_each_member():
    event = {**EVENT, "depth_ppm": 3000, "screen_event_bjds": [2460000.]}
    row = {"product": "sector-lc.fits", "t_mid": 2460000., "suspect": True,
           "artifact_bits_in_event": ["momentum dump"], "quality_bits_in_event": {"momentum dump": 1},
           "series": {"POS_CORR1": {"tested": True, "flagged": True, "z": 6.1}}}
    assess = lambda data, ev=event: assess_event(ev, source_sha256=SHA, census=data, census_sha256=SHA)
    assert assess([row])["disposition"] == "closed_artifact_guard"
    padded = {**row, "artifact_bits_in_event": [], "quality_bits_in_event": {}}
    assert assess([padded])["disposition"] is None
    assert assess([{**row, "t_mid": 2460000.1}])["disposition"] is None
    assert assess([{**row, "series": {}}])["disposition"] is None
    assert assess([row], {**event, "screen_event_bjds": [2460000., 2460001.]})["disposition"] is None


def test_inventory_binds_census_and_preserves_clean_alternate(tmp_path, monkeypatch):
    import json

    from cygnus import t2_triage

    stage = tmp_path / "T2"
    (stage / "vetting").mkdir(parents=True)
    pid = "tess2020000000000-s0001-0000000000000101-0001-s_lc.fits"
    base = {"product": pid, "given_by_hand": False, "screen_candidates": 1, "screen_span_h": 0.,
            "checks": {}, "quality": {"flags_within_pad": {}}, "sector": 1}
    events = [
        {**base, "label": "E1", "fit": {"mid_bjd": 2460000 - 1 / 24, "duration_h": 2.1,
                 "depth_ppm": -4000., "depth_err_ppm": 1000., "n_in": 6}},
        {**base, "label": "E2", "fit": {"mid_bjd": 2460010., "duration_h": 1.,
                 "depth_ppm": 4000., "depth_err_ppm": 1000., "n_in": 6}},
    ]
    docs = {"sky_record.json": {"products": [{"id": pid}], "checks": [
                {"name": "Pointing and quality census per event", "state": "passed",
                 "note": "2 persistent event(s), 2 clean"}]},
            "vetting/vetting.json": {"events": events}, "event_null.json": {"events": []},
            "period_aliases.json": {"candidates": [{"product": pid, "event_bjd": t} for t in (2460000., 2460010.)]},
            "SOURCE_ROW.json": {"duration_h": 1.}, "event_census.json": [{"product": pid, "t_mid": t} for t in (2460000., 2460010.)]}
    for name, data in docs.items():
        (stage / name).write_text(json.dumps(data))
    monkeypatch.setattr(t2_triage.spoc_index, "lookup_spoc_lcs", lambda *a, **k: [])
    target = {"stage": str(stage), "tic": 101, "name": "TOI-101.01", "slug": "toi-101-01",
              "source_row": {"duration_h": 1.}, "identity_slugs": ["toi-101-01"]}
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    assert inventory["best_event"]["label"] == "E2"
    first, = [e for e in inventory["events"] if e["label"] == "E1"]
    assert first["closure"] == "closed_brightening_artifact"
    assert first["screen_event_bjds"] == [2460000.]
    assert inventory["discovery_forensics"]["blocks_target_closure"] is False
    assert "event_census.json" in inventory["inputs"]
    events[0]["fit"]["depth_ppm"] = 4000.
    (stage / "vetting/vetting.json").write_text(json.dumps({"events": events}))
    census = [{"product": pid, "t_mid": t} for t in (2460000., 2460010.)]
    census[0].update({"suspect": True, "artifact_bits_in_event": ["momentum dump"],
                      "quality_bits_in_event": {"momentum dump": 1},
                      "series": {"POS_CORR1": {"tested": True, "flagged": True, "z": 7.}}})
    (stage / "event_census.json").write_text(json.dumps(census))
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    assert inventory["best_event"]["label"] == "E2"
    first, = [e for e in inventory["events"] if e["label"] == "E1"]
    assert first["closure"] == "closed_artifact_guard"
    assert first["forensics"]["evidence"]["event_census_sha256"] == inventory["inputs"]["event_census.json"]
    # A persistent screen event omitted by period_aliases is still an
    # unresolved alternative, even when every alias has a vetted event.
    (stage / "event_census.json").write_text(json.dumps([
        {"product": pid, "t_mid": t} for t in (2460000., 2460010., 2460020.)]))
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    assert inventory["event_exclusions"]["screen_census_event_without_alias"] == 1
    assert inventory["discovery_forensics"]["blocks_target_closure"]
    # A matched cluster still contains untested epochs when its fit window is
    # too far from an original screen member.
    events[0]["fit"].update({"duration_h": .5, "depth_ppm": -4000.})
    (stage / "vetting/vetting.json").write_text(json.dumps({"events": events}))
    (stage / "event_census.json").write_text(json.dumps([
        {"product": pid, "t_mid": t} for t in (2460000., 2460010.)]))
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    first, = [e for e in inventory["events"] if e["label"] == "E1"]
    assert first["closure"] is None and not first["period_eligible"]
    assert inventory["event_exclusions"]["screen_group_outside_fitted_window"] == 1
    assert inventory["discovery_forensics"]["blocks_target_closure"]


def test_inventory_closes_empty_census_only_with_upstream_receipt(tmp_path, monkeypatch):
    import json

    from cygnus import t2_triage

    stage = tmp_path / "T2"
    (stage / "vetting").mkdir(parents=True)
    pid = "tess2020000000000-s0001-0000000000000101-0001-s_lc.fits"
    docs = {"sky_record.json": {"products": [{"id": pid}], "checks": [{
                "name": "Pointing and quality census per event", "state": "not_tested",
                "note": "no persistent screen event outside the veto"}]},
            "vetting/vetting.json": {"events": []}, "event_null.json": {"events": []},
            "period_aliases.json": {"candidates": []}, "event_census.json": []}
    for name, data in docs.items():
        (stage / name).write_text(json.dumps(data))
    monkeypatch.setattr(t2_triage.spoc_index, "lookup_spoc_lcs", lambda *a, **k: [])
    target = {"stage": str(stage), "tic": 101, "name": "TOI-101.01", "slug": "toi-101-01",
              "source_row": {}, "identity_slugs": ["toi-101-01"]}
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    assert inventory["discovery_forensics"]["target_disposition"] == "closed_no_defining_event"
    (stage / "event_census.json").unlink()
    inventory, = t2_triage.build_inventory([target], {}, spoc_db=tmp_path / "none")
    assert inventory["discovery_forensics"]["target_disposition"] is None


def test_drive_summary_sync_requests_manifest_bound_census(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from cygnus import storage, t2_triage

    prefix = "targets/toi-101-01/T2/"
    manifest = {prefix + name: "a" * 64 for name in (*t2_triage.STAGE_FILES, "event_census.json")}
    handback = {"id": "cloud-one", "targets": {"toi-101-01": {"status": "completed", "earned": "T2"}}}
    route = SimpleNamespace(kind="gdrive")
    monkeypatch.setattr(storage, "require_route", lambda: route)
    monkeypatch.setattr(storage, "list_children", lambda *_: [{"Name": "HANDBACK.json", "IsDir": False}])
    monkeypatch.setattr(storage, "read_bytes", lambda _route, path: json.dumps(handback).encode()
                        if path.endswith("HANDBACK.json") else b"manifest")
    monkeypatch.setattr(storage, "_read_pull_manifest", lambda _: manifest)
    selected = []
    monkeypatch.setattr(storage, "pull", lambda rel, directory, *, files, route: selected.extend(files))
    local = t2_triage.sync_drive_summaries(["colab_runs/cloud-one"], tmp_path)
    assert len(local) == 1
    assert prefix + "event_census.json" in selected


def test_shifted_fit_cannot_close_original_screen_event():
    shifted = {**EVENT, "screen_event_bjds": [2460000., 2460001.]}
    assert assess_event(shifted, source_sha256=SHA)["disposition"] is None
    shifted.update(depth_ppm=4000., localization="failed", displacement_sigma=9., displacement_arcsec=100.)
    assert assess_event(shifted, source_sha256=SHA)["disposition"] is None


def test_upstream_screen_count_must_match_materialized_census():
    from cygnus.triage_forensics import check_census_count
    check = {"name": "Pointing and quality census per event", "state": "failed",
             "note": "2 persistent event(s), 0 clean; BJD 2459000 suspect"}
    sky = {"checks": [check]}
    assert check_census_count(sky, [{}, {}])["state"] == "passed"
    assert check_census_count(sky, [{}])["state"] == "failed"
    assert check_census_count(sky, []) == {
        "state": "failed", "declared_count": 2, "census_count": 0,
        "reason": "aggregate screen count differs from census"}
    assert check_census_count({"checks": []}, [])["state"] == "not_tested"
    assert check_census_count({"checks": [check, check]}, [{}, {}])["state"] == "not_tested"
    assert check_census_count(sky, None)["state"] == "not_tested"
    check = {"name": check["name"], "state": "not_tested",
             "note": "no persistent screen event outside the veto"}
    assert check_census_count({"checks": [check]}, [])["state"] == "passed"
    assert check_census_count({"checks": [check]}, [{}])["state"] == "failed"


def test_known_epoch_and_unmatched_census_cannot_close_other_events(tmp_path, monkeypatch):
    import json
    from threading import Event

    from cygnus import t2_triage

    (tmp_path / "period_aliases.json").write_text(json.dumps({"candidates": []}))
    monkeypatch.setattr(t2_triage, "_source_inputs", lambda stage: {"test": SHA})
    monkeypatch.setattr(t2_triage, "_stage_b", lambda *args: ([], {
        "availability": "not_tested", "reason": "outside_followup_budget",
        "indexed_unused_sectors": 0, "hlsp": {"state": "not_tested"}}))
    known = {"label": "E1", "product": "one.fits", "mid_bjd": 2460000., "duration_h": 1.,
             "depth_ppm": 1000., "depth_err_ppm": 100., "closure": None, "period_eligible": True,
             "bucket": "T3_PRIORITY_1", "localization": "passed", "clean_null": False,
             "injection": "not_tested", "checks": {"gap": "passed", "scattered_light": "passed", "crowding": "passed"}}
    other = {**known, "label": "E2", "product": "two.fits", "mid_bjd": 2460010.}
    monkeypatch.setattr(t2_triage.triage_ephemeris, "review", lambda target: {
        "state": "inconclusive", "catalogues": {}, "events": [
            {"label": "E1", "product": "one.fits", "mid_bjd": 2460000., "state": "failed"},
            {"label": "E2", "product": "two.fits", "mid_bjd": 2460010., "state": "passed"}]})
    target = {"stage": str(tmp_path), "inputs": {"test": SHA}, "discovery_forensics": {"blocks_target_closure": False},
              "events": [known, other], "best_event": known, "bucket": "T3_PRIORITY_1", "identity_slugs": ["toi-1-01"],
              "follow_held_out": False, "event_time_prior_art": "inconclusive", "slug": "toi-1-01", "name": "TOI-1.01",
              "tic": 1, "ra_deg": 1., "dec_deg": 1., "frame": "ICRS", "epoch": "J2015.5", "tmag": 10.}
    def run(value):
        return t2_triage._triage_target(tmp_path, value, "cycle", tmp_path, tmp_path,
                                        t2_triage.Options(run_prf=False, max_held_out_sectors=0), Event(),
                                        lambda _: None, {})
    result = run(target)
    assert result["target"]["tier"] == "T2"
    assert result["discovery"]["best_event"]["label"] == "E2"
    assert result["discovery"]["events"][1]["closure"] == "closed_known_ephemeris"
    target = {**target, "events": [known], "discovery_forensics": {"blocks_target_closure": True}}
    result = run(target)
    assert result["target"]["tier"] == "T2"
    assert result["diagnostics"]["event_disposition"] == "closed_known_ephemeris"


def test_drive_summary_sync_pulls_only_declared_manifest_bound_astrometry(tmp_path, monkeypatch):
    import hashlib
    import json
    from types import SimpleNamespace

    from cygnus import storage, t2_triage

    prefix = "targets/toi-101-01/T2/"
    rel = "colab_runs/cloud-one"
    evidence = b'{"kind":"measured"}'
    sha = hashlib.sha256(evidence).hexdigest()
    refs = {"vetting/astrometry.json": sha, "../offsite.json": sha, "absent.json": sha, "large.json": sha}
    vet = {"events": [{"difference_image": {"astrometry_validation": {"path": name, "sha256": digest}}}
                      for name, digest in refs.items()]}
    manifest = {prefix + name: "a" * 64 for name in t2_triage.STAGE_FILES}
    manifest.update({prefix + k: sha for k in ("vetting/astrometry.json", "large.json")})
    route = SimpleNamespace(kind="gdrive")
    def listing(_route, path):
        if path == rel:
            return [{"Name": "HANDBACK.json", "IsDir": False}]
        return [{"Name": "astrometry.json", "IsDir": False, "Size": len(evidence)},
                {"Name": "large.json", "IsDir": False, "Size": 65537}]
    selected = []
    def pull(_rel, directory, *, files, route):
        selected.extend(files)
        for name in files:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(json.dumps(vet).encode() if name.endswith("vetting.json") else evidence)
    monkeypatch.setattr(storage, "require_route", lambda: route)
    monkeypatch.setattr(storage, "list_children", listing)
    monkeypatch.setattr(storage, "read_bytes", lambda *_: b'{"targets":{"toi-101-01":{"status":"completed","earned":"T2"}}}')
    monkeypatch.setattr(storage, "_read_pull_manifest", lambda _: manifest)
    monkeypatch.setattr(storage, "pull", pull)
    root, = t2_triage.sync_drive_summaries([rel], tmp_path)
    assert set(selected) == {prefix + name for name in (*t2_triage.STAGE_FILES, "vetting/astrometry.json")}
    assert t2_triage._source_inputs(root / prefix)["vetting/astrometry.json"] == sha


def test_triage_revet_and_secondary_eclipse_modules():
    from types import SimpleNamespace
    from cygnus import triage_revet
    from cygnus.triage_forensics import assess_revetted_target

    # Test assess_revetted_target
    base_review = {
        "blockers": ["upstream_event_census_not_proven_complete", "excluded_or_unexamined_events"],
        "event_exclusions": {"screen_census_event_without_alias": 1},
        "source_census_complete": False,
        "vetted_event_count": 1,
        "alias_candidate_count": 1,
        "source_inputs": {"vetting/vetting.json": SHA}
    }
    valid_revet = {
        "schema": "cygnus.t2_discovery_revet/1",
        "state": "passed",
        "retryable": False,
        "remaining_exclusions": [],
        "products": {"p.fits": SHA}
    }
    updated = assess_revetted_target(base_review, valid_revet)
    assert not updated["blocks_target_closure"]
    assert updated["source_census_complete"]
    assert updated["event_exclusions"] == {}

    # Test run_covered_local_null_and_injection & secondary eclipse with synthetic LC
    t_vals = np.linspace(2460000.0, 2460010.0, 2000)
    flux_vals = np.ones_like(t_vals) + np.random.default_rng(42).normal(0, 0.001, len(t_vals))
    lc = SimpleNamespace(t=t_vals, ok=np.ones_like(t_vals, dtype=bool), q=np.zeros_like(t_vals, dtype=int), col={"PDCSAP_FLUX": flux_vals})
    event = {"mid_bjd": 2460005.0, "duration_h": 2.0, "depth_ppm": 2000.0}

    null_res = triage_revet.run_covered_local_null_and_injection(lc, event, n_null=50, n_inject=20, seed=42)
    assert null_res["state"] == "passed"
    assert "empirical_upper_bound" in null_res

    # Secondary eclipse circular match test (phi = 0.5, repeated dip -> failed)
    t0 = 2460000.0
    period = 4.0
    flux_sec = flux_vals.copy()
    for cyc in range(3):
        in_sec = np.abs(t_vals - (t0 + (cyc + 0.5) * period)) <= 1.0 / 24.0
        flux_sec[in_sec] -= 0.002
    lc_sec = SimpleNamespace(t=t_vals, ok=np.ones_like(t_vals, dtype=bool), q=np.zeros_like(t_vals, dtype=int), col={"PDCSAP_FLUX": flux_sec})
    sec_event = {"mid_bjd": 2460002.0, "duration_h": 2.0, "depth_ppm": 2000.0}
    ephem = {"t0_bjd": t0, "period_days": period, "duration_h": 2.0, "epoch_err_days": 0.001, "period_err_days": 1e-5}
    sec_res = triage_revet.evaluate_secondary_eclipse_model(lc_sec, sec_event, ephem)
    assert sec_res["phase_assessment"] == "circular_secondary_match"
    assert sec_res["state"] == "failed"
    assert sec_res["circular_secondary"]["n_cycles"] >= 2

    # Eccentric secondary candidate test (phi = 0.60, like TOI-2627.01)
    ecc_event = {"mid_bjd": 2460002.4, "duration_h": 2.0, "depth_ppm": 2000.0}
    ecc_res = triage_revet.evaluate_secondary_eclipse_model(lc, ecc_event, ephem)
    assert ecc_res["phase_assessment"] == "eccentric_secondary_candidate"
    assert ecc_res["state"] == "inconclusive"

    # Empty covered windows -> not_tested
    empty_null = triage_revet.run_covered_local_null_and_injection(
        SimpleNamespace(t=np.array([2460005.0]), ok=np.array([True]), q=np.array([0]), col={"PDCSAP_FLUX": np.array([1.0])}),
        event,
    )
    assert empty_null["state"] == "not_tested"
    assert empty_null["covered_windows"] == 0


def test_revet_discovery_events_and_lc_structure(tmp_path):
    from types import SimpleNamespace
    import json
    from cygnus import triage_revet

    pid = "tess2020000000000-s0001-0000000000101010-0001-s_lc.fits"
    t_vals = np.linspace(2459995.0, 2460005.0, 4800)
    rng = np.random.default_rng(7)
    base_flux = 1.0 + rng.normal(0.0, 200e-6, len(t_vals))
    base_bkg = rng.normal(0.0, 1.0, len(t_vals))
    prov = {"product_id": pid, "sha256": SHA, "sector": 1, "url": ""}

    # 1. Unmatched census row: closed ONLY when BOTH quality bit and |z|>=5 shift exist.
    stage_census = tmp_path / "census_only"
    (stage_census / "vetting").mkdir(parents=True)
    (stage_census / "sky_record.json").write_text(json.dumps({"products": [{"id": pid}]}))
    (stage_census / "vetting" / "vetting.json").write_text(json.dumps({"events": []}))
    (stage_census / "period_aliases.json").write_text(json.dumps({"candidates": []}))
    (stage_census / "event_census.json").write_text(json.dumps([{"product": pid, "t_mid": 2460000.0}]))

    q_only = np.zeros_like(t_vals, dtype=int)
    q_only[np.abs(t_vals - 2460000.0) <= 1.0 / 24.0] = 128
    lc_q_only = SimpleNamespace(
        t=t_vals, ok=q_only == 0, q=q_only,
        col={"PDCSAP_FLUX": base_flux.copy(), "SAP_BKG": base_bkg.copy()},
    )
    res_q_only = triage_revet.revet_discovery_events({"slug": "toi-101-01"}, stage_census, lc_loader=lambda *_: (lc_q_only, prov))
    assert res_q_only["state"] == "passed"
    assert res_q_only["all_events_closed"] is False
    assert len(res_q_only["open_events"]) == 1

    bkg_both = base_bkg.copy()
    bkg_both[np.abs(t_vals - 2460000.0) <= 1.0 / 24.0] += 15.0
    lc_both = SimpleNamespace(
        t=t_vals, ok=q_only == 0, q=q_only,
        col={"PDCSAP_FLUX": base_flux.copy(), "SAP_BKG": bkg_both},
    )
    res_both = triage_revet.revet_discovery_events({"slug": "toi-101-01"}, stage_census, lc_loader=lambda *_: (lc_both, prov))
    assert res_both["state"] == "passed"
    assert res_both["all_events_closed"] is True
    assert res_both["closing_disposition"] == "closed_artifact_guard"

    # Failing loader leaves target retryable and not_tested
    bad_res = triage_revet.revet_discovery_events({"slug": "toi-101-01"}, stage_census, lc_loader=lambda *_: (_ for _ in ()).throw(OSError("net")))
    assert bad_res["retryable"] is True
    assert bad_res["state"] == "not_tested"
    assert bad_res["all_events_closed"] is False

    # 2. Uncovered grouped fit: TOI-4783.01-like brightening closes, genuine positive transit stays open.
    stage_group = tmp_path / "group"
    (stage_group / "vetting").mkdir(parents=True)
    (stage_group / "sky_record.json").write_text(json.dumps({"products": [{"id": pid}]}))
    (stage_group / "vetting" / "vetting.json").write_text(json.dumps({
        "reference": {"fit": {"duration_h": 2.0}},
        "events": [{
            "label": "E1", "product": pid, "given_by_hand": False, "screen_candidates": 2, "screen_span_h": 2.0,
            "fit": {"mid_bjd": 2460000.0, "duration_h": 0.56, "depth_ppm": -4000.0, "depth_err_ppm": 500.0},
        }],
    }))
    (stage_group / "period_aliases.json").write_text(json.dumps({
        "candidates": [
            {"product": pid, "event_bjd": 2460000.0 - 1.0 / 24.0},
            {"product": pid, "event_bjd": 2460000.0 + 1.0 / 24.0},
        ]
    }))
    (stage_group / "event_census.json").write_text(json.dumps([
        {"product": pid, "t_mid": 2460000.0 - 1.0 / 24.0},
        {"product": pid, "t_mid": 2460000.0 + 1.0 / 24.0},
    ]))

    bright_flux = base_flux.copy()
    bright_flux[np.abs(t_vals - 2460000.0) <= 2.5 / 24.0] += 0.005
    lc_bright = SimpleNamespace(t=t_vals, ok=np.ones_like(t_vals, dtype=bool), q=np.zeros_like(t_vals, dtype=int), col={"PDCSAP_FLUX": bright_flux})
    res_bright = triage_revet.revet_discovery_events({"slug": "toi-4783-01"}, stage_group, lc_loader=lambda *_: (lc_bright, prov))
    assert res_bright["all_events_closed"] is True
    assert res_bright["closing_disposition"] == "closed_brightening_artifact"
    assert res_bright["revetted_events"][0]["screen_events_fully_covered"] is True

    dip_flux = base_flux.copy()
    dip_flux[np.abs(t_vals - 2460000.0) <= 2.0 / 24.0] -= 0.005
    lc_dip = SimpleNamespace(t=t_vals, ok=np.ones_like(t_vals, dtype=bool), q=np.zeros_like(t_vals, dtype=int), col={"PDCSAP_FLUX": dip_flux})
    res_dip = triage_revet.revet_discovery_events({"slug": "toi-2776-01"}, stage_group, lc_loader=lambda *_: (lc_dip, prov))
    assert res_dip["state"] == "passed"
    assert res_dip["retryable"] is False
    assert res_dip["all_events_closed"] is False
    assert len(res_dip["open_events"]) == 1

    # 3. Missing/empty product ID in vetting.json must not raise KeyError (CHECK-02)
    stage_missing_prod = tmp_path / "missing_prod"
    (stage_missing_prod / "vetting").mkdir(parents=True)
    (stage_missing_prod / "sky_record.json").write_text(json.dumps({"products": []}))
    (stage_missing_prod / "vetting" / "vetting.json").write_text(json.dumps({
        "events": [{"label": "E1", "product": None, "fit": {"mid_bjd": 2460000.0, "duration_h": 2.0, "depth_ppm": 1000.0, "depth_err_ppm": 100.0}},
                   {"label": "E2", "product": "", "fit": {"mid_bjd": 2460001.0, "duration_h": 2.0, "depth_ppm": 1000.0, "depth_err_ppm": 100.0}}]
    }))
    (stage_missing_prod / "period_aliases.json").write_text(json.dumps({"candidates": []}))
    (stage_missing_prod / "event_census.json").write_text(json.dumps([]))
    res_missing_prod = triage_revet.revet_discovery_events({"slug": "toi-101-01"}, stage_missing_prod, lc_loader=lambda *_: (lc_dip, prov))
    assert res_missing_prod["state"] == "not_tested"
    assert res_missing_prod["retryable"] is True
    assert res_missing_prod["all_events_closed"] is False
    assert "missing_product" in res_missing_prod["remaining_exclusions"]


def test_footprint_deduplication():
    fp1 = {"complete": True, "sectors": [1, 2], "product_ids": ["prod1"]}
    fp2 = {"complete": True, "sectors": [1, 2], "product_ids": ["prod1"]}
    assert target(footprints=[fp1, fp2])["blocks_target_closure"] is False

    fp_diff = {"complete": True, "sectors": [3], "product_ids": ["prod2"]}
    assert target(footprints=[fp1, fp_diff])["blocks_target_closure"] is True

    fp_empty = {"complete": True, "sectors": [], "product_ids": ["prod1"]}
    assert target(footprints=[fp1, fp_empty])["blocks_target_closure"] is True


def test_assess_nonpositive_target():
    from cygnus.triage_forensics import assess_nonpositive_target

    forensic_review = {"blocks_target_closure": False}
    event_nonpos = {
        "screen_events_fully_covered": True,
        "depth_ppm": -500.0,
        "depth_err_ppm": 100.0,
        "fit": {"n_in": 5},
    }
    res = assess_nonpositive_target([event_nonpos], None, forensic_review)
    assert res is not None
    assert res["disposition"] == "closed_nonpositive_depth"
    assert res["evidence"]["n_events"] == 1

    assert assess_nonpositive_target([event_nonpos], None, {"blocks_target_closure": True}) is None
    assert assess_nonpositive_target([{**event_nonpos, "depth_ppm": 500.0}], None, forensic_review) is None
    assert assess_nonpositive_target([{**event_nonpos, "screen_events_fully_covered": False}], None, forensic_review) is None
    assert assess_nonpositive_target([{**event_nonpos, "fit": {"n_in": 3}}], None, forensic_review) is None
    assert assess_nonpositive_target([{**event_nonpos, "depth_err_ppm": None}], None, forensic_review) is None
    assert assess_nonpositive_target([], None, forensic_review) is None


def test_ztf_short_circuits_and_retries(tmp_path, monkeypatch):
    import io
    import time
    import urllib.error
    from cygnus.triage_external import query_ztf_lightcurve

    res_bright = query_ztf_lightcurve(
        10.0, 20.0, {}, tmp_path, tmag=11.0,
        opener=lambda u: (_ for _ in ()).throw(AssertionError("should not be called")),
    )
    assert res_bright["state"] == "not_tested"
    assert res_bright["coverage"] == "bright_saturation_limit"

    res_floor = query_ztf_lightcurve(
        10.0, 20.0, {"depth_ppm": 1500.0}, tmp_path, tmag=15.0,
        opener=lambda u: (_ for _ in ()).throw(AssertionError("should not be called")),
    )
    assert res_floor["state"] == "not_tested"
    assert res_floor["coverage"] == "below_precision_floor"

    calls = []
    sleeps = []

    def flaky_opener(u):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.URLError("timeout")
        return io.BytesIO(b"hjd,mag,magerr,catflags\n2460000.0,18.0,0.05,0\n")

    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))
    res_retry = query_ztf_lightcurve(10.0, 20.0, {"depth_ppm": 5000.0}, tmp_path, tmag=15.0, opener=flaky_opener)
    assert res_retry["state"] == "passed"
    assert len(calls) == 2
    assert sleeps == [3.0]


def test_footprint_deduplication_ignores_neighbor_spoc_lc_when_tic_given():
    target_lc = "tess2020000000000-s0001-0000000000000101-0001-s_lc.fits"
    fp1 = {
        "complete": True,
        "sectors": [1],
        "product_ids": [target_lc, "tess2020000000000-s0001-0000000000000999-0001-s_lc.fits"],
    }
    fp2 = {
        "complete": True,
        "sectors": [1],
        "product_ids": [target_lc, "tess2020000000000-s0001-0000000000000888-0001-s_lc.fits"],
    }

    # With tic=101, neighbor-TIC SPOC _lc.fits files are excluded from signature comparison
    dedup = target(footprints=[fp1, fp2], tic=101)
    assert dedup["blocks_target_closure"] is False
    assert "multiple_or_missing_handback_footprints" not in dedup["blockers"]

    # Without tic, identical behavior to legacy: differing neighbor files still block
    legacy = target(footprints=[fp1, fp2])
    assert legacy["blocks_target_closure"] is True
    assert "multiple_or_missing_handback_footprints" in legacy["blockers"]

    # Differing target-TIC products still block
    fp_diff_target = {
        "complete": True,
        "sectors": [1],
        "product_ids": ["tess2020000000000-s0001-0000000000000101-0002-s_lc.fits"],
    }
    diff_tgt = target(footprints=[fp1, fp_diff_target], tic=101)
    assert diff_tgt["blocks_target_closure"] is True
    assert "multiple_or_missing_handback_footprints" in diff_tgt["blockers"]

    # Differing non-_lc.fits product (e.g., _tp.fits) still blocks
    fp_diff_tp = {
        "complete": True,
        "sectors": [1],
        "product_ids": [target_lc, "tess2020000000000-s0001-0000000000000999-0001-s_tp.fits"],
    }
    assert target(footprints=[fp1, fp_diff_tp], tic=101)["blocks_target_closure"] is True

    # Differing sectors still block
    fp_diff_sec = {"complete": True, "sectors": [2], "product_ids": [target_lc]}
    assert target(footprints=[fp1, fp_diff_sec], tic=101)["blocks_target_closure"] is True

    # Incomplete footprint still emits both incomplete and multiple blockers
    fp_incomplete = {"complete": False, "sectors": [1], "product_ids": [target_lc]}
    inc = target(footprints=[fp1, fp_incomplete], tic=101)
    assert inc["blocks_target_closure"] is True
    assert "incomplete_discovery_footprint" in inc["blockers"]
    assert "multiple_or_missing_handback_footprints" in inc["blockers"]

    # Non-SPOC product matching loose pattern and zeroed-TIC SPOC LC must NOT be filtered (CHECK-08)
    fp_custom = {"complete": True, "sectors": [1], "product_ids": [target_lc, "custom-s0001-0000000000000999-v1_lc.fits"]}
    assert target(footprints=[fp1, fp_custom], tic=101)["blocks_target_closure"] is True
    fp_zero_tic = {"complete": True, "sectors": [1], "product_ids": [target_lc, "tess2020000000000-s0001-0000000000000000-0001-s_lc.fits"]}
    assert target(footprints=[fp1, fp_zero_tic], tic=101)["blocks_target_closure"] is True
    assert target(footprints=[fp1, fp2], tic=True)["blocks_target_closure"] is True
