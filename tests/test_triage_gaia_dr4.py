import io
import math

import numpy as np

from cygnus import triage_gaia_dr4 as dr4

EVENT = 2460500.25      # a TESS-era event, after the DR4 span
DURATION = 0.125        # 3 h
DEPTH = 10_000          # ppm


def _gaia_like(period=10.0, depth=DEPTH, n_visits=1200, noise=1_000, seed=4):
    """Visits of two FOV transits 106.5 min apart across the DR4 span (BJD_TDB)."""
    rng = np.random.default_rng(seed)
    starts = np.sort(rng.uniform(dr4.DR4_START_JD_TCB, dr4.DR4_END_JD_TCB, n_visits))
    times = np.concatenate([starts, starts + 106.5 / 1440])
    phase = (times - EVENT + period / 2) % period - period / 2
    flux = 1 + rng.normal(0, noise * 1e-6, times.size)
    flux[np.abs(phase) <= DURATION / 2] -= depth * 1e-6
    return times, flux * 1e5


ALIASES = [{"period_days": 50.0 / n, "n": n} for n in range(1, 6)]   # 50, 25, 16.7, 12.5, 10 d


def test_sparse_windows_refute_non_harmonics_and_resolve_the_harmonic():
    times, flux = _gaia_like()
    out = dr4.alias_window_test(times, flux, event_bjd=EVENT, duration_days=DURATION, depth_ppm=DEPTH,
                                aliases=ALIASES, t0_sigma_days=1e-5)
    states = {round(row["period_days"], 3): row["state"] for row in out["aliases"]}
    assert states[10.0] == "supported"
    assert states[25.0] == states[16.667] == states[12.5] == "vetoed"
    # 50 d windows all land on true transits; only the 10 d dips outside them retire it.
    assert states[50.0] == "superseded"
    assert out["state"] == "passed" and out["selected_period_days"] == 10.0


def test_flat_star_vetoes_every_alias_and_noise_cannot_select():
    times, flux = _gaia_like(depth=0)
    out = dr4.alias_window_test(times, flux, event_bjd=EVENT, duration_days=DURATION, depth_ppm=DEPTH,
                                aliases=ALIASES, t0_sigma_days=1e-5)
    assert out["state"] == "failed" and out["supported_periods"] == []


def test_imprecise_photometry_is_insensitive_and_timing_error_empties_windows():
    times, flux = _gaia_like(noise=20_000)
    out = dr4.alias_window_test(times, flux, event_bjd=EVENT, duration_days=DURATION, depth_ppm=DEPTH,
                                aliases=ALIASES, t0_sigma_days=1e-5)
    assert {row["state"] for row in out["aliases"]} == {"insensitive"}
    times, flux = _gaia_like()
    out = dr4.alias_window_test(times, flux, event_bjd=EVENT, duration_days=DURATION, depth_ppm=DEPTH,
                                aliases=ALIASES, t0_sigma_days=0.05)
    assert all(row["in_window_points"] == 0 for row in out["aliases"])
    assert out["state"] == "inconclusive"


def test_one_visit_outlier_cannot_support_an_alias():
    times, flux = _gaia_like(depth=0, n_visits=300)
    out = dr4.alias_window_test(times, flux, event_bjd=EVENT, duration_days=DURATION, depth_ppm=DEPTH,
                                aliases=[{"period_days": 10.0, "n": 5}], t0_sigma_days=1e-5)
    assert out["aliases"][0]["state"] in {"vetoed", "uncovered"}


def test_tcb_to_tdb_matches_iau_rate():
    jd = 2458000.5
    shift_s = (jd - dr4.tcb_to_tdb_jd(jd)) * 86400
    assert math.isclose(shift_s, 1.550519768e-8 * (jd - 2443144.5003725) * 86400 + 6.55e-5, abs_tol=1e-4)
    assert 15 < shift_s < 25
    assert math.isclose(dr4.gaia_time_to_bjd_tdb(1000.0), dr4.tcb_to_tdb_jd(2456197.5))


class _Table(dict):
    @property
    def colnames(self):
        return list(self)


def test_epoch_table_reader_converts_time_and_drops_rejected_points():
    table = _Table(g_transit_time=[1000.0, 1001.0, 1002.0], g_transit_flux=[10.0, -1.0, 12.0],
                   rejected_by_photometry=[False, False, True])
    series = dr4.epoch_series_from_table(table)
    assert series["flux"] == [10.0] and series["rejected"] == 1
    assert series["time_bjd_tdb"][0] == dr4.gaia_time_to_bjd_tdb(1000.0)
    try:
        dr4.epoch_series_from_table(_Table(time=[1.0], flux=[1.0]))
    except ValueError as exc:
        assert "Unrecognised" in str(exc)
    else:
        raise AssertionError("unknown columns must fail closed")


def test_fetch_wraps_loader_failures_as_retryable():
    def failing(_):
        raise OSError("503")
    out = dr4.fetch_epoch_photometry("123", loader=failing)
    assert out["state"] == "inconclusive" and out["retryable"]
    dr4.reset_breaker()
    ok = dr4.fetch_epoch_photometry("123", loader=lambda _: {"x.xml": [_Table(
        g_transit_time=[1000.0, 1000.1], g_transit_flux=[1.0, 1.0])]})
    assert ok["state"] == "passed" and ok["n_points"] == 2 and ok["n_visits"] == 1


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_identity_requires_one_probable_match_and_falls_back_to_mirror(monkeypatch):
    monkeypatch.setattr(dr4, "throttle", lambda endpoint: None)
    calls = []

    def opener(url, timeout):
        calls.append(url)
        if "gea.esac" in url:
            raise OSError("503")
        return _Response(b"source_id,dr3_source_id,angular_distance,magnitude_difference,probable_match\n"
                         b"11,7,0.006,0.01,true\n12,7,900,3.2,false\n")
    out = dr4.dr4_identity(7, opener=opener)
    assert out["state"] == "passed" and out["dr4_source_id"] == "11" and len(calls) == 2
    assert dr4.dr4_identity("x", opener=opener)["state"] == "not_tested"


def test_alias_rows_follow_the_event_and_verdicts():
    doc = {"candidates": [{"product": "p", "event_bjd": EVENT, "aliases": [
        {"n": 1, "period_days": 50.0, "verdict": "allowed"}, {"n": 2, "period_days": 25.0, "verdict": "excluded"}]},
        {"product": "q", "event_bjd": EVENT, "aliases": [{"n": 1, "period_days": 9.0, "verdict": "allowed"}]}]}
    assert dr4.alias_rows_for_event(doc, "p", EVENT, DURATION) == [{"period_days": 50.0, "n": 1}]


def test_stalled_datalink_request_is_retryable_after_the_timeout():
    import threading

    release = threading.Event()
    try:
        result = dr4.fetch_epoch_photometry("4711001746964486528", loader=lambda sid: release.wait(5), timeout=0.05)
    finally:
        release.set()
    assert result["state"] == "inconclusive" and result["retryable"] is True
    assert "TimeoutError" in result["error"]


def test_datalink_breaker_skips_later_targets_and_ignores_malformed_tables():
    calls = []

    def down(_):
        calls.append(1)
        raise OSError("Empty reply from server")
    first = dr4.fetch_epoch_photometry("123", loader=down)
    second = dr4.fetch_epoch_photometry("456", loader=down)
    assert first["state"] == second["state"] == "inconclusive" and second["retryable"]
    assert len(calls) == 1 and "skipped" in second["note"] and dr4.breaker_state()["open"]
    dr4.reset_breaker()
    malformed = dr4.fetch_epoch_photometry("123", loader=lambda _: {"x": [_Table(time=[1.0], flux=[1.0])]})
    assert malformed["state"] == "inconclusive" and not dr4.breaker_state()["open"]


def test_bulk_region_names_are_nested_healpix_prefixes():
    assert dr4._region_range("000") == (0, 4 ** 10)
    lo, hi = dr4._region_range("B333")
    assert hi == 12 * 4 ** 12 and lo == hi - 4 ** 9
    pixel = 4711001746964486528 // 2 ** 35          # TOI-2648.01's DR4 source
    lo, hi = dr4._region_range("8023")
    assert lo <= pixel < hi


def test_datalink_failure_falls_back_to_bulk_files_and_keeps_both_receipts():
    def down(_):
        raise OSError("503 upstream connect error")

    times = [1700.5, 1700.6, 2000.1, 2400.2]
    bulk = lambda sid: ({"bulk": [{"source_id": [int(sid)] * 4, "g_obs_time": times,
                                   "g_flux": [100.0, 101.0, 99.0, 100.5], "g_flux_error": [0.1] * 4}]},
                        "data/region=8023/sector_001/EpochPhotometry_8023_001_001.parquet")
    out = dr4.fetch_epoch_photometry("4711001746964486528", loader=down, bulk=bulk)
    assert out["state"] == "passed" and out["n_points"] == 4
    assert out["bulk_file"].endswith("EpochPhotometry_8023_001_001.parquet")
    assert "503" in out["datalink"]["error"] and out["time_column"] == "g_obs_time"

    # With the breaker open the bulk route still runs; a bulk failure stays retryable with both errors.
    gone = lambda sid: (_ for _ in ()).throw(OSError("CDN timeout"))
    skipped = dr4.fetch_epoch_photometry("456", loader=down, bulk=gone)
    assert skipped["state"] == "inconclusive" and skipped["retryable"] and "CDN timeout" in skipped["bulk"]["error"]


def test_range_file_reads_exact_byte_ranges_and_enforces_the_cap():
    blob = bytes(range(256)) * 4
    seen = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(request, timeout=None):
        a, b = map(int, request.headers["Range"].split("=")[1].split("-"))
        seen.append((a, b))
        return _Resp(blob[a:b + 1])

    f = dr4._RangeFile("https://x/y.parquet", len(blob), opener=opener, cap=600)
    f.seek(-8, io.SEEK_END)
    assert f.read(8) == blob[-8:] and seen == [(len(blob) - 8, len(blob) - 1)]
    f.seek(10)
    assert f.read(5) == blob[10:15]
    try:
        f.read(700)
    except ValueError as exc:
        assert "cap" in str(exc)
    else:
        raise AssertionError("cap not enforced")


def test_datalink_request_uses_the_standard_data_model_and_reads_zipped_votables(monkeypatch):
    import urllib.parse
    import urllib.request
    import zipfile

    from astropy.io.votable import from_table
    from astropy.table import Table

    table = Table({"source_id": [7, 7], "g_obs_time": [2000.0, 2001.0], "g_flux": [1.0e5, 1.01e5]})
    votable = io.BytesIO()
    from_table(table).to_xml(votable)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("EPOCH_PHOTOMETRY_Gaia_DR4_7.xml", votable.getvalue())
    sent = {}

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout):
        sent.update(urllib.parse.parse_qs(request.data.decode()))
        return Reply(archive.getvalue())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    loaded = dr4._http_loader(7)
    assert sent["DATA_STRUCTURE"] == ["DATAMODEL_STANDARD"]
    assert sent["RELEASE"] == ["Gaia DR4"] and sent["ID"] == ["7"]
    assert list(loaded["http"][0].array["g_flux"]) == [1.0e5, 1.01e5]
