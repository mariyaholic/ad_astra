"""Offline tests for T2 handback triage and its batch command."""
from __future__ import annotations

import io
import json
import signal
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pathlib import Path

from cygnus import live_stream
from cygnus import t2_triage as triage
from cygnus.ingest import netio
from tools import run_t2_triage

MID = 2459000.0
PERIOD = 7.0
CSV = (
    '\ufeffTIC ID,TOI,TFOPWG Disposition,Epoch (BJD),Period (days),Duration (hours),'
    'Depth (ppm),Epoch (BJD) err,Period (days) err,Comments\n'
    f'104,104.01, pc ,{MID + 2},7,2,500,0.001,0.0001,"published, primary"\n'
    f'TIC 104,104.02, eb ,{MID - 7},7,2,900,,,sibling\n'
    f'105,105.01,CP,{MID - 3.5},7,2,NaN,Infinity,,half-phase match\n'
    'invalid,222.01,PC,2459000,4,,,,,ignored\n'
    '106,,PC,2459000,4,,,,,ignored\n'
)


def _json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _product(tic, sector):
    return f"tess2020000000000-s{sector:04d}-{tic:016d}-0001-s_lc.fits"


def _stage(capsule, tic, *, slug=None, loc="passed", displacement=None, checks=None, k=0, n=40, **fit):
    slug = slug or f"toi-{tic}-01"
    path = capsule / "targets" / slug / "T2"
    product = _product(tic or 0, 1)
    name = slug.replace("toi-", "TOI-").rsplit("-", 1)
    position = {"name": ".".join(name), "ra_deg": 15.0, "dec_deg": -2.0, "frame": "ICRS", "epoch": "J2015.5"}
    _json(path / "sky_record.json", {
        "status": "completed", "targets": [position], "products": [{"id": product}],
        "checks": [{"name": "Event-time prior art", "state": "passed"},
                   {"name": "Pointing and quality census per event", "state": "passed",
                    "note": "1 persistent event(s), 1 clean."}],
    })
    event_checks = {key: ["passed", "Fixture check"] for key in triage.CHECKS.values()}
    event_checks.update(checks or {})
    event_checks["Difference-image centroid"] = [loc, "Fixture localization"]
    _json(path / "vetting/vetting.json", {"events": [{
        "label": "E1", "product": product, "sector": 1, "checks": event_checks,
        "fit": {"mid_bjd": MID, "duration_h": 2.0, "depth_ppm": 800.0, "depth_err_ppm": 100.0, "n_in": 14} | fit,
        "quality": {"flags_within_pad": {}}, "difference_image": {"oot_offset_over_sigma": displacement},
    }]})
    _json(path / "event_null.json", {"events": [{
        "product": product, "event_bjd": MID, "observed": {"state": "measured"},
        "null": {"n_exceed": k, "n_covered": n}, "injection": {"state": "passed"},
    }]})
    _json(path / "period_aliases.json", {"candidates": [
        {"product": product, "event_bjd": MID, "allowed_periods_days": [PERIOD]},
    ]})
    _json(path / "event_census.json", [{"product": product, "t_mid": MID}])
    if tic is not None:
        _json(path / "SOURCE_ROW.json", {"tic": f"TIC {tic}", "tmag": 11.5})
    return slug, path


def _handback(capsule, rows, *, packed="2026-11-28T12:00:00Z"):
    _json(capsule / "HANDBACK.json", {"id": capsule.name, "packed_utc": packed, "targets": {
        slug: {"status": status, "earned": tier} for slug, status, tier in rows
    }})


def test_discover_completed_t2_handbacks_and_deduplicate_tics(tmp_path):
    sweep = tmp_path / "handbacks" / "cloud-a"
    recovery = tmp_path / "mirror" / "t1-recovery-v7-b01" / "cloud-b"
    first, _ = _stage(sweep, 101)
    second, newest = _stage(recovery, 101, slug="toi-201-01")
    recovered, recover_stage = _stage(recovery, None, slug="toi-102-01")
    latest = tmp_path / "handbacks" / "cloud-c"
    _, inferred = _stage(latest, None, slug=first)
    missing, missing_stage = _stage(sweep, 303)
    (missing_stage / "event_null.json").unlink()
    unfinished_record, unfinished_stage = _stage(sweep, 304)
    _json(unfinished_stage / "sky_record.json", {"status": "running"})
    _handback(sweep, [(first, "completed", "T2"), (missing, "completed", "T2"),
                      (unfinished_record, "completed", "T2"), ("toi-305-01", "failed", "T2"),
                      ("toi-306-01", "completed", "T1")])
    _handback(recovery, [(second, "completed", "T2"), (recovered, "completed", "T2")],
              packed="2026-11-28T20:00:00+02:00")
    _handback(latest, [(first, "completed", "T2")], packed="2026-11-28T21:00:00+04:00")
    _json(recovery / "LINEAGE.json", {"targets": {second: {"tic": 802}, recovered: {"tmag": 13.0}}})
    peers = tmp_path / "plans"
    _json(peers / "cloud-b" / "PLAN.json", {"targets": {recovered: {"tic": 102, "tmag": 14.0}}})
    _json(peers / "cloud-only" / "PLAN.json", {"targets": {"toi-900-01": {"tic": 900}}})

    rows = triage.discover_targets([tmp_path, sweep], peer_plans_dir=peers)
    assert {row["tic"] for row in rows} == {101, 102}
    by_tic = {row["tic"]: row for row in rows}
    assert by_tic[101]["stage"] == str(newest)
    assert by_tic[101]["handback"] == "cloud-b"
    assert by_tic[101]["handback_sha256"] == triage.sha256_file(recovery / "HANDBACK.json")
    assert by_tic[101]["identity_slugs"] == [second, first]
    assert by_tic[102]["stage"] == str(recover_stage)
    assert by_tic[102]["source_row"] == {"tic": 102, "tmag": 13.0}

    (newest / "SOURCE_ROW.json").unlink()
    _handback(latest, [(first, "completed", "T2")], packed="2026-11-29T00:00:00Z")
    by_tic = {row["tic"]: row for row in triage.discover_targets([tmp_path], peer_plans_dir=peers)}
    assert by_tic[101]["stage"] == str(inferred)
    assert by_tic[802]["stage"] == str(newest)


@pytest.mark.parametrize(("lineage", "expected"), [
    ({"depth_ppm": 1400}, (1400, None, None)),
    ({"t0_bjd": MID}, (None, MID, None)),
    ({"period_days": None}, (None, None, None)),
    ({"tmag": 13.0}, (900, MID + 1, None)),
])
def test_discover_uses_one_authoritative_catalog_row(tmp_path, lineage, expected):
    capsule = tmp_path / "handbacks" / "partial-lineage"
    slug, stage = _stage(capsule, 111)
    _handback(capsule, [(slug, "completed", "T2")])
    _json(capsule / "LINEAGE.json", {"targets": {slug: lineage}})
    _json(stage / "SOURCE_ROW.json", _read(stage / "SOURCE_ROW.json") | {"depth_ppm": 900, "t0_bjd": MID + 1})
    peers = tmp_path / "plans"
    _json(peers / capsule.name / "PLAN.json", {"targets": {slug: {"period_days": PERIOD}}})

    row, = triage.discover_targets([capsule], peer_plans_dir=peers)
    assert (row["catalog_depth_ppm"], row["catalog_t0_bjd"], row["catalog_period_days"]) == expected


def test_exofop_csv_parses_siblings_and_reuses_verified_cache(tmp_path, monkeypatch):
    throttle = Mock()
    download = Mock(side_effect=lambda *args, **kwargs: io.BytesIO(CSV.encode()))
    monkeypatch.setattr("cygnus.throttle.wait", throttle)
    monkeypatch.setattr(triage, "urlopen", download)
    cache = tmp_path / "exofop_tois.csv"
    catalog, receipt = triage.fetch_exofop_tois(cache)
    assert set(catalog) == {104, 105}
    first, sibling = catalog[104]
    assert (first["toi"], sibling["toi"], first["disp"], sibling["disp"]) == ("104.01", "104.02", "PC", "EB")
    assert first["comments"] == "published, primary"
    assert (first["period_days"], first["t0_bjd"], first["duration_h"], first["depth_ppm"]) == (7, MID + 2, 2, 500)
    assert (first["epoch_err_days"], first["period_err_days"]) == (0.001, 0.0001)
    assert catalog[105][0]["depth_ppm"] is None and catalog[105][0]["epoch_err_days"] is None
    assert receipt["n_rows"] == 3
    assert receipt["sha256"] == triage.sha256_file(cache)
    assert triage.fetch_exofop_tois(cache) == (catalog, receipt)
    download.assert_called_once_with(triage.EXOFOP_TOI_CSV, timeout=30)
    throttle.assert_called_once_with(triage.EXOFOP_TOI_CSV)
    cache.write_text("invalid cache", encoding="utf-8")
    assert triage.fetch_exofop_tois(cache)[0] == catalog
    assert download.call_count == 2


@pytest.mark.parametrize(("contents", "error"), [
    ("TIC ID,TOI\n123,123.01\n", "Unexpected ExoFOP TOI CSV header"),
    (CSV.splitlines()[0] + "\ninvalid,123.01,PC,2459000,4,,,,,ignored\n", "no usable rows"),
])
def test_exofop_csv_rejects_invalid_snapshot(contents, error):
    with pytest.raises(ValueError, match=error):
        triage._parse_exofop(contents)


def test_stage_a_ranks_and_matches_events_deterministically(tmp_path, monkeypatch):
    capsule = tmp_path / "cloud-a"
    fixtures = {
        101: {}, 102: {"loc": "inconclusive"}, 103: {"depth_err_ppm": 250}, 104: {}, 105: {},
        106: {"checks": {triage.CHECKS["gap"]: ["failed", "Gap edge"]}},
        107: {"k": 1}, 108: {"displacement": 4.0}, 109: {"n_in": 3}, 110: {"n": 19},
    }
    _handback(capsule, [(_stage(capsule, tic, **opts)[0], "completed", "T2") for tic, opts in fixtures.items()])

    def lookup(tic, *, max_products, db_path):
        assert max_products == 4096 and db_path == tmp_path / "spoc.sqlite"
        return [{"product_id": _product(tic, 1), "sector": 1},
                {"product_id": _product(tic + 1, 2), "sector": 2},
                {"product_id": _product(tic, 3), "sector": 2},
                {"product_id": _product(tic, 3), "sector": 3}] * 2

    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lookup)
    targets = triage.discover_targets([tmp_path])
    catalog = triage._parse_exofop(CSV)
    kwargs = {"spoc_db": tmp_path / "spoc.sqlite"}
    inventory = triage.build_inventory(targets, catalog, **kwargs)
    assert triage.build_inventory(reversed(targets), catalog, **kwargs) == inventory
    assert [(row["tic"], row["bucket"]) for row in inventory] == [
        (101, "T3_PRIORITY_1"), (107, "T3_PRIORITY_1"), (102, "TOP_INCONCLUSIVE"),
        (108, "TOP_INCONCLUSIVE"), (104, "KNOWN_OR_SECONDARY"), (105, "KNOWN_OR_SECONDARY"),
        (106, "ARTIFACT_OR_WEAK"), (103, "ARTIFACT_OR_WEAK"), (110, "ARTIFACT_OR_WEAK"),
        (109, "ARTIFACT_OR_WEAK"),
    ]
    rows = {row["tic"]: row for row in inventory}
    assert rows[101]["used_sectors"] == [1]
    assert rows[101]["held_out_products"] == [{"sector": 3, "product_id": _product(101, 3)}]
    assert rows[104]["best_event"]["phase_collisions"]["primary"] == [
        {"toi": "104.02", "offset_days": 0.0, "disp": "EB"},
    ]
    assert rows[104]["best_event"]["closure"] is None
    assert rows[104]["best_event"]["legacy_closure"] == "closed_known_toi"
    assert rows[105]["best_event"]["phase_collisions"]["secondary"][0]["toi"] == "105.01"
    assert rows[105]["best_event"]["closure"] is None
    assert rows[106]["best_event"]["closure"] is None
    assert rows[106]["best_event"]["legacy_closure"] == "closed_gap_artifact"
    assert rows[106]["best_event"]["period_eligible"] is False
    assert rows[107]["best_event"]["clean_null"] is False
    assert rows[108]["best_event"]["displacement_sigma"] == 4.0
    assert rows[109]["best_event"] is None


def test_uncertain_ephemeris_does_not_close_or_promote_event(tmp_path):
    _, stage = _stage(tmp_path / "cloud-a", 101)
    event = _read(stage / "vetting/vetting.json")["events"][0]
    nulls = _read(stage / "event_null.json")["events"]
    row = {"toi": "101.01", "disp": "PC", "period_days": 7.0,
           "t0_bjd": MID - 700, "duration_h": 2.0,
           "epoch_err_days": 0.001, "period_err_days": 0.01}
    gated = triage._measure_gate(event, {}, nulls, [row], row)
    assert gated["closure"] is None
    assert gated["bucket"] not in ("T3_PRIORITY_1", "TOP_INCONCLUSIVE")
    primary = next(x for x in gated["uncertain_ephemerides"] if x["kind"] == "primary")
    assert primary["forecast_sigma_days"] > 0.7
    assert "uncertainty" in primary["reason"]
    matches = triage._nearest_catalog(MID, 2.0, [row])
    assert any(x["kind"] == "primary" and x["state"] == "uncertain" for x in matches)


def test_missing_ephemeris_errors_do_not_clear_nonmatching_forecast():
    row = {"toi": "101.01", "disp": "PC", "period_days": 7.0,
           "t0_bjd": MID, "duration_h": 2.0, "epoch_err_days": None, "period_err_days": None}
    assert triage._phase_hit(MID, row, 0, 2.0) == 0
    forecast = triage._phase_assessment(MID + 1, row, 0, 2.0)
    assert forecast["state"] == "uncertain"
    assert forecast["reason"] == "missing ephemeris uncertainty"
    assert triage._nearest_catalog(MID + 1, 2.0, [row])[0]["state"] == "uncertain"


def test_long_period_phase_window_is_transit_scale_and_covariance_safe():
    row = {"toi": "101.01", "disp": "PC", "period_days": 100.0,
           "t0_bjd": MID, "duration_h": 2.0, "epoch_err_days": 0.01, "period_err_days": 0.02}
    forecast = triage._phase_assessment(MID + 100 + 0.1, row, 0, 2.0)
    assert forecast["state"] == "uncertain"
    assert forecast["nominal_window_days"] == pytest.approx(1 / 24)
    assert forecast["forecast_sigma_days"] == pytest.approx(0.03)
    assert "covariance unknown" in forecast["uncertainty_model"]
    assert triage._phase_hit(MID + 100 + 0.1, row, 0, 2.0) is None
    row["duration_h"] = 300.0
    assert triage._phase_assessment(MID, row, 0, 2.0)["state"] == "uncertain"


def test_catalog_drift_candidate_does_not_identify_discovery_event(monkeypatch):
    class Times:
        def __getitem__(self, index):
            return [MID, MID + 40] if isinstance(index, list) else self

    lc = SimpleNamespace(t=Times(), ok=True)
    monkeypatch.setattr(triage, "_series", lambda *args: None)
    sibling = {"toi": "101.02", "disp": "PC", "period_days": 7.0, "t0_bjd": MID,
               "duration_h": 2.0, "depth_ppm": 800}
    event = {"mid_bjd": MID + 0.5, "depth_ppm": 800}
    dips = [{"mid_bjd": MID + k * 7 + 0.5, "depth_ppm": 800, "catalog_matches": [],
             "gap_sap": {"state": "passed"}, "scattered_light": {"state": "passed"}} for k in (1, 2)]
    monkeypatch.setattr(triage.t3_packets, "_measure_window", lambda *args: {"state": "ruled_out"})
    recovery, = triage._catalog_recovery(lc, event, [sibling], dips)
    assert recovery["drift_candidate"] is True
    assert recovery["state"] == "inconclusive"
    assert recovery["shifted_cycles"] == [1, 2]
    assert "does not identify" in recovery["identity_note"]
    repeat = _held_out_result({"sector": 3}, detected=True)
    repeat["catalog_recovery"] = [recovery]
    assert triage._held_out_decision([repeat], {"duration_h": 2.0}) == (None, False)


def test_duplicate_handbacks_union_discovery_footprints(tmp_path, monkeypatch):
    old, new = tmp_path / "cloud-old", tmp_path / "cloud-new"
    old_slug, old_stage = _stage(old, 101, slug="toi-201-01")
    new_slug, _ = _stage(new, 101)
    sky_file = old_stage / "sky_record.json"
    sky = _read(sky_file)
    sky["products"] = [{"id": _product(101, 2)}]
    _json(sky_file, sky)
    vet_file = old_stage / "vetting/vetting.json"
    vet = _read(vet_file)
    vet["events"][0]["product"] = _product(101, 4)
    vet["events"][0]["sector"] = 4
    _json(vet_file, vet)
    _handback(old, [(old_slug, "completed", "T2")], packed="2026-11-27T00:00:00Z")
    _handback(new, [(new_slug, "completed", "T2")], packed="2026-11-28T00:00:00Z")
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda *a, **kw: [
        {"product_id": _product(101, sec), "sector": sec} for sec in (1, 2, 3, 4, 5)])
    target, = triage.discover_targets([tmp_path])
    assert target["slug"] == new_slug and set(target["identity_slugs"]) == {old_slug, new_slug}
    inventory, = triage.build_inventory([target], {}, spoc_db=tmp_path / "spoc.sqlite")
    assert inventory["discovery_footprint_complete"] is True
    assert inventory["used_sectors"] == [1, 2, 4]
    assert [x["sector"] for x in inventory["held_out_products"]] == [3, 5]
    footprints = {item["handback"]: item for item in inventory["discovery_footprints"]}
    assert footprints["cloud-old"]["slug"] == old_slug
    assert footprints["cloud-old"]["sectors"] == [2, 4]
    assert footprints["cloud-old"]["vetting_sha256"] == triage.sha256_file(vet_file)
    assert _product(101, 4) in inventory["products"]


def test_unknown_discovery_footprint_blocks_held_out_products(tmp_path, monkeypatch):
    old, new = tmp_path / "cloud-old", tmp_path / "cloud-new"
    old_slug, old_stage = _stage(old, 101, slug="toi-201-01")
    new_slug, _ = _stage(new, 101)
    sky_file = old_stage / "sky_record.json"
    sky = _read(sky_file)
    sky["products"] = [{"id": "unknown-discovery-product"}]
    _json(sky_file, sky)
    vet_file = old_stage / "vetting/vetting.json"
    vet = _read(vet_file)
    vet["events"][0]["product"] = "unknown-discovery-product"
    vet["events"][0].pop("sector")
    _json(vet_file, vet)
    _handback(old, [(old_slug, "completed", "T2")], packed="2026-11-27T00:00:00Z")
    _handback(new, [(new_slug, "completed", "T2")], packed="2026-11-28T00:00:00Z")
    lookup = Mock(side_effect=AssertionError("Unknown discovery footprint cannot be independently screened"))
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lookup)
    inventory, = triage.build_inventory(triage.discover_targets([tmp_path]), {}, spoc_db=tmp_path / "spoc.sqlite")
    assert inventory["used_sectors"] == [1]
    assert inventory["discovery_footprint_complete"] is False
    assert inventory["held_out_products"] == []
    assert any(not item["complete"] for item in inventory["discovery_footprints"])
    lookup.assert_not_called()


def test_gaia_field_preserves_all_sources_until_projection(tmp_path, monkeypatch):
    header = "source_id,ra,dec,pmra,pmdec,g,separation\n"
    body = header + "".join(f"{i},15,-2,0,0,12,{0 if i == 1 else i / 10000}\n" for i in range(1, 26))
    monkeypatch.setattr(triage, "urlopen", lambda *args, **kwargs: io.BytesIO(body.encode()))
    monkeypatch.setattr("cygnus.throttle.wait", lambda *args: None)
    event = {}
    target = {"ra_deg": 15., "dec_deg": -2., "source_row": {"gaia_dr3_id": "1"}}
    triage._gaia_field(target, event, tmp_path)
    assert event["gaia_neighbours"]["target_gaia"] == "1"
    assert len(event["gaia_neighbours"]["neighbours"]) == 24
    assert event["gaia_neighbours"]["neighbours"][-1]["source_id"] == "25"


def _catalog_phase_fixture(depths, *, background=True):
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(1947)
    times = MID + np.arange(4 * 720, 22 * 720, dtype=float) / 720
    flux = 1 + rng.normal(0, 40e-6, len(times))
    for index, depth in enumerate(depths, 1):
        flux[np.abs(times - (MID + 5 * index)) <= 1 / 24] -= depth * 1e-6
    columns = {"PDCSAP_FLUX": flux.copy(), "SAP_FLUX": flux.copy(),
               "PDCSAP_FLUX_ERR": np.full(len(times), 40e-6)}
    if background:
        columns["SAP_BKG"] = 1000 + rng.normal(0, 2, len(times))
    lc = SimpleNamespace(t=times, q=np.zeros(len(times), dtype=int),
                         ok=np.ones(len(times), dtype=bool), col=columns)
    event = {"mid_bjd": MID, "duration_h": 2., "depth_ppm": 1200.}
    row = {"toi": "101.01", "period_days": 5., "t0_bjd": MID - 2., "duration_h": 2.,
           "depth_ppm": 1600., "epoch_err_days": 0., "period_err_days": 0., "disp": "PC"}
    return lc, event, row


def test_catalog_phase_repeats_veto_promotion_without_closing():
    lc, event, row = _catalog_phase_fixture([1200, 800, 1500, 1000])
    recovery, = triage._catalog_recovery(lc, event, [row], [])
    diagnostic = recovery["phase_diagnostic"]
    assert diagnostic["state"] == "inconclusive"
    assert diagnostic["phase"] == pytest.approx(0.4)
    assert diagnostic["clean_detections"] == 4
    assert diagnostic["ambiguous_repeat"] is True
    assert all(trial.get("guarded_detection") for trial in diagnostic["trials"])
    repeat = _held_out_result({"sector": 3}, detected=True)
    repeat["catalog_recovery"] = [recovery]
    assert triage._held_out_decision([repeat], event) == (None, False)


@pytest.mark.parametrize("depths,background", [([0, 0, 0, 0], True), ([1200, 1200, 1200, 1200], False)])
def test_catalog_phase_weak_or_unmeasured_background_is_not_a_repeat(depths, background):
    lc, event, row = _catalog_phase_fixture(depths, background=background)
    recovery, = triage._catalog_recovery(lc, event, [row], [])
    assert recovery["phase_diagnostic"]["ambiguous_repeat"] is False
    assert recovery["phase_diagnostic"]["state"] == "inconclusive"


def test_catalog_phase_forecast_and_known_primary_are_not_clean_repeats():
    lc, event, row = _catalog_phase_fixture([1200, 1200, 1200, 1200])
    row["period_err_days"] = 0.1
    recovery, = triage._catalog_recovery(lc, event, [row], [])
    assert all(t["state"] == "uncertain_ephemeris" for t in recovery["phase_diagnostic"]["trials"])
    assert not recovery["phase_diagnostic"]["ambiguous_repeat"]
    row["period_err_days"] = 0.
    other = dict(row, toi="101.02", t0_bjd=MID)
    recovery, _ = triage._catalog_recovery(lc, event, [row, other], [])
    assert all(t["state"] == "primary_contamination" for t in recovery["phase_diagnostic"]["trials"])
    assert not recovery["phase_diagnostic"]["ambiguous_repeat"]


def _guards():
    return {"gap_sap": {"state": "passed"}, "scattered_light": {"state": "passed"}}


def test_analyze_sector_passes_held_out_photometry_to_independent_checker(tmp_path, monkeypatch):
    discovery, held_out = _product(101, 1), _product(101, 3)
    times = [MID + PERIOD - 1, MID + PERIOD + 1]
    light_curve = SimpleNamespace(t=times, q=[0, 0], ok=SimpleNamespace(sum=lambda: 2), col={"PDCSAP_FLUX": [1., 1.]})
    vet = SimpleNamespace(sinusoidal_variability_guard=lambda lc, siblings: {"state": "passed"})
    monkeypatch.setitem(sys.modules, "cygnus.campaign.vet", vet)
    monkeypatch.setattr(triage, "_load_spoc", lambda *args: (light_curve, {"DATA_REL": 1}))
    monkeypatch.setattr(triage, "_sliding_boxes", lambda *args: [{"mid_bjd": MID + PERIOD, **_guards()}])
    monkeypatch.setattr(triage, "_event_guards", lambda *args: _guards())
    monkeypatch.setattr(triage, "_catalog_recovery", lambda *args: [])
    photometry = Mock(side_effect=lambda item: (item["time_bjd_tdb"],))
    monkeypatch.setattr(triage.t3_packets, "_photometry", photometry)
    monkeypatch.setattr(triage.t3_packets, "_measure_window", lambda *args: {"state": "detected"})
    event = {"label": "E1", "product": discovery, "mid_bjd": MID, "duration_h": 2, "depth_ppm": 800}
    target = {"name": "TOI-101.01", "tic": 101, "best_event": event, "catalog_tois": [],
              "products": [discovery], "used_sectors": [1]}
    aliases = {"candidates": [{"event_bjd": MID, "product": discovery, "allowed_periods_days": [PERIOD]}]}
    result = triage.analyze_sector(tmp_path / held_out, {"sector": 3, "product_id": held_out, "archive": "MAST"},
                                   target, aliases, Event())
    assert result["independent"]["state"] == "passed"
    assert "archive_errors" not in result["independent"]
    assert result["independent"]["products"][0]["product_id"] == held_out
    trial, = result["independent"]["tested_epochs"]
    assert trial["predicted_bjd_tdb"] == MID + PERIOD and trial["guards"] == _guards()
    assert photometry.call_args.args[0]["flux"] is light_curve.col["PDCSAP_FLUX"]
    assert triage._held_out_decision([result], event) == (None, True)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    def catalogue_rows(tic):
        data = dict.fromkeys(triage.triage_ephemeris._COLUMNS["toi"], "0")
        data.update(toi=f"{tic}.01", tid=str(tic), pl_tranmid=str(MID - 2),
                    pl_orbper="7", pl_trandurh="2")
        rows = [data]
        if tic == 104:
            rows.append(dict(data, toi="104.02", pl_tranmid=str(MID - PERIOD)))
        return {"toi": {"state": "passed", "rows": rows}, "pscomppars": {"state": "passed", "rows": []}}

    monkeypatch.setattr(triage.triage_ephemeris, "query_exact_tic", catalogue_rows)
    state = tmp_path / "state"
    paths = {"root": tmp_path, "handbacks_dirs": [tmp_path / "handbacks"], "peer_plans_dir": None,
             "spoc_db": tmp_path / "spoc.sqlite", "state_dir": state,
             "progress_file": state / "t2_triage_progress.json", "workers_file": state / "live_workers_t2_triage.json",
             "output_dir": state / "reports"}
    paths["spoc_db"].touch()
    capsule = paths["handbacks_dirs"][0] / "cloud-a"
    rows = [(_stage(capsule, tic, loc="inconclusive" if tic in {102, 103} else "passed")[0], "completed", "T2")
            for tic in (101, 102, 103, 104)]
    _handback(capsule, rows)
    catalog = triage._parse_exofop(CSV)
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *args, **kwargs: (catalog, {"n_rows": 3}))
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda tic, **kwargs: [
        {"sector": 3, "product_id": _product(tic, 3)},
    ])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *args: [])
    # The triage crowding census is a live Gaia query; fixtures stay offline.
    monkeypatch.setattr(triage, "_crowding_census", lambda target, event, out: {
        "state": "not_tested", "note": "offline fixture"})
    monkeypatch.setattr(triage, "_gaia_dr4_alias_check", lambda target, event, aliases, held, census: {
        "state": "not_tested", "note": "offline fixture"})
    monkeypatch.setattr(triage.triage_external, "query_exofop_target", lambda tic, cache_dir, **kw: {
        "state": "passed", "data": {"planet_parameters": []}})
    monkeypatch.setattr(triage.triage_external, "run_external_archive_checks", lambda target, event, cache_dir, **kw: {
        "exofop_target": {"state": "passed", "data": {"planet_parameters": []}},
        "exoclock": {"state": "passed", "matched": False},
        "ztf": {"state": "not_tested", "coverage": "outside_footprint"},
        "asassn": {"state": "passed", "meaningful_precision": False, "variable_matches": []},
        "searched_archives": ["ExoFOP-TESS", "ExoClock", "IRSA-ZTF", "ASAS-SN"],
        "meaningful_ground_coverage": False,
        "archive_errors": [],
    })
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": [1], "sector_details": {"1": {"sector": 1}},
    })
    paths["state_dir"].mkdir()
    return paths


@pytest.mark.parametrize(("measured", "catalog", "expected"), [
    (False, ("1200", str(MID + 1), "4.25"), (1200.0, None, MID + 1, 4.25)),
    (True, ("1200", str(MID + 1), "4.25"), (-80.0, 100.0, MID, 4.25)),
    (False, (-1200, "NaN", "Infinity"), (None, None, None, None)),
    (False, (True, True, True), (None, None, None, None)),
])
def test_triage_summary_uses_catalog_photometry_without_vetted_event(archive, measured, catalog, expected):
    capsule = archive["handbacks_dirs"][0] / "catalog-photometry"
    slug, stage = _stage(capsule, 111, depth_ppm=-80.0)
    _handback(capsule, [(slug, "completed", "T2")])
    fields = ("depth_ppm", "t0_bjd", "period_days")
    _json(capsule / "LINEAGE.json", {"targets": {slug: dict(zip(fields, catalog))}})
    _json(stage / "SOURCE_ROW.json", _read(stage / "SOURCE_ROW.json") | dict.fromkeys(fields))
    if not measured:
        _json(stage / "vetting/vetting.json", {"events": []})

    target, = triage.build_inventory(triage.discover_targets([capsule]), {}, spoc_db=archive["spoc_db"])
    assert (target["best_event"] is not None) == measured
    assert all(target[f"catalog_{field}"] is None or type(target[f"catalog_{field}"]) is float for field in fields)
    target["follow_held_out"] = False
    options = triage.Options(revet_discovery=False, run_prf=False, use_tesscut=False, use_external_archives=False)
    result = triage._triage_target(archive["root"], target, "t2-triage-v7-b01", stage, stage, options,
                                   Event(), lambda _: None, {})
    summary = live_stream._progress_target(result["target"])
    assert summary["tier"] == "T2"
    assert tuple(summary[field] for field in ("depth_ppm", "depth_err_ppm", "event_bjd", "period_days")) == expected


def _held_out_result(provenance, *, detected=False):
    trial = {"period_days": PERIOD, "state": "inconclusive"}
    if detected:
        trial.update(state="detected", predicted_bjd_tdb=MID + PERIOD, catalog_matches=[], guards=_guards())
    return {**provenance, "independent": {"tested_epochs": [trial], "state": "passed" if detected else "inconclusive"},
            "catalog_recovery": [], "variability": {"state": "passed"},
            "sliding_dips": [{"mid_bjd": MID + PERIOD, **_guards()}] if detected else []}


def _prf_result(name, winner):
    scores = {name: 30, "Gaia DR3 11": 30}
    scores[winner] = 0
    fit = {"best": winner, "chi2": scores}
    return {"state": "passed", "result": {"per_floor": {"0.01": fit, "0.05": fit}},
            "planar_background": {floor: dict(fit, background_only_chi2=40) for floor in ("0.01", "0.05")}}


def test_run_batches_keeps_tic_and_lookalike_slug_receipts_distinct(archive):
    capsule = archive["handbacks_dirs"][0] / "cloud-slug"
    slug, _ = _stage(capsule, None, slug="tic-101")
    _handback(capsule, [(slug, "completed", "T2")])
    options = triage.Options(max_held_out_sectors=0, run_prf=False)

    assert triage.run_batches(**archive, workers=1, options=options) == 1
    batch, = _read(archive["progress_file"])["batches"]
    rows = {row["tic"]: row for row in batch["targets"]}
    dossier = archive["output_dir"] / batch["cycle"]
    assert rows[101]["slug"] != rows[None]["slug"] == slug
    assert _read(dossier / "tic-101/TRIAGE.json")["target"] == rows[101]
    assert _read(dossier / "slug-tic-101/TRIAGE.json")["target"] == rows[None]
    ledger = _read(archive["state_dir"] / "t2_triage_ledger.json")
    assert ledger["targets"]["tic:101"]["target"] == rows[101]
    assert ledger["targets"]["slug:tic-101"]["target"] == rows[None]


def test_run_batches_triages_held_out_sectors_and_prf_then_skips_completed_tics(archive, monkeypatch):
    downloads = []
    prf_tics = []

    def fetch(pid, path, cap):
        path.write_bytes(b"Mock FITS")
        downloads.append(path)
        assert cap == triage.MAX_LC_BYTES
        return {"product_id": pid, "archive": "MAST", "sha256": triage.sha256_file(path)}

    def analyze(path, provenance, target, aliases, stop):
        assert path.is_file() and path.parent.name == f"tic-{target['tic']}"
        assert provenance["sector"] == 3
        assert aliases["candidates"][0]["allowed_periods_days"] == [PERIOD]
        return _held_out_result(provenance, detected=target["tic"] == 101)

    def fit(root, target, event, out, scratch, options, stop):
        prf_tics.append(target["tic"])
        assert not list(scratch.glob("*.fits"))
        winner = "Gaia DR3 11" if target["tic"] == 102 else target["name"]
        return _prf_result(target["name"], winner)

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage, "analyze_sector", analyze)
    monkeypatch.setattr(triage, "_prf_fit", fit)
    snapshots = []
    write_status = triage.WorkerStatus._write

    def record_status(status):
        write_status(status)
        snapshots.append(_read(status.path))

    monkeypatch.setattr(triage.WorkerStatus, "_write", record_status)
    assert triage.run_batches(**archive, run="regression", workers=2, batch_size=3, max_batches=1) == 1
    assert sorted(prf_tics) == [101, 102, 103]
    assert {path.name for path in downloads} == {_product(tic, 3) for tic in (101, 102, 103)}
    assert len(downloads) == 3 and all(not path.exists() for path in downloads)

    progress = _read(archive["progress_file"])
    assert progress["schema"] == "cygnus.t2_triage_progress/1"
    batch, = progress["batches"]
    cycle = "t2-triage-regression-b01"
    assert batch["cycle"] == cycle and batch["exit_code"] == 0 and batch["elapsed_s"] >= 0
    live_stream._utc(batch["finished_utc"])
    outcomes = {101: ("T3", "promoted_t3"), 102: ("T2", "t2_held_inconclusive"), 103: ("T2", "t2_held_inconclusive")}
    dispositions = {"promoted_t3": 1, "t2_held_inconclusive": 2}
    assert batch["counts"] == {"T3": 1, "closed": 0, "T2": 2, "incomplete": 0}
    assert batch["transitions"] == {"t2_to_t3": 1, "t2_to_closed": 0, "t2_held": 2, "dispositions": dispositions}
    assert batch["inventory_buckets"] == {"T3_PRIORITY_1": 1, "TOP_INCONCLUSIVE": 2, "KNOWN_OR_SECONDARY": 1}
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    ledger = _read(ledger_file)
    assert ledger["schema"] == "cygnus.t2_triage_ledger/1" and ledger["active"] is None
    assert set(ledger["targets"]) == {"tic:101", "tic:102", "tic:103"}
    assert _read(archive["output_dir"] / cycle / "BATCH.json") == batch
    assert [target["tic"] for target in batch["targets"]] == list(outcomes)
    for target in batch["targets"]:
        tier, disposition = outcomes[target["tic"]]
        assert (target["tier"], target["disposition"], target["prior_tier"], target["batch"]) == (tier, disposition, "T2", cycle)
        transition, = target["transitions"]
        live_stream._utc(transition["utc"])
        assert transition == {"batch": cycle, "from_tier": "T2", "to_tier": tier,
                              "disposition": disposition, "utc": transition["utc"]}
        assert live_stream._progress_target(target) == target
        entry = ledger["targets"][f"tic:{target['tic']}"]
        dossier = archive["output_dir"] / cycle / f"tic-{target['tic']}"
        assert entry["target"] == target and entry["result_sha256"] == triage.sha256_file(dossier / "TRIAGE.json")
        assert _read(dossier / "TRIAGE.json")["transitions"] == [transition]
        assert _read(dossier / "sky_record.json")["status"] == "completed"

    neighbor = _read(archive["output_dir"] / cycle / "tic-102" / "TRIAGE.json")
    assert neighbor["prf"]["preference"] == "neighbor_preferred"
    assert "flux budget" in neighbor["prf"]["closure_note"]

    events = [snapshot["recent_events"][-1] for snapshot in snapshots[1:-1]]
    stages = ["triage_gate", "held_out", "prf_fit", "dispose", "deliver"]
    for tic in (101, 102, 103):
        assert [row["stage"] for row in events if row["tic"] == tic] == stages
    assert {row["stage"] for row in events} == {*stages, "idle"}
    for row in events:
        live_stream._validate_worker_event(row)
    assert all(row["stage"] == "idle" and row["tic"] is None for row in snapshots[-1]["workers"])

    recovery = archive["handbacks_dirs"][0] / "t1-recovery-v7-b01" / "cloud-b"
    alias, _ = _stage(recovery, 101, slug="toi-890-01")
    _handback(recovery, [(alias, "completed", "T2")], packed="2026-11-28T15:00:00Z")
    assert triage.run_batches(**archive, run="regression", workers=1) == 1
    batches = _read(archive["progress_file"])["batches"]
    assert batches[0] == batch and batches[1]["cycle"] == "t2-triage-regression-b02"
    assert [row["disposition"] for row in batches[1]["targets"]] == ["closed_known_ephemeris"]
    assert set(_read(ledger_file)["targets"]) == {"tic:101", "tic:102", "tic:103", "tic:104"}
    assert len(downloads) == 3
    assert triage.run_batches(**archive, run="regression", workers=1) == 0
    assert _read(archive["progress_file"])["batches"] == batches


@pytest.mark.parametrize("veto", ["ruled_out", "inconsistent_dip", "truncated"])
def test_held_out_repeat_requires_alias_to_survive_other_sectors(veto):
    detection = _held_out_result({"sector": 3}, detected=True)
    other = _held_out_result({"sector": 4})
    if veto == "truncated":
        other["independent"]["truncated_aliases"] = [{"period_days": PERIOD}]
    else:
        other["independent"]["tested_epochs"][0]["state"] = veto
    assert triage._held_out_decision([detection, other], {"duration_h": 2.0}) == (None, False)
    other["catalog_recovery"] = [{"state": "failed"}]
    assert triage._held_out_decision([detection, other], {"duration_h": 2.0}) == ("closed_ephemeris_drift", False)


@pytest.mark.parametrize(("download_fails", "purge"), [(False, True), (True, True), (False, False)])
def test_prf_loader_cleans_its_target_pixel_file(tmp_path, monkeypatch, download_fails, purge):
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "cygnus.analysis.prf", SimpleNamespace(fit_deficit=Mock(), source_model=Mock()))
    monkeypatch.setitem(sys.modules, "cygnus.cloud_diagnostics", SimpleNamespace(_prf=Mock()))
    scratch = tmp_path / "scratch" / "tic-101"
    scratch.mkdir(parents=True)
    census = tmp_path / "gaia.csv"
    census.touch()
    product = _product(101, 1)
    pixels_path = scratch / product.replace("_lc.fits", "_tp.fits")
    pixels = {"provenance": {}}

    def fetch(pid, path, cap):
        assert path == pixels_path and path.name == pid and cap == triage.MAX_PRF_BYTES
        path.write_bytes(b"Mock pixel FITS")
        if download_fails:
            raise OSError("interrupted download")
        return {"url": "https://example.test/pixels"}

    def read_pixels(root, path, target, event, provenance):
        assert path.is_file() and root == tmp_path
        assert provenance["id"] == pixels_path.name
        return pixels

    def build(root, stage, out, *, target, tpf_loader, prf_loader):
        assert target["defining_events"] == {"E1": MID}
        value = tpf_loader(target, {"gaia_neighbours": {"source_file": census.name}})
        if download_fails:
            assert value is None
        else:
            assert value == {"provenance": {"url": "https://example.test/pixels"}}
        assert pixels_path.exists() is (not purge)
        return {"built": False, "reason": "No reusable calibration in this fixture"}

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage.t3_packets, "_tpf_inputs", read_pixels)
    monkeypatch.setattr(triage.t3_packets, "build_prf_packet_from_stage", build)
    report = triage._prf_fit(tmp_path, {"tic": 101, "stage": str(tmp_path)},
                             {"product": product, "label": "E1", "mid_bjd": MID},
                             tmp_path / "report", scratch, triage.Options(purge_scratch=purge), Event())
    assert report["state"] == "not_tested" and report["retryable"] == download_fails
    assert pixels_path.exists() is (not purge)


def test_retryable_held_out_error_is_cleaned_and_retried_on_restart(archive, monkeypatch):
    downloads = []

    def fetch(pid, path, cap):
        path.write_bytes(b"Partial mock FITS")
        downloads.append(path)
        if len(downloads) == 1:
            raise OSError("interrupted download")
        return {"product_id": pid, "archive": "MAST", "sha256": triage.sha256_file(path)}

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage, "analyze_sector", lambda path, provenance, *args: _held_out_result(provenance, detected=True))
    options = triage.Options(run_prf=False)
    for _ in range(2):
        assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
        assert all(not path.exists() for path in downloads)
    first, second = _read(archive["progress_file"])["batches"]
    failed, = first["targets"]
    retried, = second["targets"]
    assert failed["tic"] == retried["tic"] == 101
    assert failed["tier"] == "incomplete" and failed["transitions"] == [] and first["counts"]["incomplete"] == 1
    assert retried["disposition"] == "promoted_t3" and len(retried["transitions"]) == 1
    assert len(downloads) == 2 and downloads[0] != downloads[1]


@pytest.mark.parametrize(("first_listing", "error"), [
    (OSError("calibration download interrupted"), "OSError: calibration download interrupted"),
    ("<html><h1>Maintenance</h1><p>Example: tess20200101-prf-1-1-row0200-col0200.fits</p></html>",
     "OSError: The TESS PRF directory response did not list calibration FITS files."),
])
def test_prf_calibration_listing_failure_leaves_tic_eligible(archive, monkeypatch, first_listing, error):
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "cygnus.analysis.prf", SimpleNamespace(fit_deficit=Mock(), source_model=Mock()))
    monkeypatch.setitem(sys.modules, "cygnus.cloud_diagnostics", SimpleNamespace(_prf=Mock()))
    build_inventory = triage.build_inventory
    monkeypatch.setattr(triage, "build_inventory", lambda *args, **kwargs: [
        row for row in build_inventory(*args, **kwargs) if row["tic"] == 102
    ])
    census = archive["root"] / "gaia.csv"
    census.touch()
    monkeypatch.setattr(triage.t3_packets, "_stage_events", lambda *args: (
        [{"label": "E1", "gaia_neighbours": {"source_file": census.name}}], None,
    ))
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"url": "https://example.test/pixels"})
    detector = {"sector": 1, "camera": 1, "ccd": 1, "row": 100, "column": 100}
    monkeypatch.setattr(triage.t3_packets, "_tpf_inputs", lambda *args: {"detector": detector, "provenance": {}})
    valid_listing = '<a href="tess20200101-prf-1-1-row0200-col0200.fits">Calibration</a>'
    listings = Mock(side_effect=[first_listing, valid_listing])

    def fetch_index(url, path, **kwargs):
        assert url.endswith("/start_s0001/cam1_ccd1/") and path.name == "index.html"
        path.write_text(listings(), encoding="utf-8")
        return {"http_status": 200, "truncated": False}

    monkeypatch.setattr(netio, "fetch_to_file", fetch_index)
    options = triage.Options(max_held_out_sectors=0)

    ledger = archive["state_dir"] / "t2_triage_ledger.json"
    assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
    first, = _read(archive["progress_file"])["batches"]
    assert [(row["tic"], row["tier"]) for row in first["targets"]] == [(102, "incomplete")]
    assert "tic:102" not in _read(ledger)["targets"]
    receipt = _read(archive["output_dir"] / first["cycle"] / "tic-102/TRIAGE.json")
    assert receipt["prf"]["retryable"] is True
    assert receipt["errors"] == [error]

    assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
    _, second = _read(archive["progress_file"])["batches"]
    assert [(row["tic"], row["tier"]) for row in second["targets"]] == [(102, "T2")]
    assert _read(ledger)["targets"]["tic:102"]["cycle"] == second["cycle"]
    assert listings.call_count == 2


def _cli_args(archive):
    return ["--handbacks-dir", str(archive["handbacks_dirs"][0]), "--state-dir", str(archive["state_dir"]),
            "--spoc-db", str(archive["spoc_db"]), "--workers", "1", "--max-held-out-sectors", "0", "--no-prf"]


@pytest.mark.parametrize(("flags", "sizes"), [
    (["--once", "--max-batches", "3", "--batch-size", "2"], [2]),
    (["--max-batches", "2", "--batch-size", "1"], [1, 1]),
    (["--max-batches", "0", "--batch-size", "3"], [3, 1]),
])
def test_cli_batch_limits(archive, flags, sizes):
    assert run_t2_triage.main(_cli_args(archive) + flags) == 0
    batches = _read(archive["progress_file"])["batches"]
    assert [len(row["targets"]) for row in batches] == sizes
    assert [row["cycle"] for row in batches] == [f"t2-triage-v7-b{i:02d}" for i in range(1, len(sizes) + 1)]


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_cli_signal_clears_lanes_and_resumes_active_batch(archive, monkeypatch, signum):
    run = triage.run_batches
    previous_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}

    def signal_after_checkpoint(**kwargs):
        notify = kwargs["notify"]

        def interrupt(message):
            notify(message)
            if message.startswith("Checkpointed"):
                signal.raise_signal(signum)

        return run(**dict(kwargs, notify=interrupt))

    monkeypatch.setattr(triage, "run_batches", signal_after_checkpoint)
    status = triage.WorkerStatus(archive["workers_file"])
    status.update(0, "t2-triage-v7-b01", "held_out", {"name": "TOI-101.01", "slug": "toi-101-01",
                                                    "tic": 101, "ra_deg": 15.0, "dec_deg": -2.0})
    argv = _cli_args(archive) + ["--once", "--batch-size", "2"]
    assert run_t2_triage.main(argv) == 128 + signum
    assert {sig: signal.getsignal(sig) for sig in previous_handlers} == previous_handlers
    worker, = _read(archive["workers_file"])["workers"]
    assert worker["stage"] == "idle"
    assert all(worker[field] is None for field in ("target", "tic", "slug", "ra_deg", "dec_deg"))
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    ledger = _read(ledger_file)
    assert not archive["progress_file"].exists()
    assert ledger["active"]["cycle"] == "t2-triage-v7-b01"
    assert [row["tic"] for row in ledger["active"]["pending"]] == [102]
    checkpoint = ledger["targets"]["tic:101"]

    monkeypatch.setattr(triage, "run_batches", run)
    monkeypatch.setattr(triage, "discover_targets", Mock(side_effect=AssertionError("Should resume active batch")))
    assert run_t2_triage.main(argv) == 0
    batch, = _read(archive["progress_file"])["batches"]
    assert [row["tic"] for row in batch["targets"]] == [101, 102]
    assert batch["cycle"] == "t2-triage-v7-b01"
    ledger = _read(ledger_file)
    assert ledger["active"] is None and ledger["targets"]["tic:101"] == checkpoint


def test_triage_capability_migration_and_selective_requeue():
    target = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "follow_held_out": True}
    restricted = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    full = triage.Options(run_prf=True, max_held_out_sectors=2, use_hlsp=True)
    legacy = {"target": {"tier": "T2"}}
    assert triage._triage_needs_retry(legacy, triage._triage_capabilities(target, restricted))
    first = {**legacy, "capabilities": triage._triage_capabilities(target, restricted)}
    assert not triage._triage_needs_retry(first, triage._triage_capabilities(target, restricted))
    assert triage._triage_needs_retry(first, triage._triage_capabilities(target, full))
    updated = {**legacy, "history": [first], "capabilities": triage._triage_capabilities(target, full)}
    assert not triage._triage_needs_retry(updated, triage._triage_capabilities(target, full))
    assert not triage._triage_needs_retry(updated, triage._triage_capabilities(target, restricted))
    for tier in ("closed", "T3"):
        assert not triage._triage_needs_retry({"target": {"tier": tier}}, triage._triage_capabilities(target, full))
    no_follow = {**target, "follow_held_out": False}
    stamp = triage._triage_capabilities(no_follow, full)
    assert stamp["hlsp"] is False and stamp["held_out_sectors"] == 0
    assert triage._triage_capabilities({**target, "tic": None}, full)["hlsp"] is False
    assert triage._triage_capabilities({**target, "best_event": None}, triage.Options(
        run_prf=True, max_held_out_sectors=2, use_hlsp=True, revet_discovery=False,
    ))["prf"] is False
    assert triage._triage_capabilities({**target, "best_event": {"closure": "closed_gap_artifact"}}, full)["prf"] is False


def test_triage_retry_preserves_legacy_receipts_and_migrates_alias(archive, monkeypatch):
    import copy

    source = {"tic": 101, "slug": "new-alias", "identity_slugs": ["new-alias", "old-alias"],
              "best_event": {"label": "E1"}, "bucket": "T3_PRIORITY_1"}
    old_target = {"tic": None, "slug": "old-alias", "tier": "T2", "batch": "t2-triage-v7-b01"}
    old_entry = {"cycle": old_target["batch"], "target": old_target,
                 "identity_slugs": ["old-alias"], "result_sha256": "a" * 64}
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    _json(ledger_file, {"schema": triage.LEDGER_SCHEMA, "targets": {"slug:old-alias": old_entry}, "active": None})
    _json(archive["progress_file"], {"schema": triage.PROGRESS_SCHEMA,
                                     "batches": [{"cycle": old_target["batch"], "targets": [old_target]}]})
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [source])
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(triage, "build_inventory", lambda *a, **kw: [copy.deepcopy(source)])
    observed = []

    def jobs(root, batch, state_dir, output_dir, workers, status, stop, finish):
        for target in batch["pending"]:
            observed.append(batch["cycle"])
            finish(target, {"tic": 101, "slug": target["slug"], "tier": "T2",
                            "disposition": "t2_held_inconclusive", "batch": batch["cycle"]}, "b" * 64)

    monkeypatch.setattr(triage, "_run_jobs", jobs)
    reduced = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    expanded = triage.Options(run_prf=True, max_held_out_sectors=1, use_hlsp=True)
    assert triage.run_batches(**archive, options=reduced, workers=1) == 1
    assert triage.run_batches(**archive, options=reduced, workers=1) == 0
    entry = _read(ledger_file)["targets"]["tic:101"]
    assert entry["history"] == [old_entry]
    assert set(entry["identity_slugs"]) == {"old-alias", "new-alias"}
    assert entry["cycle"] == "t2-triage-v7-b02"
    assert triage.run_batches(**archive, options=expanded, workers=1) == 1
    assert triage.run_batches(**archive, options=expanded, workers=1) == 0
    final = _read(ledger_file)["targets"]["tic:101"]
    assert [e["cycle"] for e in final["history"]] == ["t2-triage-v7-b01", "t2-triage-v7-b02"]
    assert final["cycle"] == "t2-triage-v7-b03"
    assert observed == ["t2-triage-v7-b02", "t2-triage-v7-b03"]


def test_triage_retry_rejects_conflicting_known_tic_aliases():
    previous = {"tic:101": {"target": {"tic": 101, "tier": "closed"}, "identity_slugs": ["same"]}}
    with pytest.raises(ValueError, match="Conflicting previous triage TIC"):
        triage._prior_triage_entry({"tic": 102, "slug": "same", "identity_slugs": ["same"]}, previous)


def test_triage_legacy_active_receipt_is_not_stamped_on_resume(archive, monkeypatch):
    import copy

    source = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "bucket": "T3_PRIORITY_1", "follow_held_out": True}
    cycle = "t2-triage-v7-b01"
    active = {"cycle": cycle, "started_utc": "2026-11-30T00:00:00Z", "pending": [source],
              "options": {"run_prf": False, "exhaustive": False, "max_held_out_sectors": 0,
                          "top_inconclusive": 4, "purge_scratch": True},
              "exofop": {}, "inventory_buckets": {}, "results": {}}
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    _json(ledger_file, {"schema": triage.LEDGER_SCHEMA, "targets": {}, "active": active})
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [source])
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(triage, "build_inventory", lambda *a, **kw: [copy.deepcopy(source)])

    def jobs(root, batch, state_dir, output_dir, workers, status, stop, finish):
        for target in batch["pending"]:
            finish(target, {"tic": 101, "slug": target["slug"], "tier": "T2",
                            "disposition": "t2_held_inconclusive", "batch": batch["cycle"]}, "c" * 64,
                   {"hlsp": {"attempted": 0}})

    monkeypatch.setattr(triage, "_run_jobs", jobs)
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    assert triage.run_batches(**archive, options=options, workers=1, max_batches=1) == 1
    resumed = _read(ledger_file)["targets"]["tic:101"]
    assert "capabilities" not in resumed
    assert resumed["diagnostics"] == {"hlsp": {"attempted": 0}}
    assert _read(archive["progress_file"])["batches"][0]["diagnostics"]["tic:101"] == resumed["diagnostics"]
    assert triage.run_batches(**archive, options=options, workers=1, max_batches=1) == 1
    upgraded = _read(ledger_file)["targets"]["tic:101"]
    assert upgraded["capabilities"]["stage_a"] == 2
    assert upgraded["history"][0] == resumed
    assert triage.run_batches(**archive, options=options, workers=1) == 0


@pytest.mark.parametrize("upgrade", ["prf", "hlsp", "held_out_sectors"])
def test_triage_requeues_only_each_new_applicable_capability(upgrade):
    base = {"stage_a": 2, "prf": False, "hlsp": False, "held_out_sectors": 0}
    entry = {"target": {"tier": "T2"}, "capabilities": base}
    candidate = {**base, upgrade: 1 if upgrade == "held_out_sectors" else True}
    assert triage._triage_needs_retry(entry, candidate)
    upgraded = {"target": {"tier": "T2"}, "capabilities": candidate, "history": [entry]}
    assert not triage._triage_needs_retry(upgraded, candidate)
    assert not triage._triage_needs_retry(upgraded, base)


def test_triage_incomplete_recheck_retains_held_checkpoint_for_next_run(archive, monkeypatch):
    import copy

    source = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "bucket": "T3_PRIORITY_1"}
    original = {"cycle": "t2-triage-v7-b01", "result_sha256": "d" * 64,
                "identity_slugs": source["identity_slugs"],
                "target": {"tic": 101, "slug": source["slug"], "tier": "T2", "batch": "t2-triage-v7-b01"}}
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    _json(ledger_file, {"schema": triage.LEDGER_SCHEMA, "targets": {"tic:101": original}, "active": None})
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [source])
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(triage, "build_inventory", lambda *a, **kw: [copy.deepcopy(source)])
    calls = []

    def jobs(root, batch, state_dir, output_dir, workers, status, stop, finish):
        for target in batch["pending"]:
            calls.append(batch["cycle"])
            tier = "incomplete" if len(calls) == 1 else "T2"
            finish(target, {"tic": 101, "slug": target["slug"], "tier": tier, "batch": batch["cycle"],
                            "disposition": "incomplete_archive" if tier == "incomplete" else "t2_held_inconclusive"},
                   "e" * 64)

    monkeypatch.setattr(triage, "_run_jobs", jobs)
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    assert triage.run_batches(**archive, options=options, workers=1) == 1
    assert _read(ledger_file)["targets"]["tic:101"] == original
    assert triage.run_batches(**archive, options=options, workers=1) == 1
    entry = _read(ledger_file)["targets"]["tic:101"]
    assert entry["history"] == [original] and entry["cycle"] == "t2-triage-v7-b03"
    assert calls == ["t2-triage-v7-b02", "t2-triage-v7-b03"]


@pytest.mark.parametrize("esa_failure", ["transport", "oversize", "html", "bad_row"])
def test_gaia_field_uses_mirror_on_bounded_esa_failure(tmp_path, monkeypatch, esa_failure):
    from hashlib import sha256

    csv_body = (b"source_id,ra,dec,pmra,pmdec,g,separation\n"
                b"111,15,-2,1,2,12,0\n222,15.001,-2,2,3,14,0.001\n")
    bodies = {"oversize": b"x" * (1024**2 + 1), "html": b"<html>maintenance</html>",
              "bad_row": b"source_id,ra,dec,pmra,pmdec,g,separation\nbad,15,-2,1,2,12,0\n"}
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        if "gea.esac.esa.int" in url:
            if esa_failure == "transport":
                raise OSError("ESA unavailable")
            return io.BytesIO(bodies[esa_failure])
        return io.BytesIO(csv_body)

    monkeypatch.setattr(triage, "urlopen", fetch)
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    target = {"ra_deg": 15., "dec_deg": -2., "epoch": "J2015.5", "source_row": {"gaia_dr3_id": "111"}}
    event = {}
    field = triage._gaia_field(target, event, tmp_path)
    receipt = _read(tmp_path / "gaia_dr3.receipt.json")
    first, second = receipt["attempts"]
    assert [entry["status"] for entry in receipt["attempts"]] == ["error", "ok"]
    assert first["table"] == "gaiadr3.gaia_source" and second["table"] == "gaia.dr3lite"
    assert receipt["reference_epoch"] == "J2016.0" and receipt["frame"] == "ICRS"
    assert receipt["target_gaia"] == "111" and receipt["match_method"] == "exact Gaia DR3 ID and position"
    assert second["body_sha256"] == sha256(csv_body).hexdigest()
    assert receipt["sha256"] == triage.sha256_file(field)
    assert len(calls) == 2 and len(event["gaia_neighbours"]["neighbours"]) == 1
    if esa_failure == "oversize":
        assert first["body_complete"] is False and first["bytes_read"] == 1024**2 + 1


def test_gaia_field_both_failed_routes_raise_retryable_and_retain_receipts(tmp_path, monkeypatch):
    def fetch(url, timeout):
        if "gea.esac.esa.int" in url:
            raise OSError("ESA transport")
        return io.BytesIO(b"<html>mirror refused</html>")

    monkeypatch.setattr(triage, "urlopen", fetch)
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    target = {"ra_deg": 15., "dec_deg": -2., "source_row": {}}
    with pytest.raises(OSError, match="both ESA and GAVO"):
        triage._gaia_field(target, {}, tmp_path)
    receipt = _read(tmp_path / "gaia_dr3.receipt.json")
    assert [item["status"] for item in receipt["attempts"]] == ["error", "error"]
    assert "ESA transport" in receipt["attempts"][0]["error"]
    assert "Invalid Gaia census" in receipt["attempts"][1]["error"]


def test_gaia_field_does_not_guess_when_two_sources_are_close(tmp_path, monkeypatch):
    body = (b"source_id,ra,dec,pmra,pmdec,g,separation\n"
            b"111,15,-2,1,2,12,0\n222,15.0001,-2,2,3,14,0.0001\n")
    monkeypatch.setattr(triage, "urlopen", lambda *a, **kw: io.BytesIO(body))
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    target = {"ra_deg": 15., "dec_deg": -2., "source_row": {}}
    event = {}
    assert triage._gaia_field(target, event, tmp_path) is None
    assert not event and _read(tmp_path / "gaia_dr3.receipt.json")["status"] == "inconclusive_identity"


def test_gaia_double_failure_keeps_prf_attempt_incomplete(archive, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "cygnus.analysis.prf", SimpleNamespace(fit_deficit=Mock(), source_model=Mock()))
    monkeypatch.setitem(sys.modules, "cygnus.cloud_diagnostics", SimpleNamespace(_prf=Mock()))
    inventory = triage.build_inventory
    monkeypatch.setattr(triage, "build_inventory", lambda *a, **kw: [
        row for row in inventory(*a, **kw) if row["tic"] == 102
    ])
    monkeypatch.setattr(triage.t3_packets, "_stage_events", lambda *a: ([{"label": "E1"}], None))
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    monkeypatch.setattr(triage, "urlopen", Mock(side_effect=OSError("archive unavailable")))
    options = triage.Options(max_held_out_sectors=0)
    assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
    progress = _read(archive["progress_file"])
    batch, = progress["batches"]
    assert [(row["tic"], row["tier"]) for row in batch["targets"]] == [(102, "incomplete")]
    assert "tic:102" not in _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]
    folder = archive["output_dir"] / batch["cycle"] / "tic-102"
    result = _read(folder / "TRIAGE.json")
    assert result["prf"]["retryable"] is True
    assert "both ESA and GAVO" in result["prf"]["note"]
    assert len(_read(folder / "gaia_dr3.receipt.json")["attempts"]) == 2


def _ffi_row(tic, sector, pipeline, version=1):
    prefix = f"{tic:016d}"
    chunks = "/".join(prefix[i:i + 4] for i in range(0, 16, 4))
    if pipeline == "QLP":
        pid = f"hlsp_qlp_tess_ffi_s{sector:04d}-{prefix}_tess_v{version:02d}_llc.fits"
        uri = f"mast:HLSP/qlp/s{sector:04d}/{chunks}/{pid}"
    else:
        pid = f"hlsp_tess-spoc_tess_phot_{prefix}-s{sector:04d}_tess_v{version}_lc.fits"
        uri = f"mast:HLSP/tess-spoc/s{sector:04d}/target/{chunks}/{pid}"
    return {"target_name": str(tic), "sequence_number": sector, "provenance_name": pipeline, "dataURL": uri}


def test_hlsp_lookup_uses_one_exact_product_per_unused_sector(monkeypatch):
    rows = [_ffi_row(101, 1, "QLP"), _ffi_row(101, 2, "QLP"), _ffi_row(101, 2, "TESS-SPOC"),
            _ffi_row(101, 3, "QLP"), _ffi_row(101, 3, "QLP", 10),
            {**_ffi_row(101, 5, "TESS-SPOC"), "dataURL": "mast:HLSP/test_dvt.fits"}]
    query = Mock(return_value=rows)
    monkeypatch.setattr(triage, "_query_hlsp", query)
    receipt = {}
    products = triage._discover_hlsp({"tic": 101, "used_sectors": [1]}, receipt)
    query.assert_called_once_with({"target_name": "101", "provenance_name": ["QLP", "TESS-SPOC"]},
                                  "target_name,provenance_name,sequence_number,dataURL")
    assert [p["data_uri"] for p in products] == [rows[2]["dataURL"], rows[4]["dataURL"]]
    assert receipt["n_rows"] == 6 and receipt["products"] == products and receipt["queried_utc"]
    for p in products:
        assert triage._sector(p["product_id"]) == p["sector"]


@pytest.mark.parametrize("change", [{"sequence_number": 2}, {"target_name": "100"}, {"provenance_name": "QLP"},
                                    {"dataURL": "mast:HLSP/other/hlsp_tess-spoc_tess_phot_0000000000000101-s0001_tess_v1_lc.fits"}])
def test_hlsp_lookup_rejects_inconsistent_identity(monkeypatch, change):
    monkeypatch.setattr(triage, "_query_hlsp", lambda *args: [_ffi_row(101, 1, "TESS-SPOC") | change])
    with pytest.raises(ValueError, match="Inconsistent MAST metadata"):
        triage._discover_hlsp({"tic": 101, "used_sectors": [9]}, {})


@pytest.mark.parametrize(("lookup", "availability", "tier"), [
    ("empty", "no_independent_data", "T2"), ("outage", "not_tested", "incomplete"),
    ("sector", "available", "T3"),
])
def test_hlsp_fallback_journals_outcomes_and_dispositions(archive, monkeypatch, lookup, availability, tier):
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda *a, **kw: [])
    row = _ffi_row(101, 7, "QLP")
    query = Mock(side_effect=OSError("outage")) if lookup == "outage" else Mock(return_value=[row] if lookup == "sector" else [])
    monkeypatch.setattr(triage, "_query_hlsp", query)
    monkeypatch.setattr(triage, "_fetch_product", lambda pid, *args: {"archive": "MAST", "sha256": "1" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    options = triage.Options(run_prf=False)
    assert triage.run_batches(**archive, options=options, workers=1, batch_size=1, max_batches=1) == 1
    batch, = _read(archive["progress_file"])["batches"]
    receipt = _read(archive["output_dir"] / batch["cycle"] / "tic-101/TRIAGE.json")
    assert receipt["target"]["tier"] == tier
    assert receipt["diagnostics"]["availability"] == availability
    assert receipt["diagnostics"] == batch["diagnostics"]["tic:101"]
    assert receipt["diagnostics"]["attempted_sectors"] == (lookup == "sector")
    assert query.call_count == (2 if lookup == "empty" else 1)
    if lookup != "sector":
        sky = _read(archive["output_dir"] / batch["cycle"] / "tic-101/sky_record.json")
        assert {"name": "Independent alias windows", "state": "not_tested"} in sky["checks"]


@pytest.mark.parametrize(("change", "reason"), [
    ({"best_event": None}, "no_defining_event"), ({"follow_held_out": False}, "outside_followup_budget"),
    ({"discovery_footprint_complete": False}, "missing_identity_or_discovery_footprint"),
    ({"best_event": {"closure": None, "depth_ppm": -200}}, "nonpositive_discovery_depth"),
    ({"best_event": {"closure": "closed_gap_artifact"}}, "discovery_event_closed"),
])
def test_ineligible_target_skips_ffi_without_claiming_absence(monkeypatch, tmp_path, change, reason):
    target = {"tic": 101, "used_sectors": [1], "held_out_products": [], "follow_held_out": True,
              "best_event": {"closure": None, "depth_ppm": 800}} | change
    monkeypatch.setattr(triage, "_query_hlsp", Mock(side_effect=AssertionError("Unexpected query")))
    results, search = triage._stage_b(target, {}, tmp_path, triage.Options(), Event())
    assert not results and search["availability"] == "not_tested" and search["reason"] == reason


@pytest.mark.parametrize("pipeline,cadence", [("QLP", 1800), ("TESS-SPOC", 600), ("QLP", 200)])
def test_ffi_fits_time_flux_quality_and_cadence(tmp_path, pipeline, cadence):
    np = pytest.importorskip("numpy")
    fits = pytest.importorskip("astropy.io.fits")
    pid = _ffi_row(101, 2, pipeline)["dataURL"].rsplit("/", 1)[1]
    path = tmp_path / pid
    corrected = "KSPSAP_FLUX" if pipeline == "QLP" else "PDCSAP_FLUX"
    sap = np.full(90, 100.)
    sap[1] = np.nan
    cols = [fits.Column(name=k, format="D", array=v) for k, v in {
        "TIME": 1900 + np.arange(90) * cadence / 86400, "SAP_FLUX": sap,
        corrected: np.full(90, 20.), corrected + "_ERR": np.ones(90),
    }.items()]
    quality = np.zeros(90, dtype=int)
    quality[2] = 1
    cols.append(fits.Column(name="QUALITY", format="J", array=quality))
    primary = fits.PrimaryHDU()
    primary.header.update(TICID=101, SECTOR=2)
    table = fits.BinTableHDU.from_columns(cols)
    table.header.update(TIMEUNIT="d", TIMESYS="TDB", TIMEREF="SOLARSYSTEM",
                        BJDREFI=2457000, TIMEDEL=cadence / 86400)
    hdus = fits.HDUList([primary, table])
    hdus.writeto(path)
    lc, meta = triage._load_spoc(path, {"tic": 101}, 2)
    assert meta["cadence_s"] == pytest.approx(cadence, abs=.02)
    assert meta["corrected_flux"] == corrected and lc.t[0] == 2458900 and lc.ok.sum() == 88
    assert np.array_equal(lc.analysis_quality == 0, lc.ok)
    assert lc.col["PDCSAP_FLUX_ERR"][0] == pytest.approx(.05)
    for kw, value in (("TICID", 102), ("SECTOR", 1), ("TIMESYS", "UTC"), ("TIMEDEL", .5)):
        header = primary.header if kw in primary.header else table.header
        old = header[kw]
        header[kw] = value
        hdus.writeto(path, overwrite=True)
        with pytest.raises(ValueError):
            triage._load_spoc(path, {"tic": 101}, 2)
        header[kw] = old


def test_ffi_download_uses_bounded_exact_archive_route(tmp_path, monkeypatch):
    row = _ffi_row(101, 7, "QLP")
    pid = row["dataURL"].rsplit("/", 1)[1]
    def fetch(urls, dest, *, timeout_s, max_bytes):
        assert urls[0] == "https://archive.stsci.edu/hlsps/" + row["dataURL"].removeprefix("mast:HLSP/")
        assert timeout_s == 30 and max_bytes == triage.MAX_LC_BYTES
        dest.write_bytes(b"fixture")
        return urls[0], {"bytes": 7, "sha256": triage.sha256_file(dest)}
    monkeypatch.setattr(triage.spoc_index, "fetch_spoc_product", fetch)
    rec = triage._fetch_product(pid, tmp_path / pid, triage.MAX_LC_BYTES)
    assert rec["archive"] == "MAST" and rec["sha256"] == triage.sha256_file(tmp_path / pid)


def test_reviewed_prior_art_and_preselected_alias_are_required(archive, monkeypatch):
    stage = archive["handbacks_dirs"][0] / "cloud-a/targets/toi-101-01/T2"
    sky = _read(stage / "sky_record.json")
    sky["checks"][0]["state"] = "inconclusive"
    _json(stage / "sky_record.json", sky)
    aliases = _read(stage / "period_aliases.json")
    aliases["candidates"][0]["allowed_periods_days"].append(3.5)
    _json(stage / "period_aliases.json", aliases)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    assert b["targets"][0]["tier"] == "T2"
    assert set(b["diagnostics"]["tic:101"]["unmet_promotion_gates"]) == {"one_preselected_alias", "reviewed_event_time_prior_art"}


def test_held_retry_matches_capabilities_from_one_attempt_on_same_inputs():
    full = {"stage_a": 2, "prf": 2, "hlsp": True, "held_out_sectors": 4, "inputs_sha256": "x"}
    entry = {"target": {"tier": "T2"}, "capabilities": full | {"held_out_sectors": 1},
             "history": [{"capabilities": full | {"hlsp": False}}]}
    assert triage._triage_needs_retry(entry, full)
    assert not triage._triage_needs_retry(entry, full | {"hlsp": False})
    assert triage._triage_needs_retry(entry, full | {"inputs_sha256": "y"})


def test_cli_restore_consumes_progress_committed_in_drive_ledger(archive):
    cycle = 't2-triage-v7-b01'
    old = {'cycle': cycle, 'counts': {'T2': 3}, 'targets': []}
    ledger = archive['state_dir'] / 't2_triage_ledger.json'
    _json(ledger, {'schema': triage.LEDGER_SCHEMA, 'active': None, 'targets': {},
                   'checkpoint_progress': {'schema': triage.PROGRESS_SCHEMA, 'batches': [old]}})
    archive['progress_file'].write_text('partial external copy')
    assert run_t2_triage.main(_cli_args(archive) + ['--once', '--no-hlsp']) == 0
    first, second = _read(archive['progress_file'])['batches']
    assert first == old and second['cycle'] == 't2-triage-v7-b02'
    assert 'checkpoint_progress' not in _read(ledger)
    rec = _read(archive['output_dir'] / second['cycle'] / 'tic-101/TRIAGE.json')
    assert rec['options']['use_hlsp'] is False


def test_closed_event_preserves_sibling_identity_at_t2(archive):
    capsule = archive['handbacks_dirs'][0] / 'cloud-z'
    slug, _ = _stage(capsule, 104, slug='toi-401-01')
    _handback(capsule, [(slug, 'completed', 'T2')], packed='2026-11-29T10:23:40Z')
    triage.run_batches(**archive, options=triage.Options(run_prf=False, max_held_out_sectors=0))
    b, = _read(archive['progress_file'])['batches']
    info = b['diagnostics']['tic:104']
    assert info['event_disposition'] == 'closed_known_ephemeris'
    assert info['attempted_sectors'] == 0 and info['reason'] == 'discovery_event_closed'
    assert next(r['tier'] for r in b['targets'] if r['tic'] == 104) == 'T2'


def test_stale_orphan_receipt_cannot_finish_active_checkpoint(archive, monkeypatch):
    options = triage.Options(run_prf=False, max_held_out_sectors=0)
    runner = triage._run_jobs
    def interrupted(root, batch, state_dir, output_dir, workers, status, stop, finish):
        def crash_after_delivery(*args):
            raise RuntimeError('interrupted before ledger commit')
        runner(root, batch, state_dir, output_dir, workers, status, stop, crash_after_delivery)
    monkeypatch.setattr(triage, '_run_jobs', interrupted)
    with pytest.raises(RuntimeError, match='interrupted before'):
        triage.run_batches(**archive, workers=1, max_batches=1, batch_size=1, options=options)
    receipt = next(archive['output_dir'].rglob('TRIAGE.json'))
    saved = _read(receipt)
    saved['discovery']['inputs'] = {}
    _json(receipt, saved)
    monkeypatch.setattr(triage, '_run_jobs', runner)
    with pytest.raises(ValueError, match='differs from the frozen batch'):
        triage.run_batches(**archive, workers=1, max_batches=1, batch_size=1, options=options)
    assert not _read(archive['state_dir'] / 't2_triage_ledger.json')['targets']


def test_held_out_rechecks_sector_and_tic_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, '_fetch_product', Mock(side_effect=AssertionError('Unexpected fetch')))
    target = {'tic': 101, 'used_sectors': [1]}
    products = [{'sector': 1, 'product_id': _product(101, 1)}, {'sector': 2, 'product_id': _product(102, 2)}]
    results = triage._held_out(target, {}, tmp_path, triage.Options(), Event(), products)
    assert len(results) == 2 and all('error' in item for item in results)


def test_ffi_short_discovery_duration_cannot_veto_or_confirm_alias(monkeypatch, tmp_path):
    class Mask:
        def sum(self):
            return 72

    lc = SimpleNamespace(t=[], q=[], ok=Mask(), col={'PDCSAP_FLUX': []})
    header = {'cadence_s': 1800}
    monkeypatch.setattr(triage, '_load_spoc', lambda *a: (lc, header))
    monkeypatch.setattr(triage, '_sliding_boxes', lambda *a: [])
    monkeypatch.setattr(triage, '_catalog_recovery', lambda *a: [])
    monkeypatch.setitem(sys.modules, 'cygnus.campaign.vet',
                        SimpleNamespace(sinusoidal_variability_guard=lambda *a: {'state': 'passed'}))
    monkeypatch.setattr(triage.t3_packets, 'check_independent_sky', Mock(side_effect=AssertionError('Unresolved duration')))
    target = {'best_event': {'duration_h': 1}, 'catalog_tois': [], 'products': [], 'used_sectors': [1]}
    result = triage.analyze_sector(tmp_path, {'pipeline': 'QLP', 'sector': 2}, target, {}, Event())
    assert result['independent']['state'] == 'not_tested' and not result['independent']['tested_epochs']
    assert triage._held_out_decision([result], target['best_event']) == (None, False)


def test_circular_alias_dip_without_catalog_eb_stays_unresolved(tmp_path):
    _, stage = _stage(tmp_path, 101, checks={triage.CHECKS["secondary"]: ["failed", "dip at a circular alias"]})
    ev, = _read(stage / 'vetting/vetting.json')['events']
    nulls = _read(stage / 'event_null.json')['events']
    gate = triage._measure_gate(ev, {}, nulls, [], None)
    assert gate['bucket'] == 'KNOWN_OR_SECONDARY' and gate['closure'] is None
    eb = {'toi': '101.02', 'disp': 'EB', 'period_days': 7., 't0_bjd': MID - 3.5,
          'duration_h': 2., 'period_err_days': 0., 'epoch_err_days': 0.}
    assert triage._measure_gate(ev, {}, nulls, [eb], None)['closure'] == 'closed_secondary_eb'


def test_period_agreement_with_stellar_modulation_is_diagnostic(archive, monkeypatch):
    stage = archive['handbacks_dirs'][0] / 'cloud-a/targets/toi-101-01/T2'
    vet = _read(stage / 'vetting/vetting.json')
    vet['events'][0]['checks'][triage.CHECKS['variability']] = ['failed', 'fixture']
    _json(stage / 'vetting/vetting.json', vet)
    monkeypatch.setattr(triage, '_fetch_product', lambda *a: {'archive': 'MAST', 'sha256': 'a' * 64})
    def analyze(path, rec, *args):
        return _held_out_result(rec, detected=True) | {'variability': {'state': 'failed', 'peak_period_days': PERIOD}}
    monkeypatch.setattr(triage, 'analyze_sector', analyze)
    triage.run_batches(**archive, options=triage.Options(run_prf=False, exhaustive=True))
    batch, = _read(archive['progress_file'])['batches']
    assert next(row['tier'] for row in batch['targets'] if row['tic'] == 101) == 'T2'
    assert batch['diagnostics']['tic:101']['variability_period_agreement']


def test_post_b20_ledger_keeps_settled_closures_and_requeues_all_holds(tmp_path, monkeypatch):
    from pathlib import Path

    snapshot = Path(__file__).resolve().parents[1] / "state/triage_research/t2_triage_ledger_v2_post_b20.json"
    if not snapshot.exists():
        pytest.skip("Post-b20 Drive checkpoint is staged locally for the migration rehearsal")
    assert triage.sha256_file(snapshot) == '982c342c85e8feba77834dd816754413bc6e1cc7f17fe8b037d9ac71a5739d87'
    original = triage._load_document(snapshot, triage.LEDGER_SCHEMA, {})
    state = tmp_path / "state"
    ledger_file = state / "t2_triage_ledger.json"
    _json(ledger_file, original)
    entries = original["targets"]
    closed = {k for k, entry in entries.items() if entry["target"]["tier"] == "closed"}
    held = set(entries) - closed
    assert (len(closed), len(held)) == (117, 138)
    assert sum(not entries[key].get("capabilities") for key in held) == 6
    inventory = [dict(e["target"], identity_slugs=e["identity_slugs"], bucket="ARTIFACT_OR_WEAK",
                      best_event=None, inputs={}, used_sectors=[], held_out_products=[]) for e in entries.values()]
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: inventory)
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(triage, "build_inventory", lambda discovered, *a, **kw: discovered)

    # Replay queue selection even when the earlier selection digest still matches.
    current_stamp = triage._triage_capabilities
    def stamp(target, options):
        cap = current_stamp(target, options)
        previous = entries[triage._key(target)].get("capabilities", {})
        if "inputs_sha256" in previous:
            cap["inputs_sha256"] = previous["inputs_sha256"]
        return cap
    monkeypatch.setattr(triage, "_triage_capabilities", stamp)
    selected = []
    def jobs(root, batch, state_dir, output_dir, workers, status, stop, finish):
        for target in batch["pending"]:
            key = triage._key(target)
            selected.append(key)
            row = dict(entries[key]["target"], batch=batch["cycle"], transitions=[])
            finish(target, row, "0" * 64)
    monkeypatch.setattr(triage, "_run_jobs", jobs)
    count = triage.run_batches(root=tmp_path, handbacks_dirs=[], peer_plans_dir=None, spoc_db=tmp_path/"spoc",
                               state_dir=state, progress_file=state/"progress.json", workers_file=state/"workers.json",
                               output_dir=tmp_path/"rehearsal", options=triage.Options(exhaustive=True), notify=lambda _: None)
    assert count == 7 and len(selected) == len(set(selected)) == 138 and set(selected) == held
    restored = _read(ledger_file)["targets"]
    assert {k: restored[k] for k in closed} == {k: entries[k] for k in closed}
    assert all(restored[k]["history"][-1]["result_sha256"] == entries[k]["result_sha256"] for k in held)


def test_target_prf_preference_cannot_replace_incomplete_crowding(archive, monkeypatch, tmp_path):
    capsule = archive['handbacks_dirs'][0] / 'cloud-a'
    _stage(capsule, 101, checks={triage.CHECKS['crowding']: ['inconclusive', 'census incomplete']})
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive['handbacks_dirs']),
                   triage._parse_exofop(CSV), spoc_db=archive['spoc_db']) if t['tic'] == 101)
    target['follow_held_out'] = True
    monkeypatch.setattr(triage, '_prf_fit', lambda root, t, *args: _prf_result(t['name'], t['name']))
    monkeypatch.setattr(triage, '_stage_b', lambda *args: (
        [_held_out_result({'sector': 3, 'product_id': _product(101, 3)}, detected=True)],
        {'availability': 'available', 'hlsp': {'state': 'not_tested'}, 'indexed_unused_sectors': 1}))
    out = tmp_path / 'out'; out.mkdir()
    result = triage._triage_target(archive['root'], target, 'case', out, tmp_path,
                                   triage.Options(), Event(), lambda *_: None, {})
    assert result['prf']['preference'] == 'target_preferred'
    assert result['target']['tier'] == 'T2'
    assert 'crowding' in result['diagnostics']['unmet_promotion_gates']


def test_unusable_held_out_flux_is_coverage_without_evidence(tmp_path, monkeypatch):
    target = {"tic": 101, "used_sectors": [1]}
    product = {"sector": 2, "product_id": _product(101, 2)}
    provenance = {"archive": "MAST", "sha256": "a" * 64}
    monkeypatch.setattr(triage, "_fetch_product", Mock(return_value=provenance))
    read = Mock(side_effect=triage.NoUsablePhotometry("0/302 cadences pass"))
    monkeypatch.setattr(triage, "analyze_sector", read)
    result, = triage._held_out(target, {}, tmp_path, triage.Options(), Event(), [product])
    assert result["photometry_state"] == "not_tested" and result["reason"] == "no_usable_photometry"
    assert result["sha256"] == provenance["sha256"] and result["attempts"][0]["reason"] == "0/302 cadences pass"
    assert "error" not in result and triage._held_out_decision([result], {}) == (None, False)
    read.side_effect = [triage.NoUsablePhotometry("empty coverage"), ValueError("wrong time scale")]
    product["alternatives"] = [dict(product)]
    failed, = triage._held_out(target, {}, tmp_path, triage.Options(), Event(), [product])
    assert "error" in failed and "wrong time scale" in failed["attempts"][1]["error"]


@pytest.mark.parametrize(('association', 'budget', 'expected'), [
    ('passed', 'passed', 'closed_prf_blend'), ('passed', 'inconclusive', 't2_held_inconclusive'),
    ('inconclusive', 'passed', 't2_held_inconclusive'), (None, None, 't2_held_inconclusive'),
])
def test_prf_blend_closes_only_with_association_and_flux_proof(archive, monkeypatch, tmp_path,
                                                                association, budget, expected):
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive['handbacks_dirs']),
                  triage._parse_exofop(CSV), spoc_db=archive['spoc_db']) if t['tic'] == 101)
    target['follow_held_out'] = False
    prf = _prf_result(target['name'], 'Gaia DR3 11')
    if association:
        prf['neighbor_association'] = {'state': association}
    if budget:
        prf['neighbor_flux_budget'] = {'state': budget}
    monkeypatch.setattr(triage, '_prf_fit', lambda *args: prf)
    monkeypatch.setattr(triage, '_stage_b', lambda *args: ([], {'availability': 'not_tested',
                        'hlsp': {'state': 'not_tested'}, 'indexed_unused_sectors': 0}))
    out = tmp_path / 'proof'; out.mkdir()
    result = triage._triage_target(archive['root'], target, 'case', out, tmp_path,
                                   triage.Options(), Event(), lambda *_: None, {})
    assert result['prf']['preference'] == 'neighbor_preferred'
    assert result['disposition'] == expected


def test_cli_v4_flags_propagate_to_options(archive, monkeypatch):
    captured = {}

    def fake_run_batches(**kwargs):
        captured["options"] = kwargs["options"]
        return 0

    monkeypatch.setattr(triage, "run_batches", fake_run_batches)
    argv = _cli_args(archive) + ["--no-revet-discovery", "--no-tesscut", "--no-external-archives"]
    assert run_t2_triage.main(argv) == 0
    opts = captured["options"]
    assert opts.revet_discovery is False
    assert opts.use_tesscut is False
    assert opts.use_external_archives is False


def test_v4_archival_ceiling_parks_skips_and_wakes_on_new_sector(archive, monkeypatch):
    sectors_available = [1]
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda tic, **kw: [
        {"sector": s, "product_id": _product(tic, s)} for s in sectors_available
    ])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *a, **kw: [])
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": list(sectors_available),
        "sector_details": {str(s): {"sector": s} for s in sectors_available},
    })
    real_discover = triage.discover_targets
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [
        t for t in real_discover(*a, **kw) if t["tic"] == 102
    ])

    opts = triage.Options(run_prf=False, exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True)
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 1
    batches = _read(archive["progress_file"])["batches"]
    row = batches[0]["targets"][0]
    assert row["tier"] == "T2"
    assert row["disposition"] == "t2_archival_ceiling"
    ledger = _read(archive["state_dir"] / "t2_triage_ledger.json")
    entry = ledger["targets"]["tic:102"]
    assert entry["archival_watermark"]["searched_tess_sectors"] == [1]
    assert entry["archival_watermark"]["available_tess_sectors"] == [1]

    # Rerun with identical sectors: parked target must be skipped (0 batches).
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 0

    # New MAST TESS sector 105 released -> parked target wakes up automatically!
    sectors_available.append(105)
    monkeypatch.setattr(triage, "_fetch_product", lambda pid, path, cap: {"product_id": pid, "archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, prov, *a: _held_out_result(prov, detected=False))
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 1
    batches = _read(archive["progress_file"])["batches"]
    woken = batches[1]["targets"][0]
    assert woken["tic"] == 102
    assert woken["disposition"] == "t2_archival_ceiling"
    assert _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]["tic:102"]["archival_watermark"]["searched_tess_sectors"] == [1, 105]


def test_v4_archive_error_prevents_archival_ceiling_parking(archive, monkeypatch):
    real_discover = triage.discover_targets
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [
        t for t in real_discover(*a, **kw) if t["tic"] == 102
    ])
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda tic, **kw: [{"sector": 1, "product_id": _product(tic, 1)}])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *a, **kw: [])
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "inconclusive", "archive": "MAST-TESScut", "error": "TESScut 503",
    })
    monkeypatch.setattr(triage.triage_external, "run_external_archive_checks", lambda target, event, cache_dir, **kw: {
        "exofop_target": {"state": "inconclusive", "error": "timeout"},
        "exoclock": {}, "ztf": {}, "asassn": {},
        "searched_archives": ["ExoFOP-TESS"], "meaningful_ground_coverage": False,
        "archive_errors": ["ExoFOP: timeout"],
    })
    opts = triage.Options(run_prf=False, exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True)
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=4) == 1
    batches = _read(archive["progress_file"])["batches"]
    for row in batches[0]["targets"]:
        assert row["disposition"] != "t2_archival_ceiling"


def test_v4_tesscut_prf_fallback_blocks_blend_without_wcs_bound(archive, monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    fits = pytest.importorskip("astropy.io.fits")
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 102)
    target["follow_held_out"] = False
    target["source_row"] = {**target["source_row"], "gaia_dr3_id": "111"}

    # Make SPOC TPF fetch fail so _prf_fit falls back to TESScut
    monkeypatch.setattr(triage, "_fetch_product", Mock(side_effect=OSError("no SPOC TPF")))
    gaia_csv = tmp_path / "out" / "gaia_dr3.csv"
    gaia_csv.parent.mkdir(parents=True)
    gaia_csv.write_text("source_id,ra,dec,pmra,pmdec,g,separation\n111,15.0,-2.0,0,0,11.5,0\n222,15.001,-2.0,0,0,12.0,0.001\n", encoding="utf-8")
    monkeypatch.setattr(triage, "_gaia_field", lambda tgt, vetted, out: (
        vetted.__setitem__("gaia_neighbours", {"state": "done", "target_gaia": "111", "source_file": "gaia_dr3.csv", "neighbours": [{"source_id": "222"}]}),
        gaia_csv,
    )[1])
    monkeypatch.setattr(triage, "urlopen", lambda *a, **kw: io.BytesIO(b""))
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    monkeypatch.setattr("cygnus.t2_independent.gaia_quality", lambda *a, **kw: {"state": "passed"})

    # Build real TESScut cutout FITS file
    n_cad = 60
    btjd = np.linspace(MID - 2457000.0 - 0.3, MID - 2457000.0 + 0.3, n_cad)
    flux_arr = np.ones((n_cad, 11, 11), dtype=np.float32) * 100.0
    in_evt = np.abs((btjd + 2457000.0) - MID) <= 1.0 / 24.0
    # Put deficit on neighbor pixel (approx x=8, y=5)
    flux_arr[in_evt, 5, 8] = 80.0
    err_arr = 0.05 * np.ones((n_cad, 11, 11), dtype=np.float32)
    h0 = fits.PrimaryHDU()
    h0.header.update(TELESCOP="TESS", SECTOR=1, CAMERA=1, CCD=1, BJDREFI=2457000, TIMESYS="TDB")
    h1 = fits.BinTableHDU.from_columns([
        fits.Column(name="TIME", format="D", array=btjd),
        fits.Column(name="FLUX", format="121E", dim="(11,11)", array=flux_arr),
        fits.Column(name="FLUX_ERR", format="121E", dim="(11,11)", array=err_arr),
        fits.Column(name="QUALITY", format="J", array=np.zeros(n_cad, dtype=int)),
    ])
    h2 = fits.ImageHDU(data=np.zeros((11, 11)))
    h2.header.update(CTYPE1="RA---TAN", CTYPE2="DEC--TAN", CRVAL1=15.0, CRVAL2=-2.0, CRPIX1=6.0, CRPIX2=6.0, CDELT1=-0.0005, CDELT2=0.0005)
    cut_path = tmp_path / "tesscut.fits"
    fits.HDUList([h0, h1, h2]).writeto(cut_path)

    monkeypatch.setattr(triage.triage_tesscut, "fetch_tesscut_cutout", lambda *a, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "product_id": "tesscut-s0001-15.0--2.0",
        "url": "https://mast.stsci.edu/tesscut/api/v0.1/astrocut", "sha256": triage.sha256_file(cut_path),
        "retrieved_utc": "2026-12-01T00:00:00Z", "sector": 1, "path": str(cut_path),
    })
    prf_model = np.zeros((117, 117), dtype=float)
    prf_model[50:67, 50:67] = 1.0
    monkeypatch.setattr(triage.t3_packets, "_mast_prf", lambda det: {
        "prf": prf_model,
        "provenance": {"archive": "MAST", "product_id": "prf.fits", "url": "https://archive.stsci.edu/prf", "retrieved_utc": "2026-12-01T00:00:00Z", "method": "mock"},
    })

    prf_report = triage._prf_fit(
        archive["root"], target, target["best_event"], gaia_csv.parent, tmp_path / "scratch",
        triage.Options(purge_scratch=False, use_tesscut=True), Event(),
    )
    assert prf_report["source_kind"] == "tesscut_ffi"
    assert prf_report["ran"] is True
    # Must NOT fabricate WCS error bound, so neighbor_association stays inconclusive if neighbor_preferred.
    if triage._prf_disposition(prf_report, target["name"]) == "neighbor_preferred":
        assert prf_report["neighbor_association"]["state"] == "inconclusive"


def test_v4_staged_ledger_rehearsal_preserves_117_closures(tmp_path, monkeypatch):
    from pathlib import Path

    base = Path(__file__).resolve().parents[1] / "state/triage_research"
    snapshot = base / "t2_triage_ledger_v2_post_b20.json"
    if not snapshot.exists():
        snapshot = base / "t2_triage_ledger.json"
    if not snapshot.exists():
        pytest.skip("Post-b20 Drive checkpoint is staged locally for the migration rehearsal")
    assert triage.sha256_file(snapshot) == "982c342c85e8feba77834dd816754413bc6e1cc7f17fe8b037d9ac71a5739d87"
    original = triage._load_document(snapshot, triage.LEDGER_SCHEMA, {})
    entries = original["targets"]
    closed = {k for k, entry in entries.items() if entry["target"]["tier"] == "closed"}
    held = set(entries) - closed
    assert (len(closed), len(held)) == (117, 138)

    inventory = [dict(e["target"], identity_slugs=e["identity_slugs"], bucket="ARTIFACT_OR_WEAK",
                      best_event=None, inputs={}, used_sectors=[], held_out_products=[]) for e in entries.values()]
    opts = triage.Options(exhaustive=True)
    # Every closed target stays skipped; every held T2 is eligible for v4 capabilities
    for key, entry in entries.items():
        tgt = dict(entry["target"], identity_slugs=entry["identity_slugs"], bucket="ARTIFACT_OR_WEAK",
                   best_event=None, inputs={}, used_sectors=[], held_out_products=[])
        cap = triage._triage_capabilities(tgt, opts)
        if key in closed:
            assert triage._triage_needs_retry(entry, cap) is False
        else:
            assert triage._triage_needs_retry(entry, cap) is True


def test_v4_revet_and_external_ephemeris_integration(archive, monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    capsule = archive["handbacks_dirs"][0] / "cloud-a"
    slug, stage = _stage(capsule, 999, slug="toi-999-01")
    pid = _product(999, 1)
    # Remove alias match so target has an unmatched census row blocking closure
    _json(stage / "period_aliases.json", {"candidates": []})
    _json(stage / "vetting/vetting.json", {"events": []})
    _handback(capsule, [(slug, "completed", "T2")])

    t_vals = np.linspace(MID - 4.0, MID + 4.0, 4800)
    rng = np.random.default_rng(11)
    q_vals = np.zeros_like(t_vals, dtype=int)
    q_vals[np.abs(t_vals - MID) <= 1.0 / 24.0] = 128
    bkg_vals = rng.normal(0.0, 1.0, len(t_vals))
    bkg_vals[np.abs(t_vals - MID) <= 1.0 / 24.0] += 18.0
    lc = SimpleNamespace(
        t=t_vals, q=q_vals, ok=q_vals == 0,
        col={"PDCSAP_FLUX": 1.0 + rng.normal(0.0, 200e-6, len(t_vals)), "SAP_FLUX": np.ones_like(t_vals), "SAP_BKG": bkg_vals},
    )
    monkeypatch.setattr(triage, "_fetch_product", lambda p, dest, cap: {"product_id": p, "archive": "MAST", "sha256": "f" * 64})
    monkeypatch.setattr(triage, "_load_spoc", lambda dest, tgt, sec: (lc, {"cadence_s": 120}))

    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  {}, spoc_db=archive["spoc_db"]) if t["tic"] == 999)
    target["follow_held_out"] = False
    out = tmp_path / "revet_out"; out.mkdir()
    result = triage._triage_target(archive["root"], target, "v4-revet", out, tmp_path / "scratch",
                                   triage.Options(run_prf=False, max_held_out_sectors=0, revet_discovery=True),
                                   Event(), lambda *_: None, {})
    assert result["discovery_revet"]["all_events_closed"] is True
    assert result["target"]["tier"] == "closed"
    assert result["disposition"] == "closed_artifact_guard"


def test_v4_archival_ceiling_wakes_on_live_tesscut_sector_with_unchanged_spoc_db(archive, monkeypatch):
    real_discover = triage.discover_targets
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [
        t for t in real_discover(*a, **kw) if t["tic"] == 102
    ])
    # spoc_db stays fixed on sector 1 across both runs
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda tic, **kw: [
        {"sector": 1, "product_id": _product(tic, 1)},
    ])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *a, **kw: [])
    tesscut_sectors = [1]
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": list(tesscut_sectors),
        "sector_details": {str(s): {"sector": s} for s in tesscut_sectors},
    })

    opts = triage.Options(run_prf=False, exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True)
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 1
    entry = _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]["tic:102"]
    assert entry["target"]["disposition"] == "t2_archival_ceiling"
    assert entry["archival_watermark"]["searched_tess_sectors"] == [1]

    # Unchanged spoc_db and unchanged TESScut sectors -> parked target stays skipped
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 0

    # spoc_db STILL unchanged, but MAST TESScut now reports a newly released FFI sector 99!
    tesscut_sectors.append(99)
    # Simulate sector 99 cutout not yet returning usable photometry in TESScut (e.g. non-retryable missing data)
    # vs. analyzed with 0 guarded repeats. Here, verify it wakes up and analyzes sector 99 via TESScut FFI LC!
    monkeypatch.setattr(triage.triage_tesscut, "fetch_tesscut_cutout", lambda *a, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "product_id": "tesscut-s0099",
        "url": "https://mast.stsci.edu/tesscut/api/v0.1/astrocut", "sha256": "b" * 64,
        "retrieved_utc": "2026-12-01T00:00:00Z", "sector": 99, "path": str(archive["root"] / "dummy99.fits"),
    })
    (archive["root"] / "dummy99.fits").write_bytes(b"stub")
    monkeypatch.setattr(triage.triage_tesscut, "extract_tesscut_lightcurve", lambda *a, **kw: (
        SimpleNamespace(t=[1.0, 2.0], q=[0, 0], ok=SimpleNamespace(sum=lambda: 2), col={"PDCSAP_FLUX": [1.0, 1.0]}),
        {"cadence_s": 1800},
    ))
    monkeypatch.setattr(triage, "analyze_sector", lambda path, prov, *a, **kw: _held_out_result(prov, detected=False))
    assert triage.run_batches(**archive, options=opts, workers=1, batch_size=1) == 1
    batches = _read(archive["progress_file"])["batches"]
    woken = batches[1]["targets"][0]
    assert woken["tic"] == 102
    assert woken["disposition"] == "t2_archival_ceiling"
    assert _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]["tic:102"]["archival_watermark"]["searched_tess_sectors"] == [1, 99]


def test_v5_positive_event_outranks_nonpositive_in_inventory_and_revet(archive, monkeypatch, tmp_path):
    capsule = archive["handbacks_dirs"][0] / "cloud-v5-order"
    slug, stage = _stage(capsule, 777, slug="toi-777-01")
    pid = _product(777, 1)
    vet = _read(stage / "vetting/vetting.json")
    base_ev = vet["events"][0]
    neg_ev = dict(base_ev, label="E1", fit={"mid_bjd": MID, "duration_h": 2.0, "depth_ppm": -200.0, "depth_err_ppm": 150.0, "n_in": 12})
    pos_ev = dict(base_ev, label="E2", fit={"mid_bjd": MID + 2.0, "duration_h": 2.0, "depth_ppm": 900.0, "depth_err_ppm": 120.0, "n_in": 12})
    _json(stage / "vetting/vetting.json", {"events": [neg_ev, pos_ev]})
    _json(stage / "period_aliases.json", {"candidates": [
        {"product": pid, "event_bjd": MID, "allowed_periods_days": [PERIOD]},
        {"product": pid, "event_bjd": MID + 2.0, "allowed_periods_days": [PERIOD]},
    ]})
    _json(stage / "event_census.json", [{"product": pid, "t_mid": MID}, {"product": pid, "t_mid": MID + 2.0}])
    _json(stage / "sky_record.json", {
        "status": "completed",
        "targets": [{"name": "TOI-777.01", "ra_deg": 15.0, "dec_deg": -2.0, "frame": "ICRS", "epoch": "J2015.5"}],
        "products": [{"id": pid}],
        "checks": [{"name": "Event-time prior art", "state": "passed"},
                   {"name": "Pointing and quality census per event", "state": "passed",
                    "note": "2 persistent event(s), 2 clean."}],
    })
    _handback(capsule, [(slug, "completed", "T2")])
    inv = triage.build_inventory(triage.discover_targets([capsule.parent]), {}, spoc_db=archive["spoc_db"])
    tgt = next(row for row in inv if row["tic"] == 777)
    assert tgt["best_event"]["label"] == "E2"
    assert tgt["best_event"]["depth_ppm"] == 900.0


def test_v5_nonpositive_closure_closes_only_when_all_events_covered_nonpositive(archive, monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    capsule = archive["handbacks_dirs"][0] / "cloud-v5-nonpos"
    slug, stage = _stage(capsule, 888, slug="toi-888-01", depth_ppm=-150.0, depth_err_ppm=100.0)
    _handback(capsule, [(slug, "completed", "T2")])
    t_vals = np.linspace(MID - 2.0, MID + 2.0, 1200)
    rng = np.random.default_rng(3)
    flux_vals = 1.0 + rng.normal(0.0, 150e-6, len(t_vals))
    lc = SimpleNamespace(t=t_vals, q=np.zeros_like(t_vals, dtype=int), ok=np.ones_like(t_vals, dtype=bool),
                         col={"PDCSAP_FLUX": flux_vals, "SAP_FLUX": flux_vals.copy(),
                              "PDCSAP_FLUX_ERR": np.full_like(t_vals, 150e-6)})
    monkeypatch.setattr(triage, "_fetch_product", lambda p, dest, cap: {"product_id": p, "archive": "MAST", "sha256": "c" * 64})
    monkeypatch.setattr(triage, "_load_spoc", lambda dest, tgt, sec: (lc, {"cadence_s": 120}))

    tgt = next(row for row in triage.build_inventory(triage.discover_targets([capsule.parent]), {}, spoc_db=archive["spoc_db"])
               if row["tic"] == 888)
    tgt["follow_held_out"] = False
    out = tmp_path / "nonpos_out"; out.mkdir()
    res = triage._triage_target(archive["root"], tgt, "v5-nonpos", out, tmp_path / "scratch",
                                triage.Options(run_prf=False, max_held_out_sectors=0, revet_discovery=True),
                                Event(), lambda *_: None, {})
    assert res["target"]["tier"] == "closed"
    assert res["disposition"] == "closed_nonpositive_depth"
    assert res["nonpositive_closure"]["evidence"]["n_events"] == 1
    triage._write_target(out, res)
    assert "closed_nonpositive_depth" in (out / "REPORT.md").read_text(encoding="utf-8")

    # Verify a re-vetted positive open event from Stage A+ is merged and outranks a nonpositive event.
    capsule2 = archive["handbacks_dirs"][0] / "cloud-v5-revet-pos"
    slug2, stage2 = _stage(capsule2, 889, slug="toi-889-01", depth_ppm=-150.0, depth_err_ppm=100.0)
    pid2 = _product(889, 1)
    _json(stage2 / "period_aliases.json", {"candidates": [{"product": pid2, "event_bjd": MID, "allowed_periods_days": [PERIOD]}]})
    _json(stage2 / "event_census.json", [
        {"product": pid2, "t_mid": MID},
        {"product": pid2, "t_mid": MID + 1.0},
    ])
    _handback(capsule2, [(slug2, "completed", "T2")])
    flux2 = flux_vals.copy()
    flux2[np.abs(t_vals - (MID + 1.0)) <= 1.0 / 24.0] -= 0.0025
    lc2 = SimpleNamespace(t=t_vals, q=np.zeros_like(t_vals, dtype=int), ok=np.ones_like(t_vals, dtype=bool),
                          col={"PDCSAP_FLUX": flux2, "SAP_FLUX": flux2.copy(),
                               "PDCSAP_FLUX_ERR": np.full_like(t_vals, 150e-6)})
    monkeypatch.setattr(triage, "_load_spoc", lambda dest, tgt, sec: (lc2, {"cadence_s": 120}))
    tgt2 = next(row for row in triage.build_inventory(triage.discover_targets([capsule2.parent]), {}, spoc_db=archive["spoc_db"])
                if row["tic"] == 889)
    tgt2["follow_held_out"] = False
    out2 = tmp_path / "revet_pos_out"; out2.mkdir()
    res2 = triage._triage_target(archive["root"], tgt2, "v5-revet-pos", out2, tmp_path / "scratch2",
                                 triage.Options(run_prf=False, max_held_out_sectors=0, revet_discovery=True),
                                 Event(), lambda *_: None, {})
    assert res2["target"]["tier"] == "T2"
    assert res2["disposition"] == "t2_held_inconclusive"
    assert res2["discovery"]["best_event"]["depth_ppm"] > 0


def test_v5_tesscut_lc_search_and_deterministic_prf_error(archive, monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    fits = pytest.importorskip("astropy.io.fits")
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda *a, **kw: [])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *a, **kw: [])
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": [1, 44], "sector_details": {},
    })

    # Build real TESScut FITS for sector 44
    n_cad = 60
    btjd = 2000.0 + np.arange(n_cad, dtype=float) * (1800.0 / 86400.0)
    flux_arr = np.ones((n_cad, 11, 11), dtype=np.float32) * 100.0
    flux_arr[:, 5, 5] += 2000.0
    err_arr = np.ones((n_cad, 11, 11), dtype=np.float32)
    h0 = fits.PrimaryHDU()
    h0.header.update(TELESCOP="TESS", SECTOR=44, CAMERA=1, CCD=1, BJDREFI=2457000, TIMESYS="TDB")
    h1 = fits.BinTableHDU.from_columns([
        fits.Column(name="TIME", format="D", array=btjd),
        fits.Column(name="FLUX", format="121E", dim="(11,11)", array=flux_arr),
        fits.Column(name="FLUX_ERR", format="121E", dim="(11,11)", array=err_arr),
        fits.Column(name="QUALITY", format="J", array=np.zeros(n_cad, dtype=int)),
    ])
    h2 = fits.ImageHDU(data=np.zeros((11, 11)))
    h2.header.update(CTYPE1="RA---TAN", CTYPE2="DEC--TAN", CRVAL1=15.0, CRVAL2=-2.0, CRPIX1=6.0, CRPIX2=6.0, CDELT1=-0.0005, CDELT2=0.0005)
    cut44 = tmp_path / "cut44.fits"
    fits.HDUList([h0, h1, h2]).writeto(cut44)

    monkeypatch.setattr(triage.triage_tesscut, "fetch_tesscut_cutout", lambda ra, dec, sec, *a, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "product_id": f"tesscut-s{int(sec):04d}",
        "url": "https://mast.stsci.edu/tesscut/api/v0.1/astrocut", "sha256": triage.sha256_file(cut44),
        "retrieved_utc": "2026-12-01T00:00:00Z", "sector": int(sec), "path": str(cut44),
    })

    # Verify Stage B executes TESScut FFI LC extraction and clears tesscut_unused_sectors
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 102)
    target["follow_held_out"] = True
    held, search = triage._stage_b(target, {"candidates": []}, tmp_path, triage.Options(purge_scratch=False, use_tesscut=True), Event())
    assert len(held) == 1
    assert held[0]["sector"] == 44
    assert held[0]["source_kind"] == "tesscut_ffi"
    assert search["tesscut_unused_sectors"] == []

    # Verify deterministic ValueError in _prf_fit sets retryable=False
    monkeypatch.setattr(triage, "_fetch_product", Mock(side_effect=OSError("no spoc tpf")))
    gaia_csv = tmp_path / "gaia_dr3.csv"
    gaia_csv.write_text("source_id,ra,dec,pmra,pmdec,g,separation\n111,15.0,-2.0,0,0,11.5,0\n", encoding="utf-8")
    monkeypatch.setattr(triage, "_gaia_field", lambda tgt, vetted, out: (
        vetted.__setitem__("gaia_neighbours", {"state": "done", "target_gaia": "111", "source_file": "gaia_dr3.csv", "neighbours": []}),
        gaia_csv,
    )[1])
    monkeypatch.setattr(triage, "urlopen", lambda *a, **kw: io.BytesIO(b""))
    monkeypatch.setattr("cygnus.throttle.wait", lambda *a: None)
    monkeypatch.setattr("cygnus.t2_independent.gaia_quality", lambda *a, **kw: {"state": "passed"})
    monkeypatch.setattr(triage.triage_tesscut, "extract_tesscut_prf_inputs", Mock(side_effect=ValueError("Insufficient cadences: in-event=0 (need >=4)")))
    prf_res = triage._prf_fit(archive["root"], target, target["best_event"], tmp_path, tmp_path / "sc",
                              triage.Options(purge_scratch=False, use_tesscut=True), Event())
    assert prf_res["state"] == "not_tested"
    assert prf_res["retryable"] is False
    assert "Insufficient cadences" in prf_res["note"]


def test_v5_capabilities_keep_parked_archival_ceiling_when_watermarked():
    target = {"tic": 102, "slug": "toi-102-01", "identity_slugs": ["toi-102-01"],
              "best_event": {"label": "E1", "depth_ppm": 800, "closure": None, "period_eligible": True},
              "follow_held_out": True, "used_sectors": [1], "held_out_products": [], "inputs": {"v": "1"}}
    opts = triage.Options(exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True)
    v5_cap = triage._triage_capabilities(target, opts)
    assert v5_cap["discovery_revet"] == 3
    assert v5_cap["tesscut_prf"] == 2
    assert v5_cap["external_archives"] == 4
    assert v5_cap["tesscut_lc"] == 1
    assert v5_cap["nonpositive_closure"] == 1

    v4_parked = {
        "target": {"tier": "T2", "disposition": "t2_archival_ceiling"},
        "archival_watermark": {"searched_tess_sectors": [1], "available_tess_sectors": [1]},
        "capabilities": {**v5_cap, "discovery_revet": 1, "tesscut_prf": 1, "external_archives": 1, "tesscut_lc": 0, "nonpositive_closure": 0},
    }
    assert triage._triage_needs_retry(v4_parked, v5_cap) is False
    # New sector wakes it even under v5 skip rule
    assert triage._triage_needs_retry(v4_parked, {**v5_cap, "available_tess_sectors": [1, 99]}) is True


def test_v5_revet_open_event_with_null_depth_blocks_target_closure(archive, monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    capsule = archive["handbacks_dirs"][0] / "cloud-v5-null-open"
    slug, stage = _stage(capsule, 901, slug="toi-901-01", depth_ppm=-4000.0, depth_err_ppm=500.0)
    pid = _product(901, 1)
    # Add an unmatched census row that will produce an open event with depth_ppm=None during re-vetting
    _json(stage / "event_census.json", [
        {"product": pid, "t_mid": MID},
        {"product": pid, "t_mid": MID + 1.5},
    ])
    _handback(capsule, [(slug, "completed", "T2")])
    tgt = next(row for row in triage.build_inventory(triage.discover_targets([capsule.parent]), {}, spoc_db=archive["spoc_db"])
               if row["tic"] == 901)
    tgt["follow_held_out"] = False

    monkeypatch.setattr(triage.triage_revet, "revet_discovery_events", lambda *a, **kw: {
        "schema": "cygnus.t2_discovery_revet/1",
        "state": "passed",
        "retryable": False,
        "resolved_exclusions": ["screen_census_event_without_alias"],
        "remaining_exclusions": [],
        "revetted_events": [],
        "open_events": [{
            "label": "SC1",
            "product": pid,
            "mid_bjd": MID + 1.5,
            "duration_h": 2.0,
            "depth_ppm": None,
            "depth_err_ppm": None,
            "n_in": 0,
            "screen_events_fully_covered": True,
            "closure": None,
        }],
        "all_events_closed": False,
        "closing_disposition": None,
        "products": {pid: "d" * 64},
        "errors": [],
    })
    out = tmp_path / "null_open_out"; out.mkdir()
    res = triage._triage_target(archive["root"], tgt, "v5-null-open", out, tmp_path / "scratch",
                                triage.Options(run_prf=False, max_held_out_sectors=0, revet_discovery=True),
                                Event(), lambda *_: None, {})
    assert res["target"]["tier"] == "T2"
    assert res["disposition"] == "t2_held_inconclusive"
    assert res["diagnostics"]["event_disposition"] == "closed_brightening_artifact"


def test_v5_errored_tesscut_sector_remains_in_unused_sectors(archive, monkeypatch, tmp_path):
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda *a, **kw: [])
    monkeypatch.setattr(triage, "_query_hlsp", lambda *a, **kw: [])
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": [1, 55], "sector_details": {},
    })
    monkeypatch.setattr(triage.triage_tesscut, "fetch_tesscut_cutout", lambda *a, **kw: {
        "state": "inconclusive", "archive": "MAST-TESScut", "error": "URLError: timeout",
    })
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 102)
    target["follow_held_out"] = True
    held, search = triage._stage_b(target, {"candidates": []}, tmp_path, triage.Options(use_tesscut=True), Event())
    assert len(held) == 1 and "error" in held[0]
    assert search["tesscut_unused_sectors"] == [55]


def test_v5_pre_revet_capabilities_enable_stage_b_and_external_for_missing_or_nonpositive_events():
    opts = triage.Options(exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True,
                          revet_discovery=True, max_held_out_sectors=12)
    for best_event in (None, {"label": "E1", "depth_ppm": -250.0, "closure": None, "period_eligible": False}):
        target = {
            "tic": 201, "slug": "toi-201-01", "identity_slugs": ["toi-201-01"],
            "best_event": best_event, "follow_held_out": True,
            "used_sectors": [1], "held_out_products": [], "inputs": {"v": "1"},
            "discovery_footprint_complete": True,
        }
        cap = triage._triage_capabilities(target, opts)
        assert cap["external_archives"] == 4
        assert cap["held_out_sectors"] == 12
        assert cap["tesscut_lc"] == 1
        assert cap["prf"] == 2
        assert cap["tesscut_prf"] == 2
        assert cap["prf_broad"] is True
        assert cap["known_ephemeris_v2"] is True
        assert cap["archival_ceiling"] == 1
        assert cap["discovery_revet"] == 3

        # Legacy held_inconclusive entry (pre-Round 3) gets requeued under the new stamp
        old_held = {
            "target": {"tier": "T2", "disposition": "t2_held_inconclusive"},
            "capabilities": {**cap, "discovery_revet": 2, "external_archives": 0, "held_out_sectors": 0,
                             "tesscut_lc": 0, "prf": False, "tesscut_prf": 0, "archival_ceiling": 0},
        }
        assert triage._triage_needs_retry(old_held, cap) is True

        # Parked archival ceiling with no new sectors remains skipped
        parked = {
            "target": {"tier": "T2", "disposition": "t2_archival_ceiling"},
            "archival_watermark": {"searched_tess_sectors": [1], "available_tess_sectors": [1]},
            "capabilities": {**cap, "discovery_revet": 2, "external_archives": 3, "archival_ceiling": 1},
        }
        assert triage._triage_needs_retry(parked, cap) is False

    # When revet_discovery=False, missing/nonpositive events stay ineligible
    no_revet = triage.Options(exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True,
                              revet_discovery=False, max_held_out_sectors=12)
    cap_no_revet = triage._triage_capabilities({
        "tic": 201, "slug": "toi-201-01", "identity_slugs": ["toi-201-01"],
        "best_event": None, "follow_held_out": True, "used_sectors": [1], "held_out_products": [], "inputs": {"v": "1"},
    }, no_revet)
    assert cap_no_revet["external_archives"] == 0
    assert cap_no_revet["held_out_sectors"] == 0
    assert cap_no_revet["prf"] is False
    assert cap_no_revet["archival_ceiling"] == 0

    # Closed event stays ineligible even with revet_discovery=True
    cap_closed = triage._triage_capabilities({
        "tic": 201, "slug": "toi-201-01", "identity_slugs": ["toi-201-01"],
        "best_event": {"label": "E1", "depth_ppm": 500.0, "closure": "closed_gap_artifact"},
        "follow_held_out": True, "used_sectors": [1], "held_out_products": [], "inputs": {"v": "1"},
    }, opts)
    assert cap_closed["external_archives"] == 0
    assert cap_closed["held_out_sectors"] == 0
    assert cap_closed["prf"] is False
    assert cap_closed["archival_ceiling"] == 0


def test_v5_period_ineligible_event_triggers_revet_and_exhaustive_stage_b(archive, monkeypatch, tmp_path):
    capsule = archive["handbacks_dirs"][0] / "cloud-a"
    slug, stage = _stage(capsule, 106, slug="toi-106-01", checks={triage.CHECKS["gap"]: ["failed", "Gap edge"]})
    _handback(capsule, [(slug, "completed", "T2")])
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 106)
    assert target["best_event"]["period_eligible"] is False
    target["follow_held_out"] = True

    # Non-exhaustive run preserves discovery_artifact_warning without searching held-out sectors
    held_non_ex, search_non_ex = triage._stage_b(target, {"candidates": []}, tmp_path, triage.Options(exhaustive=False), Event())
    assert held_non_ex == [] and search_non_ex["reason"] == "discovery_artifact_warning"

    # Exhaustive run searches held-out sectors period-blind, runs Stage A+, blocks closed_prf_blend, and parks at ceiling
    revet_calls = []

    def fake_revet(tgt, stage_dir, *, lc_loader, stop=None):
        revet_calls.append(tgt["tic"])
        return {
            "schema": "cygnus.t2_discovery_revet/1", "state": "passed", "retryable": False,
            "resolved_exclusions": [], "remaining_exclusions": [],
            "revetted_events": [], "open_events": [],
            "all_events_closed": False, "closing_disposition": None,
            "products": {_product(106, 1): "a" * 64}, "errors": [],
        }

    seen_aliases = []

    def fake_analyze(path, prov, tgt, al, *a, **kw):
        seen_aliases.append(al)
        return _held_out_result(prov, detected=False)

    monkeypatch.setattr(triage.triage_revet, "revet_discovery_events", fake_revet)
    monkeypatch.setattr(triage, "_fetch_product", lambda pid, path, cap: {"product_id": pid, "archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", fake_analyze)
    prf = _prf_result(target["name"], "Gaia DR3 11")
    prf["neighbor_association"] = {"state": "passed"}
    prf["neighbor_flux_budget"] = {"state": "passed"}
    monkeypatch.setattr(triage, "_prf_fit", lambda *a, **kw: prf)
    monkeypatch.setattr(triage.triage_tesscut, "query_tesscut_sectors", lambda ra, dec, **kw: {
        "state": "passed", "archive": "MAST-TESScut", "sectors": [1, 3], "sector_details": {},
    })
    monkeypatch.setattr(triage.triage_external, "run_external_archive_checks", lambda *a, **kw: {
        "exofop_target": {"state": "passed", "data": {"planet_parameters": []}},
        "exoclock": {"state": "passed", "matched": False},
        "ztf": {"state": "not_tested", "coverage": "outside_footprint"},
        "asassn": {"state": "passed", "meaningful_precision": False, "variable_matches": []},
        "searched_archives": ["ExoFOP-TESS", "ExoClock", "IRSA-ZTF", "ASAS-SN"],
        "meaningful_ground_coverage": False,
        "archive_errors": [],
    })
    out = tmp_path / "out_period_blind"; out.mkdir()
    res = triage._triage_target(
        archive["root"], target, "v5-period-blind", out, tmp_path / "scratch",
        triage.Options(exhaustive=True, revet_discovery=True, run_prf=True, use_hlsp=True,
                       use_tesscut=True, use_external_archives=True, max_held_out_sectors=12),
        Event(), lambda *_: None, {},
    )
    assert revet_calls == [106]
    assert seen_aliases == [{"candidates": []}]
    assert res["discovery"]["best_event"]["period_eligible"] is False
    assert res["diagnostics"]["event_alias_count"] == 0
    assert res["diagnostics"]["guarded_repeat"] is False
    assert res["diagnostics"]["attempted_sectors"] == 1
    assert res["target"]["tier"] == "T2"
    assert res["disposition"] == "t2_archival_ceiling"


def test_v5_analyze_sector_period_blind_when_period_ineligible(tmp_path, monkeypatch):
    import numpy as np
    from types import SimpleNamespace

    t = np.linspace(2460050.0, 2460075.0, 2000)
    flux = np.ones_like(t)
    lc = SimpleNamespace(
        t=t, ok=np.ones_like(t, dtype=bool), q=np.zeros_like(t, dtype=int),
        col={"PDCSAP_FLUX": flux, "PDCSAP_FLUX_ERR": np.full_like(t, 1e-4)},
    )
    monkeypatch.setattr(triage, "_load_spoc", lambda *a, **kw: (
        lc, {"cadence_s": 120.0, "time_scale": "BJD_TDB", "sector": 3},
    ))
    monkeypatch.setattr(triage.t3_packets, "check_independent_sky", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("check_independent_sky must not run for period_eligible=False")
    ))
    tgt = {
        "tic": 106, "name": "TOI-106.01", "products": [_product(106, 1)], "used_sectors": [1],
        "catalog_tois": [],
        "best_event": {
            "label": "E1", "product": _product(106, 1), "mid_bjd": 2460000.0,
            "duration_h": 2.0, "depth_ppm": 2500.0, "depth_err_ppm": 200.0,
            "period_eligible": False,
        },
    }
    aliases = {"candidates": [{"product": _product(106, 1), "event_bjd": 2460000.0, "allowed_periods_days": [5.0]}]}
    out = triage.analyze_sector(tmp_path / "dummy.fits", {"product_id": _product(106, 3), "sector": 3, "pipeline": "TESS-SPOC"}, tgt, aliases, Event())
    assert out["independent"]["ran"] is False
    assert out["independent"]["state"] == "not_tested"
    assert out["independent"]["tested_epochs"] == []
    assert out["phase_diagnostics"]["state"] == "not_tested"


def test_v5_discovery_footprint_accepts_k2_kepler_alongside_tess_and_rejects_unknown():
    tess_pid = _product(101, 45)
    vet_ok = {"events": [{"product": tess_pid, "sector": 45}]}

    # TESS + K2 + Kepler products -> complete=True, sectors=[45]
    rec_mixed = {"products": [
        {"id": tess_pid},
        {"id": "mast__ktwo212178066-c16_llc.fits"},
        {"id": "kplr011904151-2009131105131_llc.fits"},
    ]}
    fp_mixed = triage._discovery_footprint(rec_mixed, vet_ok)
    assert fp_mixed["complete"] is True
    assert fp_mixed["sectors"] == [45]
    assert fp_mixed["unknown"] == []

    # K2-only target with zero TESS sectors -> complete=False
    rec_k2_only = {"products": [{"id": "mast__ktwo212178066-c16_llc.fits"}]}
    fp_k2_only = triage._discovery_footprint(rec_k2_only, {"events": []})
    assert fp_k2_only["complete"] is False
    assert "no discovery sectors identified" in fp_k2_only["unknown"]

    # TESS + truly unknown product -> complete=False
    rec_unknown = {"products": [{"id": tess_pid}, {"id": "mystery.fits"}]}
    fp_unknown = triage._discovery_footprint(rec_unknown, vet_ok)
    assert fp_unknown["complete"] is False
    assert "product without an identifiable sector: mystery.fits" in fp_unknown["unknown"]


def test_v5_max_held_out_sectors_accepts_60_and_rejects_61(archive, monkeypatch):
    monkeypatch.setattr(triage, "discover_targets", lambda *a, **kw: [])
    assert triage.run_batches(**archive, options=triage.Options(max_held_out_sectors=60)) == 0
    with pytest.raises(ValueError, match="sector or cache limits"):
        triage.run_batches(**archive, options=triage.Options(max_held_out_sectors=61))
    assert run_t2_triage.main(_cli_args(archive)[:-3] + ["--max-held-out-sectors", "60", "--no-prf"]) == 0
    with pytest.raises(SystemExit):
        run_t2_triage.main(_cli_args(archive)[:-3] + ["--max-held-out-sectors", "61", "--no-prf"])


def test_v5_watermarked_archival_ceiling_with_legacy_zero_cap_stays_parked():
    prior_entry = {
        "target": {"tier": "T2", "disposition": "t2_archival_ceiling"},
        "capabilities": {"inputs_sha256": "abc123", "archival_ceiling": 0, "external_archives": 0},
        "archival_watermark": {
            "searched_tess_sectors": [1, 2],
            "available_tess_sectors": [1, 2],
            "searched_archives": ["ExoFOP-TESS", "ExoClock", "IRSA-ZTF", "ASAS-SN"],
        },
        "history": [],
    }
    cap_same = {"inputs_sha256": "abc123", "archival_ceiling": 1, "external_archives": 4, "available_tess_sectors": [1, 2]}
    assert triage._triage_needs_retry(prior_entry, cap_same) is False
    cap_new_sector = {**cap_same, "available_tess_sectors": [1, 2, 109]}
    assert triage._triage_needs_retry(prior_entry, cap_new_sector) is True
    cap_new_inputs = {**cap_same, "inputs_sha256": "def456"}
    assert triage._triage_needs_retry(prior_entry, cap_new_inputs) is True


def test_screen_no_overlap_review_is_superseded_by_complete_triage_timing(archive, monkeypatch):
    # The broad screen never returns "passed"; its no-overlap branch defers to triage.
    stage = archive["handbacks_dirs"][0] / "cloud-a/targets/toi-101-01/T2"
    sky = _read(stage / "sky_record.json")
    sky["checks"][0].update(state="inconclusive", note=(
        "no 1-d published-ephemeris overlap in answered catalogue rows; missing ephemerides and TTVs remain untested"))
    _json(stage / "sky_record.json", sky)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    diagnostics = b["diagnostics"]["tic:101"]
    assert b["targets"][0]["tier"] == "T3"
    assert "reviewed_event_time_prior_art" not in diagnostics["unmet_promotion_gates"]
    assert diagnostics["gate_sources"]["reviewed_event_time_prior_art"].startswith("triage exact-TIC")


def test_screen_overlap_review_stays_unmet_after_triage_timing(archive, monkeypatch):
    stage = archive["handbacks_dirs"][0] / "cloud-a/targets/toi-101-01/T2"
    sky = _read(stage / "sky_record.json")
    sky["checks"][0].update(state="inconclusive", note="1 possible published-ephemeris overlap(s) within 1 d (TOI-9)")
    _json(stage / "sky_record.json", sky)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    assert b["targets"][0]["tier"] == "T2"
    assert b["diagnostics"]["tic:101"]["unmet_promotion_gates"] == ["reviewed_event_time_prior_art"]
    assert b["diagnostics"]["tic:101"]["unmet_gate_routes"]["reviewed_event_time_prior_art"]["class"] == "logic"


def test_parked_ceiling_target_is_requeued_once_for_gate_rederivation():
    caps = {"stage_a": 2, "inputs_sha256": "x", "archival_ceiling": 1, "gate_rederivation": 1,
            "available_tess_sectors": [1, 2]}
    watermark = {"searched_tess_sectors": [1, 2], "searched_archives": ["ExoFOP-TESS"]}
    old = {k: v for k, v in caps.items() if k != "gate_rederivation"}
    entry = {"target": {"tier": "T2", "disposition": "t2_archival_ceiling"}, "capabilities": old,
             "archival_watermark": watermark, "history": []}
    assert triage._triage_needs_retry(entry, caps)
    entry["capabilities"] = caps
    assert not triage._triage_needs_retry(entry, caps)


def _two_alias_stage(archive):
    stage = archive["handbacks_dirs"][0] / "cloud-a/targets/toi-101-01/T2"
    sky = _read(stage / "sky_record.json")
    sky["checks"][0].update(state="inconclusive", note=(
        "no 1-d published-ephemeris overlap in answered catalogue rows; missing ephemerides and TTVs remain untested"))
    _json(stage / "sky_record.json", sky)
    aliases = _read(stage / "period_aliases.json")
    aliases["candidates"][0]["allowed_periods_days"].append(3.5)
    _json(stage / "period_aliases.json", aliases)


def _dr4_selects(period, selected_state):
    return lambda target, event, aliases, held, census: {
        "state": "passed", "alias_test": {"state": "passed", "selected_period_days": period,
                                          "selected_state": selected_state}}


def test_gaia_dr4_alias_selection_lifts_alias_gate_with_tess_repeat_at_that_alias(archive, monkeypatch):
    _two_alias_stage(archive)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    monkeypatch.setattr(triage, "_gaia_dr4_alias_check", _dr4_selects(PERIOD, "inconclusive"))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    diagnostics = b["diagnostics"]["tic:101"]
    assert b["targets"][0]["tier"] == "T3"
    assert diagnostics["gate_sources"]["one_preselected_alias"].startswith("Gaia DR4 epoch photometry")
    assert diagnostics["gate_sources"]["guarded_independent_repeat"] == "TESS held-out repeat at the selected alias"


def test_gaia_dr4_selection_of_another_alias_cancels_the_tess_repeat(archive, monkeypatch):
    _two_alias_stage(archive)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    monkeypatch.setattr(triage, "_gaia_dr4_alias_check", _dr4_selects(3.5, "inconclusive"))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    assert b["targets"][0]["tier"] == "T2"
    assert b["diagnostics"]["tic:101"]["unmet_promotion_gates"] == ["guarded_independent_repeat"]


def test_gaia_dr4_supported_dips_can_supply_the_repeat(archive, monkeypatch):
    _two_alias_stage(archive)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=False))
    monkeypatch.setattr(triage, "_gaia_dr4_alias_check", _dr4_selects(3.5, "supported"))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    assert b["targets"][0]["tier"] == "T3"
    assert "Gaia DR4" in b["diagnostics"]["tic:101"]["gate_sources"]["guarded_independent_repeat"]


def test_held_out_artifacts_bar_a_repeat_without_refuting_the_alias():
    trial = {"period_days": 7.0, "state": "detected", "predicted_bjd_tdb": 10.0, "catalog_matches": [{"toi": "1"}],
             "guards": _guards()}
    result = {"independent": {"tested_epochs": [trial, {"period_days": 3.5, "state": "ruled_out"}]},
              "variability": {"state": "passed"}, "sliding_dips": []}
    clean, barred, refuted = triage._held_out_periods([result], {"duration_h": 2})
    assert clean == set() and barred == {7.0, 3.5} and refuted == {3.5}


def _followup_measures(monkeypatch, *, exceedances, recovered):
    monkeypatch.setattr(triage, "_load_discovery_lc_cached", lambda *args: (object(), {"sha256": "b" * 64}))
    monkeypatch.setattr(triage.triage_revet, "run_covered_local_null_and_injection", lambda *a, **k: {
        "state": "passed", "covered_windows": 60, "exceedances": exceedances, "n_trials": 200,
        "injected": 50, "recovered": recovered})


def _upstream_injection_untested(archive):
    stage = archive["handbacks_dirs"][0] / "cloud-a/targets/toi-101-01/T2"
    nulls = _read(stage / "event_null.json")
    nulls["events"][0]["injection"] = {"state": "not_tested"}
    _json(stage / "event_null.json", nulls)


def test_triage_null_exceedances_override_a_frozen_screen_null_pass(archive, monkeypatch):
    _upstream_injection_untested(archive)
    _followup_measures(monkeypatch, exceedances=5, recovered=50)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    diagnostics = b["diagnostics"]["tic:101"]
    assert b["targets"][0]["tier"] == "T2"
    assert diagnostics["unmet_promotion_gates"] == ["clean_discovery_null"]
    assert "5/200" in diagnostics["gate_conflicts"]["clean_discovery_null"]
    assert diagnostics["gate_sources"]["injection_recovery"] == "triage covered discovery follow-up"


def test_clean_triage_follow_up_lifts_injection_without_conflict(archive, monkeypatch):
    _upstream_injection_untested(archive)
    _followup_measures(monkeypatch, exceedances=0, recovered=46)
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"archive": "MAST", "sha256": "a" * 64})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, p, *args: _held_out_result(p, detected=True))
    triage.run_batches(**archive, options=triage.Options(run_prf=False), max_batches=1, batch_size=1)
    b, = _read(archive["progress_file"])["batches"]
    assert b["targets"][0]["tier"] == "T3"
    assert b["diagnostics"]["tic:101"]["gate_conflicts"] == {}


def test_discovery_lists_stage_folders_without_resolving_each_file(tmp_path, monkeypatch):
    """On a Colab Drive mount, resolving every stage file cost one lookup per path component."""
    capsule = tmp_path / "cloud-a"
    slug, _ = _stage(capsule, 101)
    _handback(capsule, [(slug, "completed", "T2")])
    original, resolved = triage.Path.resolve, []
    monkeypatch.setattr(triage.Path, "resolve", lambda self, strict=False: resolved.append(self) or original(self))
    seen = []
    row, = triage.discover_targets([capsule], progress=seen.append)
    assert resolved == [capsule]  # once per capsule, never per stage file
    assert row["tic"] == 101
    assert row["discovery_footprints"][0]["sky_record_sha256"] == triage.sha256_file(
        capsule / "targets" / slug / "T2" / "sky_record.json")
    assert seen[-1] == "Discovered 1 T2 stage(s) in 1 handback capsule(s)."


def test_discovery_skips_stages_reached_through_symlinks(tmp_path):
    outside = tmp_path / "outside"
    _stage(outside, 202)
    capsule = tmp_path / "cloud-b"
    slug, stage = _stage(capsule, 101)
    linked = capsule / "targets" / "toi-202-01"
    linked.symlink_to(outside / "targets" / "toi-202-01", target_is_directory=True)
    vetting = stage / "vetting" / "vetting.json"
    vetting.rename(tmp_path / "vetting.json")
    vetting.symlink_to(tmp_path / "vetting.json")
    _handback(capsule, [(slug, "completed", "T2"), ("toi-202-01", "completed", "T2")])
    assert triage.discover_targets([capsule]) == []


def test_discovery_mirrors_stage_files_byte_for_byte_to_local_disk(tmp_path):
    capsule = tmp_path / "drive" / "cloud-a"
    slug, stage = _stage(capsule, 101)
    _json(stage / "vetting" / "astro" / "E1.json", {"ok": True})
    digest = triage.sha256_file(stage / "vetting" / "astro" / "E1.json")
    vetting = _read(stage / "vetting/vetting.json")
    vetting["events"][0]["difference_image"]["astrometry_validation"] = {"path": "vetting/astro/E1.json",
                                                                        "sha256": digest}
    _json(stage / "vetting/vetting.json", vetting)
    _handback(capsule, [(slug, "completed", "T2")])
    mirror = tmp_path / "local" / "stage_mirror"
    row, = triage.discover_targets([capsule], mirror_dir=mirror)
    local = Path(row["stage"])
    assert local.is_relative_to(mirror) and row["source_stage"] == str(stage.resolve())
    for name in (*triage.STAGE_FILES, "SOURCE_ROW.json", "event_census.json", "vetting/astro/E1.json"):
        assert triage.sha256_file(local / name) == triage.sha256_file(stage / name), name
    assert triage._source_inputs(local) == triage._source_inputs(stage)


def test_discovery_guard_measures_untested_screen_checks_on_the_light_curve():
    from types import SimpleNamespace

    import numpy as np

    rng = np.random.default_rng(4)
    t = 2459000.0 + np.arange(0, 25, 2 / 1440)
    tmid, dur = 2459012.3, 3 / 24
    pdc = 1 + rng.normal(0, 3e-4, t.size)
    pdc[np.abs(t - tmid) <= dur / 2] -= 3e-3
    sap = pdc * (1 + 1e-5 * (t - t[0]))
    cols = {"PDCSAP_FLUX": pdc, "SAP_FLUX": sap, "PDCSAP_FLUX_ERR": np.full(t.size, 3e-4)}
    for name in triage.ENGINEERING_SERIES:
        cols[name] = rng.normal(0, 1, t.size)
    lc = SimpleNamespace(t=t, q=np.zeros(t.size, int), ok=np.ones(t.size, bool), col=cols, pipeline="SPOC")
    guard = triage._discovery_guard(lc, {"mid_bjd": tmid, "duration_h": 3.0})
    assert guard["states"] == {"gap": "passed", "scattered_light": "passed", "background": "passed",
                               "red_noise": "passed", "moving_object": "not_tested"}
    assert guard["background_implied_shift"]["state"] == "not_tested"
    assert set(guard["engineering_z"]) == set(triage.ENGINEERING_SERIES) and not guard["missing_series"]

    shifted = dict(cols, MOM_CENTR1=cols["MOM_CENTR1"] + 40 * (np.abs(t - tmid) <= dur / 2))
    lc_shift = SimpleNamespace(**{**vars(lc), "col": shifted})
    assert triage._discovery_guard(lc_shift, {"mid_bjd": tmid, "duration_h": 3.0})["states"]["background"] == "failed"

    edge = triage._discovery_guard(lc, {"mid_bjd": t[-1] - 0.02, "duration_h": 3.0})
    assert edge["states"]["gap"] in ("failed", "inconclusive")


LEUKOTHEA = {"Number": "35", "Name": "Leukothea", "V": "13.7", "centerdist": "109.0 arcsec",
             "RA_rate": "-31.0 arcsec / h", "DEC_rate": "0.0 arcsec / h"}
TOI_3713 = {"name": "TOI-3713", "tic": 101, "ra_deg": 120.0, "dec_deg": 10.0, "tmag": 12.2}


def _background_artifact_lc(*, rise, astrophysical_depth=0.0, seed=2):
    """A 10,300 ppm, 2.9 h dip after TOI-3713 sector 86.

    SAP flux is the aperture flux minus the background model, so a rise of
    ``rise`` e-/s in SAP_BKG (summed over 7 pixels) removes that much from the
    target. With ``rise=21`` (3 e-/s per pixel) the whole dip is the background
    model. Background bumps of up to 120 e-/s at other times keep the in-dip
    rise inside the random-epoch scatter, as SAP_BKG z = +0.7 was on sector 86.
    """
    from types import SimpleNamespace

    import numpy as np

    rng = np.random.default_rng(seed)
    t = 2460000.0 + np.arange(0, 25, 2 / 1440)
    tmid, dur = 2460012.3, 2.9 / 24
    inside = np.abs(t - tmid) <= dur / 2
    flux = 21.0 / 0.0103
    bkg = 7 * 40.0 + rng.normal(0, 15.0, t.size)
    for centre in rng.uniform(t[0], t[-1], 60):
        if abs(centre - tmid) > 0.6:
            bkg += rng.uniform(-120, 120) * np.exp(-0.5 * ((t - centre) / (1.5 / 24)) ** 2)
    bkg[inside] += rise
    sap = 1 - astrophysical_depth * inside - (bkg - 7 * 40.0) / flux + rng.normal(0, 3e-4, t.size)
    pdc = 1 + rng.normal(0, 3e-4, t.size)
    pdc[inside] -= 0.0103
    cols = {"PDCSAP_FLUX": pdc, "SAP_FLUX": sap, "PDCSAP_FLUX_ERR": np.full(t.size, 3e-4), "SAP_BKG": bkg}
    for name in ("MOM_CENTR1", "MOM_CENTR2", "POS_CORR1", "POS_CORR2"):
        cols[name] = rng.normal(0, 1, t.size)
    lc = SimpleNamespace(t=t, q=np.zeros(t.size, int), ok=np.ones(t.size, bool), col=cols, pipeline="SPOC",
                         aperture={"background": "aperture_sum", "flux_e_s": flux, "n_pixels": 7})
    return lc, {"mid_bjd": tmid, "duration_h": 2.9, "depth_ppm": 10_300}


def test_discovery_guard_fails_a_dip_the_background_model_explains():
    lc, event = _background_artifact_lc(rise=21.0)
    guard = triage._discovery_guard(lc, event)
    # The scatter rule alone (the guard before this check) passes the dip.
    assert abs(guard["engineering_z"]["SAP_BKG"]) < 3 and guard["background_scatter"]["state"] == "passed"
    implied = guard["background_implied_shift"]
    assert implied["background_change_per_pixel_e_s"] == pytest.approx(3.0, abs=0.5)
    assert implied["implied_over_depth"] >= 0.5 and implied["depth_source"] == "SAP"
    assert guard["states"]["background"] == "failed"
    bucket = triage.triage_gates.rederive_bucket(frozen_bucket="T3_PRIORITY_1", snr=20, localization="passed",
                                          checks=guard["states"], null_exceed=0, null_covered=50)
    assert bucket == "ARTIFACT_OR_WEAK"


def test_discovery_guard_passes_a_real_dip_with_a_quiet_background():
    lc, event = _background_artifact_lc(rise=0.0, astrophysical_depth=0.0103)
    guard = triage._discovery_guard(lc, event)
    assert guard["background_implied_shift"]["state"] == "passed"
    assert guard["states"]["background"] == "passed"


def test_discovery_guard_flags_a_known_moving_object_from_skybot():
    asked = []

    def lookup(ra, dec, bjd, *, radius_arcsec, location):
        asked.append((ra, dec, bjd, radius_arcsec, location))
        return [LEUKOTHEA]

    lc, event = _background_artifact_lc(rise=21.0)
    guard = triage._discovery_guard(lc, event, target=TOI_3713, lookup=lookup)
    assert asked == [(120.0, 10.0, event["mid_bjd"], 600.0, "C57")]
    assert guard["states"]["moving_object"] == "inconclusive"
    assert [hit["name"] for hit in guard["moving_objects"]["bright_enough"]] == ["Leukothea"]
    assert guard["states"]["background"] == "failed"

    # An object near the stamp with no background rise cannot pass the background check either.
    quiet, event = _background_artifact_lc(rise=0.0, astrophysical_depth=0.0103)
    guard = triage._discovery_guard(quiet, event, target=TOI_3713, lookup=lookup)
    assert guard["states"]["background"] == "inconclusive"

    empty = triage._discovery_guard(quiet, event, target=TOI_3713, lookup=lambda *a, **k: [])
    assert empty["states"]["moving_object"] == "passed" and empty["states"]["background"] == "passed"


def test_discovery_guard_reports_a_skybot_outage_as_not_checked():
    def outage(*args, **kwargs):
        raise ConnectionError("ssp.imcce.fr unreachable")

    lc, event = _background_artifact_lc(rise=0.0, astrophysical_depth=0.0103)
    guard = triage._discovery_guard(lc, event, target=TOI_3713, lookup=outage)
    assert guard["states"]["moving_object"] == "not_tested"
    assert guard["moving_objects"]["note"].startswith("Not checked")
    # The session default is offline in tests, and switching the lookup off is not a pass either.
    assert triage._discovery_guard(lc, event, target=TOI_3713)["states"]["moving_object"] == "not_tested"
    off = triage.Options(moving_object_lookup=False).background_rule
    assert triage._discovery_guard(lc, event, target=TOI_3713, rule=off,
                                   lookup=lambda *a, **k: [])["states"]["moving_object"] == "not_tested"
    assert not triage.Options(use_external_archives=False).background_rule.moving_object_lookup


def test_spoc_loader_records_aperture_flux_and_pixel_count(tmp_path):
    np = pytest.importorskip("numpy")
    fits = pytest.importorskip("astropy.io.fits")
    for pipeline, expected in (("TESS-SPOC", True), ("QLP", False)):
        pid = _ffi_row(101, 2, pipeline)["dataURL"].rsplit("/", 1)[1]
        path = tmp_path / pid
        corrected = "KSPSAP_FLUX" if pipeline == "QLP" else "PDCSAP_FLUX"
        unit = "e-/s" if pipeline == "TESS-SPOC" else None
        cols = [fits.Column(name="TIME", format="D", array=1900 + np.arange(90) * 600 / 86400),
                fits.Column(name="SAP_FLUX", format="D", unit=unit, array=np.full(90, 1312.5)),
                fits.Column(name="SAP_BKG", format="D", unit=unit, array=np.full(90, 280.0)),
                fits.Column(name=corrected, format="D", array=np.full(90, 20.)),
                fits.Column(name=corrected + "_ERR", format="D", array=np.ones(90)),
                fits.Column(name="QUALITY", format="J", array=np.zeros(90, dtype=int))]
        primary = fits.PrimaryHDU()
        primary.header.update(TICID=101, SECTOR=2)
        table = fits.BinTableHDU.from_columns(cols)
        table.header.update(TIMEUNIT="d", TIMESYS="TDB", TIMEREF="SOLARSYSTEM", BJDREFI=2457000,
                            TIMEDEL=600 / 86400)
        aperture = fits.ImageHDU(np.zeros((11, 11), dtype=np.int32))
        aperture.header["NPIXSAP"] = 7
        fits.HDUList([primary, table, aperture]).writeto(path)
        lc, meta = triage._load_spoc(path, {"tic": 101}, 2)
        if expected:
            assert lc.aperture == {"background": "aperture_sum", "flux_e_s": 1312.5, "n_pixels": 7}
            assert meta["aperture_flux_e_s"] == 1312.5 and meta["aperture_pixels"] == 7
            assert lc.col["SAP_FLUX"][0] == pytest.approx(1.0) and lc.col["SAP_BKG"][0] == 280.0
        else:
            assert lc.aperture is None and "aperture_flux_e_s" not in meta


@pytest.mark.parametrize(("refit_state", "tier", "disposition"), [
    ("match", "closed", "closed_known_ephemeris"),
    ("clear", "T2", None),
])
def test_sg1_refit_on_the_event_closes_it_as_a_known_transit(archive, monkeypatch, refit_state, tier, disposition):
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 101)
    target["follow_held_out"] = False
    calls = []

    def fake_review(*, event, exofop_receipt, cache_dir, aliases=(), **kw):
        calls.append((event["mid_bjd"], exofop_receipt["state"], list(aliases)))
        return {"state": "passed", "observations": [], "errors": [], "ephemerides": [
            {"toi": "TOI 101.01", "refit": {"state": "passed"}, "event": {"state": refit_state}}]}

    monkeypatch.setattr(triage.triage_sg1, "review", fake_review)
    out = archive["state_dir"] / "sg1-out"
    out.mkdir()
    options = triage.Options(revet_discovery=False, run_prf=False, use_tesscut=False, use_external_archives=True)
    result = triage._triage_target(archive["root"], target, "t2-triage-v7-b01", out, out, options,
                                   Event(), lambda _: None, {})
    # The all-event pass runs before event selection; the selected-event review carries the aliases.
    assert len(calls) == 2 and [c[1] for c in calls] == ["passed", "passed"] and calls[0][2] == []
    assert result["target"]["tier"] == tier and "sg1" in result
    if disposition:
        assert result["disposition"] == disposition
        assert result["exact_event_time_prior_art"]["sg1_refit_match"] == ["TOI 101.01"]
    else:
        assert result["diagnostics"]["sg1_identity"]["clear"] == ["TOI 101.01"]


def test_sg1_rule_change_requeues_only_uncertain_identities():
    target = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "follow_held_out": True}
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    now = triage._triage_capabilities(target, options)
    assert now["sg1_ground"] == triage.SG1_GROUND == 2
    old = dict(now, sg1_ground=1)
    clear = {"target": {"tier": "T2"}, "capabilities": old,
             "diagnostics": {"sg1_identity": {"matches": [], "uncertain": [], "clear": ["TOI 101.01"]}}}
    uncertain = {**clear, "diagnostics": {"sg1_identity": {"matches": [], "uncertain": ["TOI 101.01"], "clear": []}}}
    assert not triage._triage_needs_retry(clear, now)
    assert triage._triage_needs_retry(uncertain, now)
    assert not triage._triage_needs_retry({**uncertain, "capabilities": now}, now)
    never = {"target": {"tier": "T2"}, "capabilities": dict(now, sg1_ground=0)}
    assert triage._triage_needs_retry(never, now)


def test_gaia_dr4_fallback_requeues_only_archive_failures():
    target = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "follow_held_out": True}
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    now = triage._triage_capabilities(target, options)
    assert now["gaia_dr4"] == triage.GAIA_DR4 == 2
    old = dict(now, gaia_dr4=1)

    def entry(stamp, **diagnostics):
        return {"target": {"tier": "T2"}, "capabilities": stamp, "diagnostics": diagnostics}

    assert triage._triage_needs_retry(entry(old, gaia_dr4_state="inconclusive"), now)
    assert not triage._triage_needs_retry(entry(old, gaia_dr4_state="passed"), now)
    assert not triage._triage_needs_retry(entry(old), now)
    assert not triage._triage_needs_retry(
        entry(old, gaia_dr4_state="inconclusive", gaia_dr4_retryable=False), now)
    assert triage._triage_needs_retry(entry(now, gaia_dr4_state="inconclusive", gaia_dr4_retryable=True), now)
    assert not triage._triage_needs_retry(entry(now, gaia_dr4_state="passed", gaia_dr4_retryable=False), now)
    assert not triage._triage_needs_retry(
        {**entry(old, gaia_dr4_state="inconclusive"), "target": {"tier": "closed"}}, now)


def test_sg1_closes_every_event_on_the_refit_transit(monkeypatch, tmp_path):
    p, t0 = 4.776, 2460157.4334
    refit = {"state": "passed", "t0_bjd": t0, "period_days": p, "t0_err_days": 0.0017,
             "period_err_days": 2e-5, "cov_t0_period": 0.0}

    def ev(label, mid, depth=9000.0, **kw):
        return {"label": label, "product": "s96", "mid_bjd": mid, "depth_ppm": depth, "duration_h": 0.89,
                "closure": None, "period_eligible": True, **kw}

    events = [ev("E5", t0 + 159 * p - 18 / 1440), ev("E3", t0 + 154 * p - 9 / 1440),
              ev("E6", t0 + 160 * p + 1.4), ev("E2", t0 + 156 * p, depth=-2000.0),
              ev("E9", t0 + 158 * p, period_eligible=False)]
    target = {"tic": 231833236, "events": events, "best_event": events[0]}
    monkeypatch.setattr(triage.triage_external, "query_exofop_target",
                        lambda tic, cache_dir, **kw: {"state": "passed", "data": {}})
    monkeypatch.setattr(triage.triage_sg1, "review", lambda **kw: {"state": "passed", "ephemerides": [
        {"toi": "TOI 2648.01", "duration_h": 1.71, "refit": refit}]})
    matches = triage._sg1_known_events(target, tmp_path, None)
    assert [m["label"] for m in matches] == ["E5", "E3"]
    assert all(abs(m["residual_min"]) < 20 and m["toi"] == "TOI 2648.01" for m in matches)

    monkeypatch.setattr(triage.triage_external, "query_exofop_target",
                        lambda tic, cache_dir, **kw: {"state": "inconclusive", "error": "timeout"})
    assert triage._sg1_known_events(target, tmp_path, None) == []


@pytest.mark.parametrize(("snr", "tier", "disposition"), [
    (1.8, "closed", "closed_below_detection_floor"),
    (6.0, "T2", None),
])
def test_target_with_only_sub_floor_dips_closes(archive, monkeypatch, snr, tier, disposition):
    target = next(t for t in triage.build_inventory(triage.discover_targets(archive["handbacks_dirs"]),
                  triage._parse_exofop(CSV), spoc_db=archive["spoc_db"]) if t["tic"] == 101)
    target["follow_held_out"] = False
    events = []
    for ev in target["events"]:
        if ev.get("closure") or (ev.get("depth_ppm") or 0) <= 0:
            events.append(ev)
            continue
        err = ev["depth_ppm"] / snr
        events.append(dict(ev, depth_err_ppm=err, snr=snr))
    target.update(events=events, best_event=events[0])
    monkeypatch.setattr(triage.triage_sg1, "review", lambda **kw: {
        "state": "passed", "observations": [], "errors": [], "ephemerides": []})
    out = archive["state_dir"] / f"floor-{snr}"
    out.mkdir()
    options = triage.Options(revet_discovery=False, run_prf=False, use_tesscut=False, use_external_archives=True)
    result = triage._triage_target(archive["root"], target, "t2-triage-v7-b01", out, out, options,
                                   Event(), lambda _: None, {})
    assert result["target"]["tier"] == tier
    assert result["diagnostics"]["detection_floor_state"] == ("closed" if disposition else "open")
    if disposition:
        assert result["disposition"] == disposition
        triage._write_target(out, result)
        assert "`closed_below_detection_floor`" in (out / "REPORT.md").read_text()
        record = _read(out / "sky_record.json")
        assert record["outcome"] == "pipeline_check"
        assert {"name": "Open dips above the discovery bucket S/N floor", "state": "failed"} in record["checks"]


def test_detection_floor_requeues_only_held_targets_with_a_sub_floor_best_dip():
    target = {"tic": 101, "slug": "toi-101-01", "identity_slugs": ["toi-101-01"],
              "best_event": {"label": "E1"}, "follow_held_out": True}
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False)
    now = triage._triage_capabilities(target, options)
    assert now["detection_floor"] == triage.DETECTION_FLOOR == 1
    old = {k: v for k, v in now.items() if k != "detection_floor"}

    def entry(depth, err, disposition="t2_archival_ceiling", **diagnostics):
        return {"target": {"tier": "T2", "disposition": disposition, "depth_ppm": depth, "depth_err_ppm": err},
                "capabilities": old, "diagnostics": diagnostics,
                "archival_watermark": {"searched_tess_sectors": [1], "searched_archives": ["MAST"]}}

    assert triage._triage_needs_retry(entry(2654.3, 1460.6), now)  # TOI-2648.01 after b38
    assert triage._triage_needs_retry(entry(2654.3, 1460.6, "t2_held_inconclusive"), now)
    assert not triage._triage_needs_retry(entry(9000.0, 1000.0), now)
    assert not triage._triage_needs_retry(entry(-500.0, 1000.0), now)
    assert not triage._triage_needs_retry(entry(2654.3, 1460.6, guarded_repeat=True), now)
    assert not triage._triage_needs_retry({**entry(2654.3, 1460.6), "capabilities": now}, now)


SHORT = {'toi': '101.01', 'disp': 'PC', 'period_days': 2.0, 't0_bjd': MID - 1.0,
         'duration_h': 2., 'period_err_days': 1e-6, 'epoch_err_days': 1e-3}


@pytest.mark.parametrize('change, fires', [
    ({}, True),
    ({'period_days': 4.0, 't0_bjd': MID - 2.0}, False),
    ({'epoch_err_days': None}, False),
    ({'epoch_err_days': 0.2}, False),
    ({'t0_bjd': MID - 1.15}, False),
    ({'t0_bjd': MID - 1.09}, True),
])
def test_secondary_review_flags_deep_dip_near_short_host_half_phase(change, fires):
    row = SHORT | change
    review = triage.secondary_review(MID, 2.0, 1500.0, [row], row)
    assert review['phase_reference_toi'] == '101.01'
    assert review['event_phase'] == pytest.approx(((MID - row['t0_bjd']) / row['period_days']) % 1)
    model, = review['secondary_models']
    assert model['phase_assessment'] in {'circular_secondary_match', 'eccentric_secondary_candidate'}
    assert (review['suspected_eb'] is not None) is fires
    if fires:
        assert review['suspected_eb']['toi'] == '101.01' and review['phase_sigma'] is not None
    if change.get('epoch_err_days', 0) is None:
        assert review['phase_sigma'] is None


def test_secondary_review_depth_threshold_and_custom_rule():
    assert triage.secondary_review(MID, 2.0, 999.0, [SHORT])['suspected_eb'] is None
    loose = triage.SuspectedEBRule(max_period_days=3.0, min_depth_ppm=500.0, max_half_phase_offset=0.05)
    review = triage.secondary_review(MID, 2.0, 999.0, [SHORT], None, loose)
    assert review['suspected_eb']['toi'] == '101.01' and review['suspected_eb_rule']['min_depth_ppm'] == 500.0
    assert triage.secondary_review(MID, 2.0, 1500.0, [])['event_phase'] is None
    for bad in ({'max_period_days': 0}, {'min_depth_ppm': -1}, {'max_half_phase_offset': 0.3},
                {'max_half_phase_offset': float('nan')}):
        with pytest.raises(ValueError):
            triage.SuspectedEBRule(**bad).validate()
    assert triage.Options(eb_max_period_days=3.0).eb_rule.max_period_days == 3.0


def test_measure_gate_records_phase_and_routes_suspected_eb(tmp_path):
    _, stage = _stage(tmp_path, 101, depth_ppm=1500.0)
    ev, = _read(stage / 'vetting/vetting.json')['events']
    nulls = _read(stage / 'event_null.json')['events']
    gate = triage._measure_gate(ev, {}, nulls, [SHORT], SHORT)
    assert gate['event_phase'] == pytest.approx(0.5) and gate['phase_sigma'] is not None
    assert gate['secondary_assessment'] == 'circular_secondary_match'
    assert gate['suspected_eb']['toi'] == '101.01' and gate['checks']['secondary'] == 'failed'
    assert gate['bucket'] == 'KNOWN_OR_SECONDARY'
    off = SHORT | {'t0_bjd': MID - 0.5}
    gate = triage._measure_gate(ev, {}, nulls, [off], off)
    assert gate['suspected_eb'] is None and gate['event_phase'] == pytest.approx(0.25)
    assert gate['checks']['secondary'] == 'passed'


def test_suspected_eb_requeues_only_held_targets_it_applies_to():
    capabilities = {'stage_a': 2, 'prf': False, 'hlsp': False, 'held_out_sectors': 0}
    target = {'tier': 'T2', 'name': 'TOI-101.01', 'event_bjd': MID, 'depth_ppm': 1500.0}
    entry = {'target': target, 'capabilities': capabilities, 'discovery': {'catalog_tois': [SHORT]}}
    upgraded = {**capabilities, 'suspected_eb': triage.SUSPECTED_EB}
    assert [flag['toi'] for flag in triage.suspected_eb_may_apply(entry)] == ['101.01']
    assert triage._triage_needs_retry(entry, upgraded)
    shallow = {**entry, 'target': {**target, 'depth_ppm': 500.0}}
    assert not triage.suspected_eb_may_apply(shallow)
    assert not triage._triage_needs_retry(shallow, upgraded)
    strict = triage.SuspectedEBRule(min_depth_ppm=2000.0)
    assert not triage._triage_needs_retry(entry, upgraded, strict)
    assert not triage._triage_needs_retry({**entry, 'target': {**target, 'tier': 'closed'}}, upgraded)


def test_run_t2_triage_cli_passes_background_guard_settings(archive, monkeypatch):
    seen = []
    monkeypatch.setattr(triage, 'run_batches', lambda **kw: seen.append(kw['options']) or 0)
    flags = ['--once', '--bkg-implied-fail-fraction', '0.6', '--bkg-implied-inconclusive-fraction', '0.3',
             '--no-moving-object-lookup', '--moving-object-radius-arcsec', '300']
    assert run_t2_triage.main(_cli_args(archive) + flags) == 0
    rule = seen[0].background_rule
    assert (rule.implied_fail_fraction, rule.implied_inconclusive_fraction) == (0.6, 0.3)
    assert rule.moving_object_lookup is False and rule.moving_object_radius_arcsec == 300.0


def test_run_t2_triage_cli_passes_eb_thresholds(archive, monkeypatch):
    seen = []
    monkeypatch.setattr(triage, 'run_batches', lambda **kw: seen.append(kw['options']) or 0)
    flags = ['--once', '--eb-max-period-days', '3', '--eb-min-depth-ppm', '800', '--eb-max-half-phase-offset', '0.03']
    assert run_t2_triage.main(_cli_args(archive) + flags) == 0
    assert seen[0].eb_rule == triage.SuspectedEBRule(3.0, 800.0, 0.03)


def test_run_batches_closes_target_whose_only_dip_is_a_suspected_eb_secondary(archive, monkeypatch):
    csv = CSV + f'101,101.01,PC,{MID - 1},2,2,1500,0.001,0.000001,short-period host\n'
    catalog = triage._parse_exofop(csv)
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *args, **kwargs: (catalog, {"n_rows": 4}))
    monkeypatch.setattr(triage, "_fetch_product", lambda pid, path, cap: path.write_bytes(b"Mock FITS") and {
        "product_id": pid, "archive": "MAST", "sha256": triage.sha256_file(path)})
    monkeypatch.setattr(triage, "analyze_sector", lambda path, rec, *a: _held_out_result(rec, detected=False))
    options = triage.Options(run_prf=False, max_held_out_sectors=0, use_hlsp=False, revet_discovery=False,
                             use_tesscut=False, eb_min_depth_ppm=500.0)
    triage.run_batches(**archive, options=options, workers=1, batch_size=4)
    entry = _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]["tic:101"]
    assert entry["target"]["disposition"] == "closed_suspected_eb_secondary"
    assert entry["diagnostics"]["event_phase"] == pytest.approx(0.5)
    assert entry["diagnostics"]["suspected_eb_tois"] == ["101.01"]
    result = _read(archive["output_dir"] / entry["cycle"] / "tic-101" / "TRIAGE.json")
    assert result["suspected_eb"]["closes_target"] is True
    assert result["suspected_eb"]["rule"]["min_depth_ppm"] == 500.0
    assert result["discovery"]["best_event"]["secondary_assessment"] == "circular_secondary_match"
    others = _read(archive["state_dir"] / "t2_triage_ledger.json")["targets"]
    assert all(row["target"]["disposition"] != "closed_suspected_eb_secondary"
               for key, row in others.items() if key != "tic:101")
