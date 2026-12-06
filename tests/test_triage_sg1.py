"""ExoFOP SG1 ground photometry: parsing, mid-time fits, ephemeris refits and the repeat test."""

from __future__ import annotations

import io
import json

import numpy as np

from cygnus import triage_sg1 as sg1

DUR_H = 2.0
DUR = DUR_H / 24
DEPTH = 0.008


def _night(tc, *, start=None, hours=5.0, depth=DEPTH, noise=0.0015, seed=1, airmass_slope=0.0):
    rng = np.random.default_rng(seed)
    start = tc - 0.1 if start is None else start
    t = np.arange(start, start + hours / 24, 1.5 / 1440)
    airmass = 1.0 + 0.6 * ((t - t.mean()) / (t.max() - t.min())) ** 2
    flux = 1.0 + rng.normal(0, noise, t.size) + airmass_slope * (airmass - airmass.mean())
    flux[np.abs(t - tc) <= DUR / 2] -= depth
    return t, flux, np.full(t.size, noise), airmass


def _aij_text(t, flux, err, airmass):
    head = "\tLabel\tBJD_TDB\trel_flux_T1\trel_flux_err_T1\tAIRMASS\tFWHM_T1\tSky/Pixel_T1"
    rows = [f"{i}\tx\t{a:.7f}\t{b:.7f}\t{c:.7f}\t{d:.5f}\t{3 + 0.01 * i:.3f}\t{100 + i % 7}"
            for i, (a, b, c, d) in enumerate(zip(t, flux, err, airmass), 1)]
    return "\n".join([head, *rows])


def test_parse_aij_and_commented_tables_and_refuse_relative_times():
    t, f, e, am = _night(2459500.7)
    parsed = sg1.parse_measurements(_aij_text(t, f * 3.0, e * 3.0, am))
    assert parsed["state"] == "passed" and parsed["format"] == "AstroImageJ measurements"
    assert parsed["time_scale"] == "BJD_TDB" and abs(np.median(parsed["flux"]) - 1) < 1e-9
    assert set(parsed["regressors"]) == {"airmass", "fwhm", "sky"}

    text = "# BJD Flux, error, FWHM(pix), sky(el), airmass, Texp\n" + "\n".join(
        f"{a:.7f} {b:.7f} {c:.7f} 2.5 2500 {d:.5f} 75" for a, b, c, d in zip(t, f, e, am))
    commented = sg1.parse_measurements(text)
    assert commented["state"] == "passed" and commented["time_scale"] == "BJD (scale unstated)"
    assert commented["n_points"] == t.size

    relative = "# BJD Flux error\n" + "\n".join(f"{a - 2459500:.5f} 1.0 0.001" for a in t)
    assert sg1.parse_measurements(relative)["state"] == "not_tested"


def test_measurement_files_keep_only_measurement_tables():
    files = [
        {"ftype": "Light_Curve", "fname": "x_measurements.txt", "fdesc": "AIJ measurements table", "fid": "1",
         "fext": "txt", "ftoi": "TOI 1.01"},
        {"ftype": "Light_Curve", "fname": "x_measurements_NEB-table.txt", "fdesc": "NEB table", "fid": "2", "fext": "txt"},
        {"ftype": "Light_Curve", "fname": "x_measurements.apertures", "fdesc": "AIJ apertures", "fid": "3",
         "fext": "apertures"},
        {"ftype": "Light_Curve", "fname": "x_lightcurve.png", "fdesc": "AIJ lightcurve", "fid": "4", "fext": "png"},
        {"ftype": "Light_Curve", "fname": "TIC_1_measurements.dat", "fdesc": "Measurements", "fid": "5", "fext": "dat",
         "ftoi": "TOI 2.01"},
        {"ftype": "Image", "fname": "speckle_sensitivity.dat", "fdesc": "speckle", "fid": "6", "fext": "dat"},
    ]
    assert [row["fid"] for row in sg1.measurement_files(files)] == ["1", "5"]
    assert [row["fid"] for row in sg1.measurement_files(files, toi="TOI 2.01")] == ["5"]


def test_mid_time_recovers_the_transit_and_checks_airmass():
    tc = 2459500.7
    t, f, e, am = _night(tc)
    fit = sg1.mid_time(sg1.parse_measurements(_aij_text(t, f, e, am)), duration_days=DUR)
    assert fit["usable_mid_time"] and fit["airmass_check"]["agrees"]
    assert abs(fit["tc_bjd"] - tc) < 3 * fit["tc_sigma_days"] + 1 / 1440
    assert 0.6 * DEPTH * 1e6 < fit["depth_ppm"] < 1.4 * DEPTH * 1e6

    flat = sg1.mid_time(sg1.parse_measurements(_aij_text(*_night(tc, depth=0.0)[:3], am)), duration_days=DUR)
    assert not flat["usable_mid_time"]


def test_refit_recovers_period_and_flags_inconsistent_times():
    p_true, t0 = 4.776, 2460157.4334
    times = [(t0 - 135 * p_true, 0.002), (t0 - 131 * p_true, 0.004), (t0 + 12 * p_true, 0.003)]
    refit = sg1.refit_ephemeris(t0, 0.0017, 4.7737, 0.0005, times)
    assert refit["state"] == "passed" and abs(refit["period_days"] - p_true) < 5e-5
    event = t0 + 159 * p_true
    match = sg1.assess_event(refit, event_bjd=event + 5 / 1440, event_duration_h=1.7, toi_duration_h=1.7)
    clear = sg1.assess_event(refit, event_bjd=event + 0.4, event_duration_h=1.7, toi_duration_h=1.7)
    assert match["state"] == "match" and clear["state"] == "clear"

    # A discovery box narrower than the transit still matches when its mid-time lies inside the
    # refit transit (TOI-2648.01: 0.89 h box, 1.71 h transit, residual -18.6 min, sigma 6.5 min).
    narrow = sg1.assess_event(refit, event_bjd=event - 18.6 / 1440, event_duration_h=0.89, toi_duration_h=1.71)
    assert narrow["state"] == "match"
    edge = sg1.assess_event(refit, event_bjd=event + 55 / 1440, event_duration_h=0.89, toi_duration_h=1.71)
    assert edge["state"] == "uncertain"

    bad = [(t0 - 135 * p_true, 0.001), (t0 - 131 * p_true + 0.05, 0.001)]
    inconsistent = sg1.refit_ephemeris(t0, 0.0017, 4.7737, 0.0005, bad)
    assert inconsistent["state"] == "inconsistent"
    assert sg1.assess_event(inconsistent, event_bjd=event, event_duration_h=1.7, toi_duration_h=1.7)["state"] == "uncertain"

    assert sg1.refit_ephemeris(t0, 0.0017, 4.7737, 0.0005, times[:1])["state"] == "not_tested"
    assert sg1.refit_ephemeris(t0, 0.5, 4.7737, 0.05, times)["state"] == "inconclusive"   # cycle count ambiguous


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_review_identifies_an_event_on_the_refit_ephemeris(tmp_path):
    p_true, t0 = 4.776, 2460157.4334
    nights = {"11": t0 - 135 * p_true, "12": t0 - 131 * p_true}
    blobs = {}
    for seed, (fid, tc) in enumerate(nights.items(), 3):
        t, f, e, am = _night(tc, seed=seed)
        blobs[fid] = _aij_text(t, f, e, am).encode()
    requested = []

    def opener(url):
        fid = url.rsplit("=", 1)[1]
        requested.append(fid)
        return _Response(blobs[fid])

    files = [{"ftype": "Light_Curve", "fname": f"n{fid}_measurements.txt", "fdesc": "AIJ measurements table",
              "fid": fid, "fext": "txt", "ftoi": "TOI 9.01", "fdate": f"2021-10-{fid}"} for fid in nights]
    receipt = {"state": "passed", "data": {"files": files, "planet_parameters": [
        {"provider": "toi", "toi": "TOI 9.01", "t0_bjd": t0, "epoch_err_days": 0.0017, "period_days": 4.7737,
         "period_err_days": 0.0005, "duration_h": DUR_H}]}}
    event = {"mid_bjd": t0 + 159 * p_true, "duration_h": DUR_H, "depth_ppm": 8000.0}
    out = sg1.review(event=event, exofop_receipt=receipt, cache_dir=tmp_path, opener=opener)
    assert out["state"] == "passed" and sorted(requested) == ["11", "12"]
    assert sg1.event_identity(out)["matches"] == ["TOI 9.01"]
    assert all("series" not in obs for obs in out["observations"])
    json.dumps(out, default=float)   # receipts stay serialisable

    # Cached bytes are reused and verified by SHA-256.
    again = sg1.review(event=dict(event, mid_bjd=event["mid_bjd"] + 0.5), exofop_receipt=receipt,
                       cache_dir=tmp_path, opener=opener)
    assert sorted(requested) == ["11", "12"] and sg1.event_identity(again)["clear"] == ["TOI 9.01"]

    stale = {"state": "passed", "data": {"planet_parameters": []}}
    assert "predates" in sg1.review(event=event, exofop_receipt=stale, cache_dir=tmp_path)["note"]


def test_repeat_test_needs_a_forecast_uncertainty_and_separates_aliases():
    event_bjd = 2459600.0
    true_p, wrong_p = 3.0, 3.5
    tc = event_bjd + 100 * true_p
    t, f, e, am = _night(tc, start=tc - 0.15, hours=7.0)
    obs = [{"fid": "1", "series": sg1.parse_measurements(_aij_text(t, f, e, am))}]
    # The wrong alias predicts a transit inside the same night with nothing there.
    wrong_tc = event_bjd + round((tc - event_bjd) / wrong_p) * wrong_p
    t2, f2, e2, am2 = _night(wrong_tc, start=wrong_tc - 0.15, hours=7.0, depth=0.0, seed=9)
    obs.append({"fid": "2", "series": sg1.parse_measurements(_aij_text(t2, f2, e2, am2))})

    unknown = sg1.repeat_test(obs, event_bjd=event_bjd, event_depth_ppm=8000, duration_days=DUR,
                              aliases=[{"period_days": true_p, "period_err_days": None}])
    assert unknown["aliases"]["3.000000"]["state"] == "not_tested"

    rows = [{"period_days": true_p, "period_err_days": 1e-5}, {"period_days": wrong_p, "period_err_days": 1e-5}]
    out = sg1.repeat_test(obs, event_bjd=event_bjd, event_depth_ppm=8000, duration_days=DUR, aliases=rows)
    assert out["aliases"]["3.000000"]["state"] == "supported"
    assert out["aliases"]["3.500000"]["state"] == "refuted"
    assert out["selected_period_days"] == true_p and out["state"] == "passed"


def test_fetch_file_enforces_the_byte_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(sg1, "FILE_BYTE_CAP", 10)
    out = sg1.fetch_file("7", tmp_path, opener=lambda url: _Response(b"x" * 11))
    assert out["state"] == "inconclusive" and "byte cap" in out["error"]
    assert sg1.fetch_file("../7", tmp_path)["state"] == "not_tested"


def test_same_night_uploads_count_once_in_the_refit():
    fitted = [{"fid": "a", "usable_mid_time": True, "tc_bjd": 2459000.50, "tc_sigma_days": 0.002},
              {"fid": "b", "usable_mid_time": True, "tc_bjd": 2459000.501, "tc_sigma_days": 0.001},
              {"fid": "c", "usable_mid_time": True, "tc_bjd": 2459010.0, "tc_sigma_days": 0.003}]
    times = [(row["tc_bjd"], row["tc_sigma_days"]) for row in fitted]
    kept = sg1._one_per_night(times, fitted)
    assert kept == [(2459000.501, 0.001), (2459010.0, 0.003)]
    assert [row["usable_mid_time"] for row in fitted] == [False, True, True]
