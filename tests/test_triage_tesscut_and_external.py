import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from cygnus import triage_ephemeris as timing
from cygnus import triage_external as external
from cygnus import triage_tesscut as tesscut


def test_triage_ephemeris_comparisons():
    events = [
        {"label": "E1", "mid_bjd": 2458356.866, "duration_h": 1.7, "depth_ppm": 1000},
        {"label": "E2", "mid_bjd": 2458361.643, "duration_h": 1.7, "depth_ppm": 1000},
        {"label": "E3", "mid_bjd": 2458366.42, "duration_h": 1.7, "depth_ppm": 1000},
    ]
    exofop_receipt = {
        "state": "passed",
        "data": {
            "planet_parameters": [
                {"provider": "user_uploaded", "name": "jroth_ephem", "t0_bjd": 2458356.866, "epoch_err_days": 0.0032, "period_days": 4.77669, "period_err_days": 0.00103}
            ]
        }
    }
    res = timing.compare_external_ephemerides(events, exofop_target_receipt=exofop_receipt)
    assert res["state"] == "passed"
    assert len(res["ephemeris_competitors"]) == 1
    assert res["ephemeris_competitors"][0]["matching_events_count"] == 3


def test_tesscut_sectors_and_cutout(tmp_path):
    # Test invalid coordinates
    inv = tesscut.query_tesscut_sectors(400.0, 0.0)
    assert inv["state"] == "inconclusive"

    # Mock fetch for sectors
    def mock_sector_opener(url):
        payload = {"results": [{"sector": 96, "camera": 1, "ccd": 2, "sectorName": "S96"}]}
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    sec_res = tesscut.query_tesscut_sectors(24.174, -64.876, opener=mock_sector_opener)
    assert sec_res["state"] == "passed"
    assert sec_res["sectors"] == [96]
    assert sec_res["sector_details"]["96"]["camera"] == 1

    # Test cutout fetch with synthetic zip
    hdu_primary = fits.PrimaryHDU()
    hdu_primary.header["TELESCOP"] = "TESS"
    hdu_primary.header["SECTOR"] = 96
    hdu_primary.header["CAMERA"] = 1
    hdu_primary.header["CCD"] = 1
    hdu_primary.header["BJDREFI"] = 2457000
    hdu_primary.header["TIMESYS"] = "TDB"

    n_cad = 60
    btjd = np.linspace(1500.0, 1500.5, n_cad)
    flux_arr = np.ones((n_cad, 11, 11), dtype=np.float32) * 100.0
    in_evt = np.abs((btjd + 2457000.0) - 2458500.25) <= 1.0 / 24.0
    flux_arr[in_evt, 5, 5] = 95.0
    err_arr = 0.1 * np.ones((n_cad, 11, 11), dtype=np.float32)
    col_time = fits.Column(name="TIME", format="D", array=btjd)
    col_flux = fits.Column(name="FLUX", format="121E", dim="(11,11)", array=flux_arr)
    col_err = fits.Column(name="FLUX_ERR", format="121E", dim="(11,11)", array=err_arr)
    col_qual = fits.Column(name="QUALITY", format="J", array=np.zeros(n_cad, dtype=int))
    hdu_tpf = fits.BinTableHDU.from_columns([col_time, col_flux, col_err, col_qual])
    hdu_tpf.header["EXTNAME"] = "LIGHTCURVE"

    hdu_wcs = fits.ImageHDU(data=np.zeros((11, 11)))
    hdu_wcs.header["EXTNAME"] = "WCS"
    hdu_wcs.header["CTYPE1"] = "RA---TAN"
    hdu_wcs.header["CTYPE2"] = "DEC--TAN"
    hdu_wcs.header["CRVAL1"] = 24.174
    hdu_wcs.header["CRVAL2"] = -64.876
    hdu_wcs.header["CRPIX1"] = 6.0
    hdu_wcs.header["CRPIX2"] = 6.0
    hdu_wcs.header["CDELT1"] = -0.0002778
    hdu_wcs.header["CDELT2"] = 0.0002778

    hdul = fits.HDUList([hdu_primary, hdu_tpf, hdu_wcs])
    fits_bytes = io.BytesIO()
    hdul.writeto(fits_bytes)
    raw_fits = fits_bytes.getvalue()

    zip_bytes_io = io.BytesIO()
    with zipfile.ZipFile(zip_bytes_io, "w") as zf:
        zf.writestr("tess-cutout.fits", raw_fits)
    valid_zip = zip_bytes_io.getvalue()

    def mock_cutout_opener(url):
        return io.BytesIO(valid_zip)

    cutout_res = tesscut.fetch_tesscut_cutout(24.174, -64.876, 96, tmp_path, size=11, opener=mock_cutout_opener)
    assert cutout_res["state"] == "passed"
    assert cutout_res["cached"] is False

    # Test cache retrieval
    cutout_res_cached = tesscut.fetch_tesscut_cutout(24.174, -64.876, 96, tmp_path, size=11, opener=mock_cutout_opener)
    assert cutout_res_cached["cached"] is True

    # Test PRF input extraction
    target = {"name": "TOI-2648.01", "ra_deg": 24.174, "dec_deg": -64.876}
    event = {"mid_bjd": 2458500.25, "duration_h": 2.0}
    gaia_neighbors = [{"source_id": "12345", "ra_deg": 24.1745, "dec_deg": -64.8755, "pmra": 10.0, "pmdec": -5.0}]
    provenance = {"sector": 96, "url": cutout_res["url"], "retrieved_utc": cutout_res["retrieved_utc"], "sha256": cutout_res["sha256"]}

    prf_inputs = tesscut.extract_tesscut_prf_inputs(
        cutout_res["path"], target, event, gaia_neighbors, provenance=provenance
    )
    assert prf_inputs["provenance"]["method"] == "TESScut FFI difference image"
    assert "TOI-2648.01" in prf_inputs["positions"]
    assert "Gaia DR3 12345" in prf_inputs["positions"]
    assert prf_inputs["localization"]["state"] == "done"
    assert "wcs_error_bound_pix" not in prf_inputs


def test_zip_traversal_rejection(tmp_path):
    zip_bytes_io = io.BytesIO()
    with zipfile.ZipFile(zip_bytes_io, "w") as zf:
        zf.writestr("../evil.fits", b"bad")
    bad_zip = zip_bytes_io.getvalue()

    def mock_opener(url):
        return io.BytesIO(bad_zip)

    res = tesscut.fetch_tesscut_cutout(24.0, -64.0, 1, tmp_path, opener=mock_opener)
    assert res["state"] == "inconclusive"
    assert "Unsafe path traversal" in res["error"]


def test_external_archives(tmp_path):
    # Test ExoFOP parsing with real schema structure
    exofop_mock_payload = {
        "basic_info": {"tic_id": "231833236"},
        "coordinates": {"ra": "24.17", "dec": "-64.87"},
        "tois": [{"toi": "TOI 2648.01"}],
        "planet_parameters": [
            {"prov": "toi", "prov_title": "TOIs (TESS Project)"},
            {"name": "TIC 231833236.01", "epoch": "2460157.43", "epoch_e": "0.001", "per": "4.773", "per_e": "0.0004", "dep_p": "11156.0", "dur": "1.7"}
        ],
        "time_series": [1, 2],
        "files": []
    }

    def mock_exofop_opener(url):
        return io.BytesIO(json.dumps(exofop_mock_payload).encode("utf-8"))

    exofop_res = external.query_exofop_target(231833236, tmp_path, opener=mock_exofop_opener)
    assert exofop_res["state"] == "passed"
    assert len(exofop_res["data"]["planet_parameters"]) == 1

    # Test ExoClock matching
    exoclock_mock_payload = {
        "TOI-2648.01": {
            "name": "TOI-2648.01",
            "t0_bjd_tdb": 2458356.866,
            "t0_unc": 0.001,
            "period_days": 4.77669,
            "period_unc": 0.001,
            "total_observations": 15
        }
    }

    def mock_exoclock_opener(url):
        return io.BytesIO(json.dumps(exoclock_mock_payload).encode("utf-8"))

    exoclock_res = external.query_exoclock("TOI-2648.01", tmp_path, opener=mock_exoclock_opener)
    assert exoclock_res["state"] == "passed"
    assert exoclock_res["matched"] is True
    assert exoclock_res["ephemeris"]["period_days"] == 4.77669

    # Test ZTF southern footprint short-circuit
    ztf_south = external.query_ztf_lightcurve(24.17, -64.87, {"depth_ppm": 1000}, tmp_path)
    assert ztf_south["state"] == "not_tested"
    assert ztf_south["coverage"] == "outside_footprint"

    # Test ZTF northern CSV parsing
    csv_content = "hjd,mag,magerr,catflags\n2459000.1,15.1,0.02,0\n2459000.2,15.12,0.02,0\n"
    # Need at least 20 obs for meaningful precision, let's generate 25 rows
    rows_lines = ["hjd,mag,magerr,catflags"]
    for i in range(25):
        rows_lines.append(f"{2459000.0 + i * 0.1},15.0,{0.01},0")
    ztf_csv_bytes = "\n".join(rows_lines).encode("utf-8")

    def mock_ztf_opener(url):
        return io.BytesIO(ztf_csv_bytes)

    ztf_north = external.query_ztf_lightcurve(24.17, 45.0, {"depth_ppm": 20000}, tmp_path, opener=mock_ztf_opener)
    assert ztf_north["state"] == "passed"
    assert ztf_north["n_obs"] == 25
    assert ztf_north["meaningful_precision"] is True

    # Test ASAS-SN check eligibility with mock vizier querier
    asassn_res = external.query_asassn_check(24.17, -64.87, 12.0, {"depth_ppm": 15000}, vizier_querier=lambda ra, dec, radius_arcsec, catalog: [])
    assert asassn_res["state"] == "passed"
    assert asassn_res["meaningful_precision"] is True


def test_external_cache_sha256_corruption_triggers_refetch(tmp_path):
    # ExoFOP cache hit vs corruption re-fetch
    calls = {"exofop": 0, "exoclock": 0, "ztf": 0}

    def exofop_opener(url):
        calls["exofop"] += 1
        payload = {
            "basic_info": {}, "coordinates": {}, "tois": [], "time_series": [], "files": [],
            "planet_parameters": [
                {"prov": "toi", "prov_title": "TOIs"},
                {"name": "TIC 123.01", "epoch": "2460000.0", "epoch_e": "0.001", "per": "5.0", "per_e": "0.0001", "dep_p": "1000", "dur": "2.0"},
            ],
        }
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    r1 = external.query_exofop_target(123, tmp_path, opener=exofop_opener)
    assert r1["cached"] is False and len(r1["sha256"]) == 64
    r2 = external.query_exofop_target(123, tmp_path, opener=exofop_opener)
    assert r2["cached"] is True and calls["exofop"] == 1
    (tmp_path / "exofop_tic123.json").write_text('{"corrupted": true}', encoding="utf-8")
    r3 = external.query_exofop_target(123, tmp_path, opener=exofop_opener)
    assert r3["cached"] is False and calls["exofop"] == 2

    # ExoClock cache hit vs corruption re-fetch
    def exoclock_opener(url):
        calls["exoclock"] += 1
        return io.BytesIO(json.dumps({"TOI-123.01": {"name": "TOI-123.01", "t0_bjd_tdb": 2460000.0, "t0_unc": 0.001, "period_days": 5.0, "period_unc": 0.0001}}).encode("utf-8"))

    c1 = external.query_exoclock("TOI-123.01", tmp_path, opener=exoclock_opener)
    assert c1["sha256"] != "cached" and len(c1["sha256"]) == 64
    c2 = external.query_exoclock("TOI-123.01", tmp_path, opener=exoclock_opener)
    assert c2["cached"] is True and calls["exoclock"] == 1
    (tmp_path / "exoclock_planets.json").write_text("{corrupt", encoding="utf-8")
    c3 = external.query_exoclock("TOI-123.01", tmp_path, opener=exoclock_opener)
    assert c3["cached"] is False and calls["exoclock"] == 2

    # ZTF cache hit vs corruption re-fetch
    rows_lines = ["hjd,mag,magerr,catflags"] + [f"{2459000.0 + i * 0.1},15.0,0.01,0" for i in range(25)]
    ztf_bytes = "\n".join(rows_lines).encode("utf-8")

    def ztf_opener(url):
        calls["ztf"] += 1
        return io.BytesIO(ztf_bytes)

    z1 = external.query_ztf_lightcurve(10.0, 20.0, {"depth_ppm": 20000}, tmp_path, opener=ztf_opener)
    assert z1["cached"] is False
    z2 = external.query_ztf_lightcurve(10.0, 20.0, {"depth_ppm": 20000}, tmp_path, opener=ztf_opener)
    assert z2["cached"] is True and calls["ztf"] == 1
    (tmp_path / "ztf_ra10.0_dec20.0.csv").write_text("hjd,mag,magerr,catflags\n", encoding="utf-8")
    z3 = external.query_ztf_lightcurve(10.0, 20.0, {"depth_ppm": 20000}, tmp_path, opener=ztf_opener)
    assert z3["cached"] is False and z3["n_obs"] == 25 and calls["ztf"] == 2


def test_compare_external_ephemerides_rejects_negative_errors_and_uses_source_duration():
    events = [{"label": "E1", "mid_bjd": 2460000.12, "duration_h": 1.0, "depth_ppm": 1000}]
    neg_err_receipt = {
        "state": "passed",
        "data": {"planet_parameters": [
            {"provider": "user_uploaded", "name": "bad", "t0_bjd": 2460000.0, "epoch_err_days": -0.001, "period_days": 5.0, "period_err_days": 0.0001, "duration_h": 2.0},
        ]},
    }
    res_neg = timing.compare_external_ephemerides(events, exofop_target_receipt=neg_err_receipt)
    assert res_neg["comparisons"][0]["state"] == "uncertain"

    wide_dur_receipt = {
        "state": "passed",
        "data": {"planet_parameters": [
            {"provider": "user_uploaded", "name": "wide", "t0_bjd": 2460000.0, "epoch_err_days": 0.001, "period_days": 5.0, "period_err_days": 0.0001, "duration_h": 6.0},
        ]},
    }
    res_wide = timing.compare_external_ephemerides(events, exofop_target_receipt=wide_dur_receipt)
    assert res_wide["comparisons"][0]["state"] == "consistent_within_3sigma"


def _create_synthetic_tesscut_fits(
    tmp_path,
    *,
    sector=96,
    telescop="TESS",
    camera=1,
    ccd=1,
    bjdrefi=2457000,
    timesys="TDB",
    n_cad=60,
    size=15,
    inject_transit=True,
    transit_depth=0.01,
):
    hdu_primary = fits.PrimaryHDU()
    hdu_primary.header["TELESCOP"] = telescop
    hdu_primary.header["SECTOR"] = sector
    hdu_primary.header["CAMERA"] = camera
    hdu_primary.header["CCD"] = ccd
    hdu_primary.header["BJDREFI"] = bjdrefi
    hdu_primary.header["TIMESYS"] = timesys

    btjd = 1500.0 + np.arange(n_cad, dtype=float) * (1800.0 / 86400.0)
    flux_arr = np.ones((n_cad, size, size), dtype=np.float32) * 100.0
    flux_arr[:, size // 2, size // 2] += 5000.0

    if inject_transit:
        in_evt = (np.arange(n_cad) >= n_cad // 3) & (np.arange(n_cad) <= 2 * n_cad // 3)
        flux_arr[in_evt, size // 2, size // 2] -= transit_depth * 5000.0

    err_arr = 1.0 * np.ones((n_cad, size, size), dtype=np.float32)
    col_time = fits.Column(name="TIME", format="D", array=btjd)
    col_flux = fits.Column(name="FLUX", format=f"{size*size}E", dim=f"({size},{size})", array=flux_arr)
    col_err = fits.Column(name="FLUX_ERR", format=f"{size*size}E", dim=f"({size},{size})", array=err_arr)
    col_qual = fits.Column(name="QUALITY", format="J", array=np.zeros(n_cad, dtype=int))
    hdu_tpf = fits.BinTableHDU.from_columns([col_time, col_flux, col_err, col_qual])
    hdu_tpf.header["EXTNAME"] = "LIGHTCURVE"
    hdu_tpf.header["BJDREFI"] = bjdrefi
    hdu_tpf.header["TIMESYS"] = timesys

    hdu_wcs = fits.ImageHDU(data=np.zeros((size, size)))
    hdu_wcs.header["EXTNAME"] = "WCS"
    hdu_wcs.header["CTYPE1"] = "RA---TAN"
    hdu_wcs.header["CTYPE2"] = "DEC--TAN"
    hdu_wcs.header["CRVAL1"] = 24.174
    hdu_wcs.header["CRVAL2"] = -64.876
    hdu_wcs.header["CRPIX1"] = float(size // 2 + 1)
    hdu_wcs.header["CRPIX2"] = float(size // 2 + 1)
    hdu_wcs.header["CDELT1"] = -0.0002778
    hdu_wcs.header["CDELT2"] = 0.0002778

    hdul = fits.HDUList([hdu_primary, hdu_tpf, hdu_wcs])
    fpath = tmp_path / f"test_tesscut_s{sector}.fits"
    hdul.writeto(fpath, overwrite=True)
    return fpath


def test_extract_tesscut_lightcurve_clean_transit(tmp_path):
    fpath = _create_synthetic_tesscut_fits(tmp_path, sector=96, n_cad=60, size=15, inject_transit=True)
    target = {"ra_deg": 24.174, "dec_deg": -64.876}
    res_obj, meta = tesscut.extract_tesscut_lightcurve(fpath, target, 96, provenance={"product_id": "test-prod", "sha256": "abc"})

    assert res_obj.pipeline == "TESScut-FFI"
    assert meta["SECTOR"] == 96
    assert meta["product_id"] == "test-prod"
    assert "SAP_FLUX" in res_obj.col
    assert "PDCSAP_FLUX" in res_obj.col
    assert "SAP_BKG" in res_obj.col
    assert "PDCSAP_FLUX_ERR" in res_obj.col
    assert abs(meta["cadence_s"] - 1800.0) < 1.0


def test_extract_tesscut_lightcurve_rejections(tmp_path):
    fpath = _create_synthetic_tesscut_fits(tmp_path, sector=96)
    with fits.open(fpath, mode="update") as hdul:
        hdul[0].header["TELESCOP"] = "KEPLER"
        hdul.flush()
    with pytest.raises(ValueError, match="Unexpected TELESCOP"):
        tesscut.extract_tesscut_lightcurve(fpath, {"ra_deg": 24.174, "dec_deg": -64.876}, 96)

    fpath = _create_synthetic_tesscut_fits(tmp_path, sector=96)
    with pytest.raises(ValueError, match="Sector mismatch"):
        tesscut.extract_tesscut_lightcurve(fpath, {"ra_deg": 24.174, "dec_deg": -64.876}, 97)

    fpath_short = _create_synthetic_tesscut_fits(tmp_path, sector=96, n_cad=20)
    with pytest.raises(ValueError, match="Insufficient good cadences"):
        tesscut.extract_tesscut_lightcurve(fpath_short, {"ra_deg": 24.174, "dec_deg": -64.876}, 96)

    fpath = _create_synthetic_tesscut_fits(tmp_path, sector=96, size=11)
    with pytest.raises(ValueError, match="outside cutout bounds"):
        tesscut.extract_tesscut_lightcurve(fpath, {"ra_deg": 30.0, "dec_deg": 0.0}, 96)

    # CHECK-01/02 caveat: None CAMERA/CCD and malformed WCS raise clean ValueError
    with fits.open(fpath, mode="update") as hdul:
        hdul[0].header["CAMERA"] = None
        hdul.flush()
    with pytest.raises(ValueError, match="Invalid CAMERA/CCD"):
        tesscut.extract_tesscut_lightcurve(fpath, {"ra_deg": 24.174, "dec_deg": -64.876}, 96)

    fpath_wcs = _create_synthetic_tesscut_fits(tmp_path, sector=96, size=11)
    with fits.open(fpath_wcs, mode="update") as hdul:
        hdul[2].header["CTYPE1"] = "INVALID"
        hdul[2].header["CTYPE2"] = "INVALID"
        hdul.flush()
    with pytest.raises(ValueError, match="Invalid TESScut WCS header"):
        tesscut.extract_tesscut_lightcurve(fpath_wcs, {"ra_deg": 24.174, "dec_deg": -64.876}, 96)


def test_extract_tesscut_lightcurve_masks_single_nan_in_aperture(tmp_path):
    fpath = _create_synthetic_tesscut_fits(tmp_path, sector=96, n_cad=60, size=11, inject_transit=False)
    with fits.open(fpath, mode="update") as hdul:
        flux = hdul[1].data["FLUX"].copy()
        flux[10, 5, 5] = np.nan
        hdul[1].data["FLUX"] = flux
        hdul.flush()

    res_obj, _meta = tesscut.extract_tesscut_lightcurve(fpath, {"ra_deg": 24.174, "dec_deg": -64.876}, 96)
    assert bool(res_obj.ok[10]) is False
    assert np.isnan(res_obj.col["SAP_FLUX"][10])
    assert np.all(res_obj.ok[:10]) and np.all(res_obj.ok[11:])


def test_external_ztf_and_asassn_null_depth_and_http_error_no_retry(tmp_path, monkeypatch):
    import time
    import urllib.error

    # CHECK-14: depth_ppm=None and event=None do not raise TypeError/AttributeError
    ztf_csv = "hjd,mag,magerr,catflags\n2460000.0,15.0,0.01,0\n"
    for evt in ({"depth_ppm": None}, None):
        res_z = external.query_ztf_lightcurve(
            10.0, 20.0, evt, tmp_path / f"z_{id(evt)}", tmag=15.0,
            opener=lambda u: io.BytesIO(ztf_csv.encode("utf-8")),
        )
        assert res_z["state"] == "passed"
        assert res_z["meaningful_precision"] is False

        res_a = external.query_asassn_check(
            10.0, 20.0, 12.0, evt, vizier_querier=lambda *a, **kw: [],
        )
        assert res_a["state"] == "passed"
        assert res_a["meaningful_precision"] is False

    # CHECK-15: HTTP 404/400 fails on attempt 1 without sleeping or retrying
    attempts = []
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    def http_404_opener(url):
        attempts.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    res_404 = external.query_ztf_lightcurve(
        10.0, 20.0, {"depth_ppm": 5000.0}, tmp_path / "http404", tmag=15.0, opener=http_404_opener,
    )
    assert res_404["state"] == "inconclusive"
    assert "HTTPError" in res_404["error"]
    assert len(attempts) == 1
    assert sleeps == []


def test_exoclock_retry_on_timeout_and_http_error_no_retry(tmp_path, monkeypatch):
    import time
    import urllib.error

    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    attempts = []

    def flaky_exoclock_opener(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise TimeoutError("timed out")
        return io.BytesIO(json.dumps({
            "TOI-2648.01": {
                "name": "TOI-2648.01",
                "t0_bjd_tdb": 2458356.866,
                "t0_unc": 0.001,
                "period_days": 4.77669,
                "period_unc": 0.001,
                "total_observations": 15,
            }
        }).encode("utf-8"))

    res = external.query_exoclock("TOI-2648.01", tmp_path / "retry_ok", opener=flaky_exoclock_opener)
    assert res["state"] == "passed"
    assert res["matched"] is True
    assert len(attempts) == 2
    assert sleeps == [2.0]

    sleeps.clear()
    http_attempts = []

    def http_404_opener(url):
        http_attempts.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    res_err = external.query_exoclock("TOI-2648.01", tmp_path / "http_err", opener=http_404_opener)
    assert res_err["state"] == "inconclusive"
    assert "HTTPError" in res_err["error"]
    assert len(http_attempts) == 1
    assert sleeps == []


def test_exofop_retry_on_json_decode_error_and_http_error_no_retry(tmp_path, monkeypatch):
    import time
    import urllib.error

    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    attempts = []
    valid_payload = {
        "basic_info": {"tic_id": "231833236"},
        "coordinates": {},
        "tois": [],
        "planet_parameters": [
            {"prov": "toi", "prov_title": "TOIs (TESS Project)"},
            {"name": "TIC 231833236.01", "epoch": "2460157.43", "epoch_e": "0.001", "per": "4.773", "per_e": "0.0004", "dep_p": "11156.0", "dur": "1.7"},
        ],
        "time_series": [],
        "files": [],
    }

    def flaky_exofop_opener(url):
        attempts.append(url)
        if len(attempts) == 1:
            return io.BytesIO(b"")
        return io.BytesIO(json.dumps(valid_payload).encode("utf-8"))

    res = external.query_exofop_target(231833236, tmp_path / "exofop_retry", opener=flaky_exofop_opener)
    assert res["state"] == "passed"
    assert len(res["data"]["planet_parameters"]) == 1
    assert len(attempts) == 2
    assert sleeps == [2.0]

    sleeps.clear()
    http_attempts = []

    def http_403_opener(url):
        http_attempts.append(url)
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    res_err = external.query_exofop_target(231833236, tmp_path / "exofop_http", opener=http_403_opener)
    assert res_err["state"] == "inconclusive"
    assert "HTTPError" in res_err["error"]
    assert len(http_attempts) == 1
    assert sleeps == []


def test_ztf_per_filter_scatter_ppm_avoids_multiband_color_offset(tmp_path):
    rows_lines = ["hjd,mag,magerr,catflags,filtercode"]
    for i in range(15):
        rows_lines.append(f"{2459000.0 + i * 0.1},13.4,0.01,0,zg")
    for i in range(15):
        rows_lines.append(f"{2459002.0 + i * 0.1},13.0,0.01,0,zr")
    ztf_csv = "\n".join(rows_lines).encode("utf-8")

    res = external.query_ztf_lightcurve(
        24.17, 45.0, {"depth_ppm": 5000.0}, tmp_path / "ztf_multiband",
        tmag=13.2, opener=lambda u: io.BytesIO(ztf_csv),
    )
    assert res["state"] == "passed"
    assert res["n_obs"] == 30
    assert res["scatter_ppm"] == pytest.approx(0.0, abs=1e-6)
    assert res["meaningful_precision"] is True


def test_triage_capabilities_external_archives_v3():
    from cygnus import t2_triage

    target = {
        "tic": 102,
        "slug": "toi-102-01",
        "identity_slugs": ["toi-102-01"],
        "best_event": {"label": "E1", "depth_ppm": 5000, "closure": None, "period_eligible": True},
        "follow_held_out": True,
        "used_sectors": [1],
        "held_out_products": [],
        "inputs": {"v": "1"},
    }
    opts = t2_triage.Options(exhaustive=True, use_hlsp=True, use_tesscut=True, use_external_archives=True)
    cap = t2_triage._triage_capabilities(target, opts)
    assert cap["external_archives"] == 4
    assert cap["archival_ceiling"] == 1


@pytest.mark.parametrize("status_code", [429, 503])
def test_external_transient_http_errors_retry_once(tmp_path, monkeypatch, status_code):
    import time
    import urllib.error

    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    # ExoFOP
    exofop_attempts = []
    valid_exofop = {
        "basic_info": {"tic_id": "231833236"}, "coordinates": {}, "tois": [],
        "planet_parameters": [], "time_series": [], "files": [],
    }

    def exofop_opener(url):
        exofop_attempts.append(url)
        if len(exofop_attempts) == 1:
            raise urllib.error.HTTPError(url, status_code, "Transient", {}, None)
        return io.BytesIO(json.dumps(valid_exofop).encode("utf-8"))

    res_fop = external.query_exofop_target(231833236, tmp_path / f"fop_{status_code}", opener=exofop_opener)
    assert res_fop["state"] == "passed"
    assert len(exofop_attempts) == 2
    assert sleeps == [2.0]

    # ExoClock
    sleeps.clear()
    exoclock_attempts = []

    def exoclock_opener(url):
        exoclock_attempts.append(url)
        if len(exoclock_attempts) == 1:
            raise urllib.error.HTTPError(url, status_code, "Transient", {}, None)
        return io.BytesIO(json.dumps({"TOI-2648.01": {"name": "TOI-2648.01"}}).encode("utf-8"))

    res_clk = external.query_exoclock("TOI-2648.01", tmp_path / f"clk_{status_code}", opener=exoclock_opener)
    assert res_clk["state"] == "passed"
    assert len(exoclock_attempts) == 2
    assert sleeps == [2.0]

    # ZTF
    sleeps.clear()
    ztf_attempts = []

    def ztf_opener(url):
        ztf_attempts.append(url)
        if len(ztf_attempts) == 1:
            raise urllib.error.HTTPError(url, status_code, "Transient", {}, None)
        return io.BytesIO(b"hjd,mag,magerr,catflags\n2460000.0,15.0,0.01,0\n")

    res_ztf = external.query_ztf_lightcurve(
        10.0, 20.0, {"depth_ppm": 5000.0}, tmp_path / f"ztf_{status_code}", tmag=15.0, opener=ztf_opener,
    )
    assert res_ztf["state"] == "passed"
    assert len(ztf_attempts) == 2
    assert sleeps == [3.0]


@pytest.mark.parametrize("status_code", [400, 404])
def test_external_non_transient_http_errors_fail_without_retry(tmp_path, monkeypatch, status_code):
    import time
    import urllib.error

    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    for label, fn in (
        ("fop", lambda op: external.query_exofop_target(231833236, tmp_path / f"fop_{status_code}", opener=op)),
        ("clk", lambda op: external.query_exoclock("TOI-2648.01", tmp_path / f"clk_{status_code}", opener=op)),
        ("ztf", lambda op: external.query_ztf_lightcurve(
            10.0, 20.0, {"depth_ppm": 5000.0}, tmp_path / f"ztf_{status_code}", tmag=15.0, opener=op,
        )),
    ):
        attempts = []

        def opener(url, _attempts=attempts):
            _attempts.append(url)
            raise urllib.error.HTTPError(url, status_code, "Client Error", {}, None)

        res = fn(opener)
        assert res["state"] == "inconclusive", label
        assert "HTTPError" in res["error"], label
        assert len(attempts) == 1, label
        assert sleeps == [], label


def test_run_external_archive_checks_shares_exoclock_cache_across_targets(tmp_path):
    shared_cache = tmp_path / "shared_external"
    exoclock_calls = []

    exoclock_payload = json.dumps({
        "TOI-2648b": {"t0_bjd_tdb": 2459000.1, "period_days": 4.7767, "name": "TOI-2648b"},
        "TOI-2627b": {"t0_bjd_tdb": 2459100.2, "period_days": 1.0643, "name": "TOI-2627b"},
    }).encode("utf-8")

    def fake_opener(url):
        if "exoclock.space" in url:
            exoclock_calls.append(url)
            return io.BytesIO(exoclock_payload)
        if "exofop.ipac.caltech.edu" in url:
            return io.BytesIO(json.dumps({"basic_info": {}, "planet_parameters": []}).encode("utf-8"))
        return io.BytesIO(b"mjd,mag,magerr,filtercode,catflags\n")

    t1 = {"name": "TOI-2648.01", "tic": 231833236, "ra_deg": 100.0, "dec_deg": -45.0, "tmag": 11.0}
    t2 = {"name": "TOI-2627.01", "tic": 262829328, "ra_deg": 110.0, "dec_deg": -45.0, "tmag": 11.5}
    ev = {"mid_bjd": 2459000.1, "duration_h": 2.0, "depth_ppm": 5000.0}

    r1 = external.run_external_archive_checks(
        t1, ev, tmp_path / "target_1", opener=fake_opener, vizier_querier=lambda *a, **k: [],
        shared_cache_dir=shared_cache,
    )
    r2 = external.run_external_archive_checks(
        t2, ev, tmp_path / "target_2", opener=fake_opener, vizier_querier=lambda *a, **k: [],
        shared_cache_dir=shared_cache,
    )

    assert len(exoclock_calls) == 1
    assert r1["exoclock"]["cached"] is False
    assert r2["exoclock"]["cached"] is True
    assert (shared_cache / "exoclock_planets.json").is_file()
    assert not (tmp_path / "target_1" / "exoclock_planets.json").exists()
    assert not (tmp_path / "target_2" / "exoclock_planets.json").exists()


def test_run_t2_triage_pins_single_threaded_blas_env_by_default():
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items()
           if k not in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")}
    env["PYTHONPATH"] = f"{root / 'src'}:{root}"
    proc = subprocess.run(
        [sys.executable, "-c",
         "import os, tools.run_t2_triage; "
         "print(*(os.environ.get(k) for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS')))"],
        cwd=root, env=env, check=True, capture_output=True, text=True,
    )
    assert proc.stdout.strip() == "1 1 1 1"


def test_exofop_imaging_contrast_bounds_companions_beyond_its_separation():
    from cygnus import triage_external as ext

    assert ext.parse_contrast('delta 5.07 mag @ 0.5"') == (5.07, 0.5)
    assert ext.parse_contrast("no contrast") == (None, None)
    rows = ext._imaging_rows([{"itel": "Gemini (8 m)", "iinst": "Zorro", "itype": "Speckle",
                               "icont": 'delta 5.07 mag @ 0.5"', "idate": "2022-10-07"}, "bad"])
    assert rows[0]["delta_mag"] == 5.07 and len(rows) == 1
    # 10,697 ppm needs delta 4.93 mag; 5.07 mag at 0.5 arcsec excludes wider companions.
    assert ext.imaging_companion_limit(rows, 10_697)["state"] == "passed"
    assert ext.imaging_companion_limit(rows, 2_000)["state"] == "inconclusive"
    assert ext.imaging_companion_limit([], 10_697)["state"] == "not_tested"
    series = ext._time_series_rows([{"tstoi": "TOI 2648.01", "tstel": "CDK20 (0.51 m)", "tsdate": "2023-09-27",
                                     "tsdur": "291", "tstcov": "Full"}])
    assert series == [{"toi": "TOI 2648.01", "telescope": "CDK20 (0.51 m)", "filter": None, "date": "2023-09-27",
                       "coverage": "Full", "duration_min": 291.0, "aperture_arcsec": None, "group": None,
                       "notes": None}]
