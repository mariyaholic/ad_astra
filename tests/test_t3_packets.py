"""Exercise T3 packet and decision contracts with offline fixtures."""
from __future__ import annotations

import csv
import json
from types import SimpleNamespace

import numpy as np
import pytest

from cygnus import cloud_diagnostics as diagnostics
from cygnus import t3_packets as packets
from cygnus.fileio import sha256_file

MID = 2459000.
TARGET = {"name": "Test target", "tic": 20, "ra_deg": 210., "dec_deg": -20.,
          "tmag": 11., "depth_ppm": 1200., "duration_h": 2.4, "period_days": 4.,
          "defining_events": {"E1": MID}}
SOURCE = {"archive": "Test archive", "product_id": "fixture1", "url": "https://example.invalid/fixture",
          "retrieved_utc": "2026-10-17T00:00:00Z", "method": "Synthetic input for offline validation."}
EVENT = {"target": TARGET, "event_label": "E1", "event_bjd": MID, "provenance": SOURCE}
RECORD = {"id": "fixture", "evidence": "Unverified lead",
          "targets": [{"frame": "ICRS", "epoch": "J2015.5"}]}


@pytest.fixture
def blind_target():
    target = {**TARGET, "route": "blind_transit"}
    del target["tic"]
    return target


@pytest.fixture
def pixel_inputs():
    from cygnus.analysis.prf import source_model

    axis = np.exp(-.5 * ((np.arange(117) - 58) / 9.) ** 2)
    prf = np.outer(axis, axis)
    return {"difference": source_model(prf, (11, 11), 5., 5.), "sigma": np.full((11, 11), .01),
            "prf": prf, "positions": {TARGET["name"]: (5., 5.), "Gaia fixture": (8., 8.)}}


@pytest.fixture
def rv_inputs():
    from cygnus.analysis.rv import rv_template

    time = MID + np.linspace(0, 15, 30)
    rows = list(zip(time, 12. + 6. * rv_template(time, 4., MID), np.full(len(time), .02)))
    return {"rows": rows, "periods_days": [4.]}


def assert_packet(root, packet):
    assert packet["sha256"] == sha256_file(root / packet["path"])
    validation_path = root / packet["validation"]["path"]
    assert packet["validation"]["sha256"] == sha256_file(validation_path)
    validation = json.loads(validation_path.read_text())
    assert validation["schema"] == "cygnus.t3_validation/1"
    assert validation["target"] == TARGET["name"]
    assert validation["input_sha256"] == packet["sha256"]
    assert validation["state"] == "passed"
    assert all(check["name"] and check["source"] and check["state"] == "passed" for check in validation["checks"])


def test_prf_packet_is_bound_to_the_measured_event(tmp_path, pixel_inputs):
    result = packets.build_prf_packet(tmp_path, "out", **EVENT, **pixel_inputs)
    assert result["built"]
    packet = result["packet"]
    assert packet["path"] == "out/t3_packets/prf_E1.npz"
    assert_packet(tmp_path, packet)
    path = tmp_path / packet["path"]
    assert path.stat().st_size <= 64 * 1024**2
    with np.load(path, allow_pickle=False) as archive:
        for field in ("difference", "sigma", "prf"):
            np.testing.assert_array_equal(archive[field], pixel_inputs[field])
    result = diagnostics.run_diagnostics(tmp_path, RECORD, {"prf_source_fit": packet},
                                         ["prf_source_fit"], target=TARGET)
    assert result["complete"]
    assert result["tests"]["prf_source_fit"]["result"]["per_floor"]["0.01"]["best"] == TARGET["name"]


@pytest.mark.parametrize("change", [
    {"positions": {TARGET["name"]: (True, 5.), "Gaia fixture": (8., 8.)}},
    {"positions": {TARGET["name"]: (5.,), "Gaia fixture": (8., 8.)}},
    {"shifts": [(0., False)]}, {"shifts": [[0., "0.0"]]}, {"shifts": [{0., 1.}]},
    {"floors": [True, .03]}, {"floors": [None, .03]}, {"floors": [[.01, .02], .03]},
])
def test_prf_diagnostic_rejects_invalid_coordinate_and_floor_values(tmp_path, pixel_inputs, change):
    packet = packets.build_prf_packet(tmp_path, "out", **EVENT, **pixel_inputs)["packet"]
    with pytest.raises(ValueError, match="PRF"):
        diagnostics._prf(tmp_path, packet | change, TARGET)


def test_packet_paths_allow_a_symlinked_ancestor_and_reject_an_escape(tmp_path, tmp_scratch, pixel_inputs):
    ancestor = tmp_path / "storage"
    root = ancestor / "repo"
    root.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(ancestor, target_is_directory=True)
    result = packets.build_prf_packet(alias / "repo", alias / "repo" / "out", **EVENT, **pixel_inputs)
    assert result["built"]
    assert result["packet"]["path"] == "out/t3_packets/prf_E1.npz"
    assert_packet(root, result["packet"])

    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    result = packets.build_prf_packet(root, alias / "repo" / "escape", **EVENT, **pixel_inputs)
    assert not result["built"]
    assert not list(outside.iterdir())


@pytest.mark.parametrize("change", [
    {"difference": None}, {"difference": np.ones((102, 11))}, {"difference": np.zeros((11, 11))},
    {"sigma": np.zeros((11, 11))}, {"sigma": np.ones((11, 10))}, {"prf": np.ones((116, 117))},
    {"prf": np.full((117, 117), -1)}, {"prf": np.full((117, 117), np.nan)},
    {"positions": {"Test target": (11, 5), "other": (0, 0)}},
    {"positions": {"Test target": (1, 5), "other": (0, np.inf)}},
    {"positions": {"other": (0, 0), "another": (1, 1)}},
    {"shifts": []}, {"floors": [.01, .01]}, {"event_bjd": MID + 1},
    {"provenance": {**SOURCE, "url": "http://example.invalid"}},
    {"provenance": {**SOURCE, "retrieved_utc": "2026-10-17T00:00:00"}},
])
def test_prf_rejects_invalid_data_without_writing(tmp_path, pixel_inputs, change):
    result = packets.build_prf_packet(tmp_path, "out", **(EVENT | pixel_inputs | change))
    assert not result["built"] and result["reason"] and isinstance(result["checks"], list)
    assert not (tmp_path / "out").exists()


def t2_stage(root):
    stage = root / "t2"
    (stage / "vetting").mkdir(parents=True)
    (stage / "vetting/vetting.json").write_text(json.dumps({"events": [
        {"label": "E1", "product": "fixture.fits", "fit": {
            "mid_bjd": MID, "duration_h": 2.4, "depth_ppm": 1200., "depth_err_ppm": 30., "n_in": 8}}]}))
    (stage / "period_aliases.json").write_text(json.dumps({"candidates": [
        {"product": "fixture.fits", "aliases": [{"period_days": 4., "verdict": "allowed"},
                                               {"period_days": 2., "verdict": "excluded"}]}]}))
    return stage


def test_prf_stage_requires_provenance_for_both_inputs(tmp_path, pixel_inputs):
    stage = t2_stage(tmp_path)
    pixel = {key: value for key, value in pixel_inputs.items() if key != "prf"}
    assert not packets.build_prf_packet_from_stage(tmp_path, stage, "out", target=TARGET)["built"]
    result = packets.build_prf_packet_from_stage(
        tmp_path, stage, "out", target=TARGET, prf_array=pixel_inputs["prf"],
        tpf_loader=lambda target, event: {**pixel, "provenance": SOURCE})
    assert not result["built"]
    assert not (tmp_path / "out").exists()
    result = packets.build_prf_packet_from_stage(
        tmp_path, stage, "out", target=TARGET, tpf_loader=lambda target, event: {**pixel, "provenance": SOURCE},
        prf_loader=lambda target, event, data: {"prf": pixel_inputs["prf"],
                                              "provenance": {**SOURCE, "product_id": "calibration"}})
    assert result["built"]
    assert result["packet"]["provenance"]["prf_calibration"]["product_id"] == "calibration"
    assert result["packet"]["event_bjd"] == MID


def test_blind_prf_stage_matches_target_pixel_file_by_position(tmp_path, blind_target, pixel_inputs):
    from astropy.io import fits

    stage = t2_stage(tmp_path)
    ra, dec = blind_target["ra_deg"], blind_target["dec_deg"]
    primary = fits.PrimaryHDU(header=fits.Header({"RA_OBJ": ra + .0001, "DEC_OBJ": dec, "SECTOR": 1}))
    time = np.arange(-.2, .201, .005)
    flux = np.full((len(time), 2, 2), 1000.)
    flux[np.abs(time) < .05, 0, 0] -= 10.
    table = fits.BinTableHDU.from_columns([
        fits.Column(name="TIME", format="D", array=time),
        fits.Column(name="FLUX", format="4E", dim="(2,2)", unit="e-/s", array=flux),
        fits.Column(name="FLUX_ERR", format="4E", dim="(2,2)", unit="e-/s", array=np.ones_like(flux)),
        fits.Column(name="QUALITY", format="J", array=np.zeros(len(time), dtype=int)),
    ])
    table.header.update({"TIMESYS": "TDB", "TIMEUNIT": "d", "TIMEREF": "SOLARSYSTEM", "BJDREFI": int(MID)})
    aperture = fits.ImageHDU(np.ones((2, 2)), header=fits.Header({
        "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN", "CRVAL1": ra, "CRVAL2": dec,
        "CRPIX1": 1.5, "CRPIX2": 1.5, "CDELT1": -.005, "CDELT2": .005,
    }))
    path = tmp_path / "tess-s0001_tp.fits"
    fits.HDUList([primary, table, aperture]).writeto(path)
    (tmp_path / "gaia.csv").write_text(f"source_id,ra,dec,pmra,pmdec\n1,{ra},{dec},0,0\n2,{ra},{dec + .003},0,0\n")
    gaia = {"state": "done", "target_gaia": "1", "source_file": "gaia.csv", "neighbours": [{"source_id": "2"}]}

    def load_tpf(target, event):
        source = {"id": path.name, "sha256": sha256_file(path)}
        return packets._tpf_inputs(tmp_path, path, target, {**event, "gaia_neighbours": gaia}, source)

    def build(target):
        return packets.build_prf_packet_from_stage(
            tmp_path, stage, "out", target=target, tpf_loader=load_tpf,
            prf_loader=lambda *_: {"prf": pixel_inputs["prf"], "provenance": SOURCE})

    assert not build({**blind_target, "ra_deg": ra + .01})["built"]
    result = build(blind_target)
    assert result["built"], result
    assert result["packet"]["tic"] is None
    assert_packet(tmp_path, result["packet"])


def test_rv_packet_can_use_the_measured_epoch_and_surviving_alias(tmp_path, rv_inputs):
    stage = t2_stage(tmp_path)
    dataset = {**packets.RV_CONVENTIONS, "rows": rv_inputs["rows"], "provenance": SOURCE}
    for bad in ({"velocity_unit": "m/s"}, {"time_standard": "JD"}, {"rv_frame": "heliocentric"},
                {"rows": rv_inputs["rows"][:5]}):
        assert packets.discover_archival_rvs(TARGET, fetcher=lambda _, bad=bad: [dataset | bad]) == []
    result = packets.build_rv_packet_from_stage(tmp_path, stage, "out", target=TARGET, fetcher=lambda _: [dataset])
    assert result["built"]
    packet = result["packet"]
    assert packet["path"] == "out/t3_packets/rv_E1.csv"
    assert packet["periods_days"] == [4.]
    assert_packet(tmp_path, packet)
    with (tmp_path / packet["path"]).open() as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 30 and float(rows[0]["time_bjd_tdb"]) == MID
    result = diagnostics.run_diagnostics(tmp_path, RECORD, {"rv_fit": packet}, ["rv_fit"], target=TARGET)
    assert diagnostics.synthesize_t3_verdict(RECORD, result, TARGET)["verdict"] == "recommend_close_companion"


def test_blind_rv_stage_skips_tic_queries_and_accepts_supplied_series(tmp_path, monkeypatch, blind_target, rv_inputs):
    stage = t2_stage(tmp_path)

    def unexpected_archive(name):
        pytest.fail(f"Unexpected archive lookup for a target without a TIC: {name}")

    monkeypatch.setattr("cygnus.multi.archives.base.get", unexpected_archive)
    assert packets._exoarchive_rvs(blind_target) == packets._vizier_rvs(blind_target) == []
    unavailable = packets.build_rv_packet_from_stage(tmp_path, stage, "out", target=blind_target)
    assert not unavailable["built"] and "No archival RV series" in unavailable["reason"]

    dataset = {**packets.RV_CONVENTIONS, "rows": rv_inputs["rows"], "provenance": SOURCE}
    result = packets.build_rv_packet_from_stage(tmp_path, stage, "out", target=blind_target, fetcher=lambda _: [dataset])
    assert result["built"], result
    assert result["packet"]["tic"] is None
    assert_packet(tmp_path, result["packet"])


@pytest.mark.parametrize("first_periods", [[], list(range(1, 34))])
def test_rv_packet_uses_later_event_with_bounded_aliases(tmp_path, rv_inputs, first_periods):
    stage = t2_stage(tmp_path)
    vetting = stage / "vetting/vetting.json"
    report = json.loads(vetting.read_text())
    first, = report["events"]
    second = {**first, "label": "E2", "product": "second.fits", "fit": {**first["fit"], "mid_bjd": MID + 1}}
    report["events"].append(second)
    vetting.write_text(json.dumps(report))
    (stage / "period_aliases.json").write_text(json.dumps({"candidates": [
        {"product": first["product"], "allowed_periods_days": first_periods},
        {"product": second["product"], "allowed_periods_days": [5.]},
    ]}))
    target = {**TARGET, "defining_events": {"E1": MID, "E2": MID + 1}}
    dataset = {**packets.RV_CONVENTIONS, "rows": rv_inputs["rows"], "provenance": SOURCE}
    result = packets.build_rv_packet_from_stage(tmp_path, stage, "out", target=target, fetcher=lambda _: [dataset])
    assert result["built"]
    assert result["packet"]["event_label"] == "E2"
    assert result["packet"]["event_bjd"] == MID + 1
    assert result["packet"]["periods_days"] == [5.]


@pytest.mark.parametrize("change", [
    {"rows": [(MID, 1., .1)] * 6}, {"rows": [(MID+i, 1., -1.) for i in range(6)]},
    {"rows": [(MID+i, np.inf, 1.) for i in range(6)]}, {"rows": None},
    {"periods_days": []}, {"periods_days": [4.] * 33}, {"jitters_kms": [-.01]},
    {"velocity_unit": "m/s"}, {"rv_frame": "heliocentric"}, {"time_standard": "HJD_UTC"},
])
def test_rv_builder_rejects_wrong_units_or_invalid_epochs(tmp_path, rv_inputs, change):
    assert not packets.build_rv_packet(tmp_path, "out", **(EVENT | rv_inputs | change))["built"]
    assert not (tmp_path / "out").exists()


def photometry(pid, sector, *, dip=0., center=MID + 4, gaps=(), noise=0.00001):
    offset = np.arange(-.26, .261, .005)
    remove = np.zeros_like(offset, dtype=bool)
    for lo, hi in gaps:
        remove |= (offset > lo) & (offset < hi)
    offset = offset[~remove]
    flux = 1. + noise * np.sin(np.arange(len(offset))) - dip * (np.abs(offset) <= .05)
    return {"product_id": pid, "sector": sector, "instrument": "TESS",
            "time_bjd_tdb": center + offset, "flux": flux, "flux_err": np.full(len(offset), noise)}


def independent(*items, aliases=(4.,), discovery=("discovery.fits",), sectors=(1,)):
    return packets.check_independent_sky(
        TARGET, defining_events=TARGET["defining_events"], period_aliases=aliases,
        discovery_products=discovery, discovery_sectors=sectors, adapters={"fixtures": lambda _, **kw: items})


def test_blind_independent_sky_matches_tess_light_curves_by_position(monkeypatch, blind_target):
    from cygnus.multi.archives.base import ProductRef

    off_target = ProductRef("mast", "offset.fits", format="spoc_lc", extra={"sector": 2})
    on_target = ProductRef("mast", "repeat.fits", format="spoc_lc", extra={"sector": 2})
    series = photometry(on_target.product_id, 2, dip=.0012)

    def discover(target, *, collection, **options):
        if collection != "TESS":
            return []
        assert target.tic is None and options["radius_arcsec"] == 3
        return [off_target, on_target]

    def fetch(ref, path, **options):
        path.write_text(ref.product_id)
        return path

    def read(path, ref):
        offset = .01 if ref == off_target else .0001
        return SimpleNamespace(
            primary={"RA_OBJ": blind_target["ra_deg"] + offset, "DEC_OBJ": blind_target["dec_deg"], "SECTOR": 2},
            time_scale="TDB", time_unit="d", bjdref=2457000, time_bjd=series["time_bjd_tdb"],
            table_header={}, fluxes={"PDCSAP": series["flux"]}, flux_errs={"PDCSAP": series["flux_err"]},
            quality=np.zeros_like(series["flux"], dtype=int))

    archive = SimpleNamespace(discover=discover, fetch=fetch, read=read)
    monkeypatch.setattr("cygnus.multi.archives.base.get", lambda name: archive)
    result = packets.check_independent_sky(
        blind_target, defining_events=blind_target["defining_events"], period_aliases=[4.], discovery_sectors=[1])

    assert result["state"] == "passed", result
    assert [row["product_id"] for row in result["products"]] == [on_target.product_id]
    assert "archive_errors" not in result


def test_independent_sky_filters_products_and_reductions_before_measuring():
    result = independent(photometry("discovery.fits", 2, dip=.0012),
                         photometry("another-reduction.fits", "s0001", dip=.0012),
                         photometry("parent-alias.fits", 2, dip=.0012) | {"parent_product_id": "discovery.fits"},
                         photometry("new.fits", 3, dip=.0012))
    assert result["excluded_same_pixel"] == ["discovery.fits", "another-reduction.fits", "parent-alias.fits"]
    assert result["state"] == "passed" and result["ran"]
    assert [p["product_id"] for p in result["products"]] == ["new.fits"]
    epoch, = result["tested_epochs"]
    assert epoch["predicted_bjd_tdb"] == MID + 4 and epoch["cycle"] == 1
    assert epoch["depth_ratio"] == pytest.approx(1, abs=.1) and epoch["snr"] >= 5


@pytest.mark.parametrize("pid,metadata", [
    ("QLP_ffi_s0001_lc.fits", {}),
    ("ffi_s0001_lc.fits", {"mission": "Eleanor"}),
    ("ffi_lc.fits", {"url": "https://example.invalid/TgLc/ffi_s0001_lc.fits"}),
    ("ffi_s0001_lc.fits", {"collection": "HLSP"}),
    ("ffi_lc.fits", {"sector": "Sector 1"}),
    ("ffi_lc.fits", {"collection": "hlsp_qlp"}),
])
def test_independent_sky_excludes_tess_ffi_with_shared_or_unknown_sector(pid, metadata):
    item = {**photometry(pid, None, dip=.0012), "instrument": "FFI", **metadata}
    result = independent(item)
    assert result["excluded_same_pixel"] == [pid]
    assert result["state"] == "not_tested" and not result["tested_epochs"]


def test_independent_sky_excludes_multisector_products_when_the_second_sector_overlaps():
    pid = "hlsp_tglc_tess_ffi_s0001-s0002_lc.fits"
    result = independent(photometry(pid, None, dip=.0012), sectors=(2,))
    assert result["excluded_same_pixel"] == [pid]
    assert result["state"] == "not_tested"
    assert independent(photometry("new.fits", 2, dip=.0012), sectors=(), discovery=(pid,))[
        "excluded_same_pixel"] == ["new.fits"]


@pytest.mark.parametrize("depth, state", [(0., "ruled_out"), (.006, "inconsistent_dip")])
def test_independent_sky_requires_detected_alias_to_survive_other_covered_cycles(depth, state):
    first = photometry("first.fits", 2, dip=.0012)
    second = photometry("second.fits", 3, center=MID + 8, dip=depth)
    result = independent(first, second)
    assert [(e["cycle"], e["state"]) for e in result["tested_epochs"]] == [(1, "detected"), (2, state)]
    assert result["state"] == "inconclusive"

    other_alias = photometry("third.fits", 4, center=MID + 6, dip=.0012)
    assert independent(first, second, other_alias, aliases=(4., 6.))["state"] == "passed"


def test_independent_sky_cannot_pass_an_alias_with_truncated_cycles():
    first = photometry("long-span.fits", 2, dip=.0012)
    flat = photometry("flat.fits", 2, center=MID + 513 * 4)
    assert independent(flat)["tested_epochs"][0]["state"] == "ruled_out"
    product = {**first, **{key: np.concatenate((first[key], flat[key]))
                           for key in ("time_bjd_tdb", "flux", "flux_err")}}

    result = independent(product)
    assert result["tested_epochs"][0]["state"] == "detected"
    assert result["state"] == "inconclusive"
    assert result["truncated_aliases"] == [{"event_index": 0, "period_days": 4.,
                                             "product_ids": ["long-span.fits"]}]

    other_alias = photometry("other.fits", 3, center=MID + 7, dip=.0012)
    assert independent(product, other_alias, aliases=(4., 7.))["state"] == "passed"


def test_independent_sky_requires_precision_and_coverage_for_every_alias():
    quiet = photometry("precise.fits", 2)
    result = independent(quiet, aliases=(4., 2.))
    assert result["state"] == "failed" and result["ran"]
    assert all(e["state"] == "ruled_out" for e in result["tested_epochs"])
    assert independent(quiet, aliases=(4., 7.))["state"] == "inconclusive"
    assert independent(photometry("gap.fits", 2, gaps=((-0.04, 0.04),)))["state"] == "inconclusive"
    assert independent(photometry("noisy.fits", 2, noise=.0015))["state"] == "inconclusive"
    assert independent(photometry("wrong-depth.fits", 2, dip=.006))["state"] == "inconclusive"


def test_independent_sky_unavailable_never_runs_an_epoch_check():
    assert independent(photometry("same.fits", 1, dip=.0012))["state"] == "not_tested"
    result = independent(photometry("off-window.fits", 2, center=MID + 1))
    assert not result["ran"] and result["tested_epochs"] == []
    assert independent(photometry("unknown-sector.fits", None, dip=.0012))["state"] == "not_tested"
    result = independent(photometry("unbound-discovery.fits", 3, dip=.0012), sectors=())
    assert result["state"] == "not_tested" and not result["excluded_same_pixel"]


def test_independent_sky_accepts_a_distinct_instrument_without_tess_sector():
    future = photometry("kepler-fixture.fits", None, dip=.0012) | {"instrument": "Kepler"}
    assert independent(future)["state"] == "passed"


def verdict(tests, **fields):
    return diagnostics.synthesize_t3_verdict(RECORD, {"tests": tests, **fields}, TARGET)


def test_prf_blend_verdict_requires_consistency_over_all_floors():
    fits = {"preference_flips": False, "per_floor": {
        "0.01": {"best": "other", "chi2": {TARGET["name"]: 100., "other": 10.}},
        "0.03": {"best": "other", "chi2": {TARGET["name"]: 35., "other": 10.}}}}
    tests = {"prf_source_fit": {"ran": True, "result": fits}}
    result = verdict(tests)
    assert result["verdict"] == "recommend_close_blend"
    assert result["evidence_unchanged"] and not result["automated_promotion"]
    fits["per_floor"]["0.03"]["chi2"][TARGET["name"]] = 34.99
    assert verdict(tests)["verdict"] == "ready_for_human_review"
    fits["preference_flips"] = True
    assert verdict(tests)["verdict"] == "ready_for_human_review"


def test_rv_verdict_uses_minimum_chi_square_and_positive_formal_error():
    weak = {"chi2": 30., "semiamplitude_kms": 8., "formal_error_kms": 2.}
    strong = {"chi2": 20., "semiamplitude_kms": -5., "formal_error_kms": 1.}
    tests = {"rv_fit": {"ran": True, "result": {"fits": [weak, strong]}}}
    assert verdict(tests)["verdict"] == "recommend_close_companion"
    strong["formal_error_kms"] = 0.
    assert verdict(tests)["verdict"] == "ready_for_human_review"


def test_verdict_and_dossier_include_concrete_follow_up_and_kept_evidence():
    tests = {"archive_metadata": {"ran": True, "state": "inconclusive", "note": "Metadata retrieved."},
             "rv_fit": {"ran": False, "state": "not_tested", "build_note": "No eligible velocity series."}}
    info = {"tests": tests, "period_aliases_days": [4., 2.],
            "defining_events": [{"label": "E1", "mid_bjd": MID, "duration_h": 2.4,
                                 "depth_ppm": 1180., "depth_err_ppm": 50.}]}
    result = diagnostics.synthesize_t3_verdict(RECORD, info, TARGET)
    assert result["verdict"] == "archival_ceiling"
    observation = result["next_observations"][0]
    assert observation["frame"] == "ICRS" and observation["ra_deg"] == 210.
    assert observation["dec_deg"] == -20. and observation["tmag"] == 11.
    assert observation["period_aliases_days"] == [2., 4.] and observation["depth_ppm"] == 1180.
    text = diagnostics.render_t3_dossier(RECORD, info, result, TARGET)
    for token in ("CYGNUS CANDIDATE DOSSIER", "Unverified lead", "2459000.0 BJD_TDB", "1180.0 ± 50.0 ppm",
                  "No eligible velocity series", "Reproduction", "J2015.5"):
        assert token in text
    sky = {"independent_sky": {"ran": True, "state": "failed"}}
    assert verdict(sky)["verdict"] == "recommend_close_independent_null"
    sky["independent_sky"]["state"] = "passed"
    ready = verdict(sky)
    assert ready["verdict"] == "ready_for_human_review" and ready["independent_sky_passed"]
    assert verdict({"rv_fit": tests["rv_fit"]})["verdict"] == "incomplete"


@pytest.mark.parametrize("missing", [None, "unavailable"])
@pytest.mark.parametrize("field", ["period_days", "semiamplitude_kms", "formal_error_kms"])
def test_render_t3_dossier_handles_missing_rv_and_depth_measurements(field, missing):
    fit = {"chi2": 10., "period_days": 4., "semiamplitude_kms": 2., "formal_error_kms": .3, field: missing}
    info = {"tests": {"rv_fit": {"ran": True, "state": "inconclusive", "result": {"fits": [fit]}}},
            "defining_events": [
                {"label": "E1", "mid_bjd": MID, "duration_h": 2.4, "depth_ppm": 1180., "depth_err_ppm": missing},
                {"label": "E2", "mid_bjd": MID + 1, "duration_h": 2.4, "depth_ppm": missing, "depth_err_ppm": 50.},
            ]}
    outcome = diagnostics.synthesize_t3_verdict(RECORD, info, TARGET)
    dossier = diagnostics.render_t3_dossier(RECORD, info, outcome, TARGET)
    assert "The lowest chi-square fit has incomplete" in dossier
    assert "The measured depth is 1180.0 ppm." in dossier
    assert "Event E2 has a midpoint" in dossier
    assert "±" not in dossier and "None ppm" not in dossier and "unavailable ppm" not in dossier


def test_render_t3_dossier_counts_only_finite_numeric_photometry_depths():
    epochs = [{"depth_ppm": depth} for depth in (1200, 0., "unavailable", True, np.inf, np.nan, None)] + [{}]
    info = {"tests": {"independent_sky": {"ran": True, "state": "inconclusive", "tested_epochs": epochs}}}
    outcome = diagnostics.synthesize_t3_verdict(RECORD, info, TARGET)
    dossier = diagnostics.render_t3_dossier(RECORD, info, outcome, TARGET)
    assert "Photometry yielded 2 local depth measurements across 8 predicted product windows." in dossier


def test_run_diagnostics_records_unbuilt_reason(tmp_path):
    stage = t2_stage(tmp_path)
    result = diagnostics.run_diagnostics(tmp_path, RECORD, {}, ["prf_source_fit"], auto_build=True,
                                         stage_dir=stage, out_dir=tmp_path / "out", target=TARGET)
    row = result["tests"]["prf_source_fit"]
    assert row["state"] == "not_tested" and not row["ran"]
    assert "117×117" in row["build_note"]
