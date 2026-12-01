import pytest
import requests

from cygnus import catalogue
from cygnus.candidate_record import CandidateRecord
from cygnus.priorart import SERVICES_BY_DOMAIN, apply_gate, catalogue_audit, check_skybot


def _record(cid="CYG-CAND-2026-003"):
    return CandidateRecord(
        candidate_id=cid,
        provenance={"coordinates_icrs": "14:39:01 -80:31:00 (epoch not yet propagated)"},
    )


def test_offline_gate_records_not_tested_never_passed(ledger_factory):
    led = ledger_factory()
    rec = _record()
    results = apply_gate(rec, domain="planetary", ledger=led)
    assert results  # services were enumerated
    assert all(res.startswith("not_tested") for res in results.values())
    rows = led.prior_art_for(rec.candidate_id)
    assert len(rows) == len(results)


def test_domain_service_lists_cover_planetary_and_solar_system():
    assert "NASA_Exoplanet_Archive" in SERVICES_BY_DOMAIN["planetary"]
    assert {"MPC", "SkyBoT", "NEOCP"} <= set(SERVICES_BY_DOMAIN["solar_system"])


def test_skybot_requires_epoch_inputs():
    out = check_skybot(None, None, None)
    assert out.startswith("not_tested (SkyBoT requires ra/dec/epoch inputs)")


def test_gate_never_fabricates_matches_offline(ledger_factory):
    led = ledger_factory()
    rec = _record("CYG-CAND-2026-004")
    results = apply_gate(rec, domain="solar_system", ledger=led, allow_network=False)
    assert "match" not in str(results).lower().replace("not_tested (offline", "")
    rows = led.prior_art_for(rec.candidate_id)
    assert rows and all(r["result"].startswith("not_tested") for r in rows)


SIMBAD_CSV = "main_id,otype,ra,dec\nTest,Star,120,-20\n"
VSX_HEADER = "Name\tType\tPeriod\tRAJ2000\tDEJ2000\n"
VSX_UNITS = " \t \td\tdeg\tdeg\n"
VSX_SEPARATOR = "--\t--\t--\t--\t--\n"
VSX_TSV = ("#Table\tB_vsx_vsx:\n#Title: Variable Star indeX, Version 2026-10-18\n"
           + VSX_HEADER + VSX_UNITS + VSX_SEPARATOR + "Test\tEA\t2\t120\t-20\n")


def response(status, body=""):
    reply = requests.Response()
    reply.status_code = status
    reply._content = body.encode()
    return reply


@pytest.mark.parametrize("failure", [response(404), requests.ConnectTimeout("ambiguous transport failure")])
def test_simbad_uses_working_mirror_and_records_failure(monkeypatch, failure):
    monkeypatch.delenv("CYGNUS_MIRROR_FIRST", raising=False)
    monkeypatch.delenv("CYGNUS_SIMBAD_TAP_URLS", raising=False)
    attempts = []

    def post(url, *, data, timeout, headers):
        attempts.append((url, data))
        assert timeout == (3.0, 10.0) and headers["User-Agent"] == "cygnus-catalogue/0.1"
        if len(attempts) == 1:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return response(200, SIMBAD_CSV)

    monkeypatch.setattr(requests, "post", post)
    entry = catalogue_audit(120, -20, services=["SIMBAD"])["SIMBAD"]
    assert entry["state"] == "done" and entry["matches"] == ["Test (Star)"]
    assert [url for url, _ in attempts] == list(catalogue.SIMBAD_TAP[:2])
    assert attempts[0][1] == attempts[1][1]
    first, served = entry["attempts"]
    assert first["error"] == ("HTTP 404" if isinstance(failure, requests.Response) else "ConnectTimeout")
    assert first["http_status"] == (404 if isinstance(failure, requests.Response) else None)
    assert first["retrieved_utc"].endswith("Z") and served["retrieved_utc"] == entry["retrieved_utc"]
    assert served["endpoint"] == entry["endpoint"] and served["http_status"] == 200


@pytest.mark.parametrize("body", ['{"error": "overloaded"}', '[]', "Service temporarily unavailable"],
                         ids=["json-object", "json-array", "plain-text"])
def test_tap_error_body_without_expected_columns_fails_over(monkeypatch, body):
    primary, mirror = "https://one.invalid/tap/sync", "https://two.invalid/tap/sync"
    monkeypatch.setenv("CYGNUS_VIZIER_TAP_URLS", f"{primary},{mirror}")

    def post(url, **kwargs):
        return response(200, {primary: body, mirror: "RAJ2000,DEJ2000\n120,-20\n"}[url])

    rows, receipt = catalogue.request_catalogue("vizier", 'SELECT * FROM "B/vsx/vsx"', columns=(), post=post)

    assert rows == [{"RAJ2000": "120", "DEJ2000": "-20"}]
    first, second = receipt["attempts"]
    assert [(a["endpoint"], a["http_status"]) for a in (first, second)] == [(primary, 200), (mirror, 200)]
    assert first["error"] and receipt["endpoint"] == mirror


def test_vsx_primary_timeout_and_harvard_error_fall_back_to_idia(monkeypatch):
    monkeypatch.delenv("CYGNUS_MIRROR_FIRST", raising=False)
    monkeypatch.delenv("CYGNUS_VIZIER_TAP_URLS", raising=False)
    monkeypatch.delenv("CYGNUS_VIZIER_ASU_URLS", raising=False)

    def post(url, **kwargs):
        assert url == catalogue.VIZIER_TAP[0]
        raise requests.ConnectTimeout()

    def get(url, *, params, **kwargs):
        assert params["-source"] == "B/vsx/vsx" and params["-c"] == "120.0000000-20.0000000"
        return response(503) if url == catalogue.VIZIER_ASU[0] else response(200, VSX_TSV)

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", get)
    entry = catalogue_audit(120, -20, services=["VSX"])["VSX"]
    assert entry["state"] == "done"
    assert entry["endpoint"] == catalogue.VIZIER_ASU[1]
    assert entry["matches"] == ["Test (type EA, P 2 d)"]
    assert entry["release"] == "Variable Star indeX, Version 2026-10-18"
    assert [a["http_status"] for a in entry["attempts"]] == [None, 503, 200]


@pytest.mark.parametrize("suffix", [
    "", VSX_UNITS, VSX_SEPARATOR,
    VSX_UNITS + "--\t--\t\t--\t--\n" + "Test\tEA\t2\t120\t-20\n",
    VSX_UNITS + "Test\tEA\t2\t120\t-20\n",
], ids=["header-only", "header-and-units", "header-and-separator", "partial-separator", "missing-separator"])
def test_incomplete_vsx_asu_response_fails_over(monkeypatch, suffix):
    tap = "https://tap.invalid/tap/sync"
    primary, mirror = "https://one.invalid/viz-bin/asu-tsv", "https://two.invalid/viz-bin/asu-tsv"
    monkeypatch.setenv("CYGNUS_VIZIER_TAP_URLS", tap)
    monkeypatch.setenv("CYGNUS_VIZIER_ASU_URLS", f"{primary},{mirror}")
    monkeypatch.setattr(requests, "post", lambda *a, **kw: response(404))

    def get(url, **kwargs):
        return response(200, {primary: VSX_HEADER + suffix, mirror: VSX_TSV}[url])

    monkeypatch.setattr(requests, "get", get)
    entry = catalogue_audit(120, -20, services=["VSX"])["VSX"]

    assert entry["state"] == "done" and entry["endpoint"] == mirror
    assert entry["matches"] == ["Test (type EA, P 2 d)"]
    assert [(a["endpoint"], a["http_status"]) for a in entry["attempts"]] == [(tap, 404), (primary, 200), (mirror, 200)]
    assert entry["attempts"][1]["error"]


def test_explicit_tap_urls_take_precedence_and_normalize_to_sync(monkeypatch):
    monkeypatch.setenv("CYGNUS_SIMBAD_TAP_URLS", " https://one.invalid/tap/, https://two.invalid/tap/sync ")
    monkeypatch.setenv("CYGNUS_MIRROR_FIRST", "1")
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        return response(404) if len(calls) == 1 else response(200, SIMBAD_CSV)

    monkeypatch.setattr(requests, "post", post)
    audit = catalogue_audit(120, -20, services=["SIMBAD"])["SIMBAD"]
    assert calls == ["https://one.invalid/tap/sync", "https://two.invalid/tap/sync"]
    assert audit["state"] == "done" and audit["endpoint"] == calls[-1]


def test_sync_get_when_post_is_unsupported(monkeypatch):
    monkeypatch.setenv("CYGNUS_SIMBAD_TAP_URLS", "https://one.invalid/tap")
    monkeypatch.setattr(requests, "post", lambda *a, **kw: response(405))

    def get(url, *, params, **kwargs):
        assert params["REQUEST"] == "doQuery" and "FROM basic" in params["QUERY"]
        return response(200, SIMBAD_CSV)

    monkeypatch.setattr(requests, "get", get)
    entry = catalogue_audit(120, -20, services=["SIMBAD"])["SIMBAD"]
    assert entry["state"] == "done"
    assert [(a["method"], a["http_status"]) for a in entry["attempts"]] == [("POST", 405), ("GET", 200)]


def test_total_failure_retries_transient_and_leaves_check_inconclusive(monkeypatch):
    monkeypatch.setenv("CYGNUS_SIMBAD_TAP_URLS", "https://one.invalid/tap,https://two.invalid/tap")
    delays = []
    monkeypatch.setattr(catalogue.time, "sleep", delays.append)

    def post(url, **kwargs):
        if url.startswith("https://one."):
            return response(404)
        raise requests.ReadTimeout()

    monkeypatch.setattr(requests, "post", post)
    entry = catalogue_audit(120, -20, services=["SIMBAD"])["SIMBAD"]
    assert entry["state"] == "error" and entry["result"].startswith("inconclusive")
    assert entry["rows"] == entry["matches"] == []
    assert [a["error"] for a in entry["attempts"]] == ["HTTP 404", "ReadTimeout", "ReadTimeout"]
    assert delays == [0.5]


def test_vsx_override_preserves_tap_to_asu_order(monkeypatch):
    monkeypatch.setenv("CYGNUS_VIZIER_TAP_URLS", "https://one.invalid/tap,https://two.invalid/tap/sync")
    monkeypatch.setenv("CYGNUS_VIZIER_ASU_URLS", "https://asu.invalid/viz-bin/asu-tsv")
    monkeypatch.setenv("CYGNUS_MIRROR_FIRST", "1")
    monkeypatch.setattr(requests, "post", lambda *a, **kw: response(404))
    monkeypatch.setattr(requests, "get", lambda *a, **kw: response(200, VSX_TSV))
    entry = catalogue_audit(120, -20, services=["VSX"])["VSX"]
    assert entry["state"] == "done"
    assert [a["endpoint"] for a in entry["attempts"]] == ["https://one.invalid/tap/sync",
        "https://two.invalid/tap/sync", "https://asu.invalid/viz-bin/asu-tsv"]


@pytest.mark.parametrize(("body", "state"), [
    ("#Table\tB_vsx_vsx:\n" + "".join(f"#Column\t{c}\tcolumn description\n" for c in catalogue.VSX_COLUMNS), "done"),
    ("#Table\tB_vsx_vsx:\n", "error"),
    (VSX_TSV + "#INFO\tQUERY_STATUS=OVERFLOW\n", "error"),
])
def test_vsx_requires_evidence_for_empty_or_complete_response(monkeypatch, body, state):
    monkeypatch.setenv("CYGNUS_VIZIER_TAP_URLS", "https://one.invalid/tap")
    monkeypatch.setenv("CYGNUS_VIZIER_ASU_URLS", "https://asu.invalid/viz-bin/asu-tsv")
    monkeypatch.setattr(requests, "post", lambda *a, **kw: response(404))
    monkeypatch.setattr(requests, "get", lambda *a, **kw: response(200, body))
    entry = catalogue_audit(120, -20, services=["VSX"])["VSX"]
    assert entry["state"] == state and entry["rows"] == []


def test_variability_guard_records_both_successful_and_unavailable_routes(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from cygnus.multi.archives import base
    from cygnus.multi.measure_steps import step_variability_guard

    monkeypatch.setenv("CYGNUS_VIZIER_TAP_URLS", "https://one.invalid/tap")
    monkeypatch.setenv("CYGNUS_VIZIER_ASU_URLS", "https://asu.invalid/viz-bin/asu-tsv")
    monkeypatch.setenv("CYGNUS_SIMBAD_TAP_URLS", "https://two.invalid/tap")
    original = base.get
    monkeypatch.setattr(base, "get", lambda name: original(name, http=lambda url, **kw:
                        response(200, VSX_TSV) if url.startswith("https://asu.") else response(404)))
    states = {}
    ctx = SimpleNamespace(
        spec={"targets": [{"name": "Test", "ra_deg": 120., "dec_deg": -20.}]}, outdir=tmp_path,
        optional_result=lambda step, default: default, rel=lambda path: path.name,
        check=lambda name, state, note: states.update({name: state}),
    )
    step_variability_guard(ctx, {})
    assert states == {"Variable-catalogue collision (VSX)": "failed", "Object-class guard (SIMBAD)": "not_tested"}
    record = json.loads((tmp_path / "variability_guard.json").read_text())["Test"]
    assert [a["http_status"] for a in record["vsx"]["catalogue_query"]["attempts"]] == [404, 200]
    assert record["simbad"]["catalogue_query"]["attempts"][0]["http_status"] == 404
