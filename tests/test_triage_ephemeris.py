import io

import pytest

from cygnus import triage_ephemeris as timing


def source(table="toi", **changes):
    row = dict.fromkeys(timing._COLUMNS[table], "0")
    row.update(pl_tranmid="2459000", pl_orbper="5", pl_tranmiderr1="0.001",
               pl_tranmiderr2="-0.001", pl_orbpererr1="0.0001", pl_orbpererr2="-0.0001")
    if table == "toi":
        row.update(tid="52", toi="321.02", pl_trandurh="2")
    else:
        row.update(pl_name="Known b", tic_id="TIC 52", pl_trandur="2",
                   pl_tranmid_systemref="BJD-TDB", pl_tranmid_reflink="paper A", pl_orbper_reflink="paper A")
    return row | changes


def epoch(mid, label="E1"):
    return {"product": "discovery.fits", "label": label, "mid_bjd": mid,
            "depth_ppm": 2000, "duration_h": 2}


def catalog(tois=(), planets=()):
    return {"toi": {"state": "passed", "rows": list(tois)},
            "pscomppars": {"state": "passed", "rows": list(planets)}}


def test_confirmed_planet_and_sibling_ephemerides_compared_to_every_event(monkeypatch):
    records = catalog([source()], [source("pscomppars", pl_tranmid="2459001")])
    monkeypatch.setattr(timing, "query_exact_tic", lambda tic: records)
    report = timing.review({"tic": 52, "name": "TOI-321.02", "events": [
        epoch(2459010), epoch(2459011, "E2"), epoch(2459012.5, "E3")]})
    assert report["state"] == "failed"
    assert [e["state"] for e in report["events"]] == ["failed", "failed", "passed"]
    assert [next(c["source"] for c in e["comparisons"] if c["state"] == "match")
            for e in report["events"][:2]] == ["TOI-321.02", "Known b"]
    assert report["events"][1]["comparisons"][1]["forecast_sigma_bound_days"] == pytest.approx(0.0012)


@pytest.mark.parametrize("change", [
    {"ttv_flag": "1"}, {"pl_tranmid_systemref": "HJD"}, {"pl_orbper_reflink": "other solution"},
    {"pl_orbpererr2": ""}, {"pl_trandurlim": "1"}, {"pl_orbpererr1": "0.1"},
])
def test_uncertain_forecast_cannot_close_or_clear(change):
    result = timing.assess_event(epoch(2459100), catalog(planets=[source("pscomppars", **change)]))
    assert result["state"] == "inconclusive"


def test_shared_phase_offset_is_diagnostic_across_distinct_cycles(monkeypatch):
    monkeypatch.setattr(timing, "query_exact_tic", lambda _: catalog([source()]))
    events = [epoch(2459000 + k * 5 + .36, f"E{k}") for k in range(3)]
    target = {"tic": 52, "name": "TOI-321.02", "events": events}
    report = timing.review(target)
    assert report["state"] == "inconclusive"
    assert [e["cycle"] for e in report["shifted_sequences"][0]["events"]] == [0, 1, 2]
    events[2]["closure"] = "closed_gap_artifact"
    assert timing.review(target)["shifted_sequences"] == []


@pytest.mark.parametrize("bad", [b"<html>unavailable</html>", b"wrong,columns\n", None])
def test_failed_service_is_recorded_without_clearing_prior_art(monkeypatch, bad):
    def fetch(url, timeout):
        if "pscomppars" in url:
            return io.BytesIO((",".join(timing._COLUMNS["pscomppars"]) + "\n").encode())
        if bad is None:
            raise TimeoutError("archive unavailable")
        return io.BytesIO(bad)
    monkeypatch.setattr(timing.throttle, "wait", lambda _: None)
    monkeypatch.setattr(timing, "urlopen", fetch)
    records = timing.query_exact_tic(52)
    assert "tid = 52" in records["toi"]["query"]
    assert "tic_id = 'TIC 52'" in records["pscomppars"]["query"]
    assert records["toi"]["state"] == "inconclusive"
    assert records["pscomppars"]["rows"] == []
    assert timing.assess_event(epoch(2459000), records)["state"] == "inconclusive"
