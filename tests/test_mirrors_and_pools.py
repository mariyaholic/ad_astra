"""Offline controls for archive failover and public target pools."""

import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from xml.parsers.expat import ExpatError

import pytest
import requests

from cygnus import catalogue, cloud, cloud_scout, nss_cloud, priorart, targets
from cygnus.multi.archives import astronomy
from cygnus.multi.archives.base import (
    AdapterError,
    AdapterTruncated,
    AdapterUnavailable,
    ProductRef,
    Target,
)

STAMP = "2026-11-26T14:06:24Z"
SID = "4116905064379890432"
SPLASH = "<!doctype html><html><title>Gaia Science Archive</title></html>"
TOIS = (
    "TIC ID,TOI,RA,Dec,TFOPWG Disposition,Epoch (BJD),Period (days),Depth (ppm),TESS Mag,Duration (hours)\n"
    "123,101.01,12:00:00,-01:30:00,PC,2459150.25,2.5,1200,11.5,2.0\n"
)
CTOIS = (
    "TIC ID,CTOI,Promoted to TOI,RA,Dec,Transit Epoch (BJD),Period (days)\n"
    "123,123.01,,12:00:00,-01:30:00,2459150.25,2.5\n"
    "456,456.01,202.01,180.0,-1.5,2459250.25,3.0\n"
)


def reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response.encoding = "utf-8"
    response._content = body.encode() if isinstance(body, str) else body
    response.url = "https://archive.example/fixture"
    return response


def test_static_toi_and_ctoi_csv_keep_identity_and_retrieval_time(monkeypatch):
    calls = []
    monkeypatch.setattr(targets, "now_utc", lambda: STAMP)

    def fetch(url):
        calls.append(url)
        return {targets.EXOFOP_TOI_URL: TOIS.encode(), targets.EXOFOP_CTOI_URL: CTOIS}[url]

    tois = targets.fetch_exofop_tois(fetch=fetch)
    assert targets.exofop_receipt(tois) == (targets.EXOFOP_TOI_URL, "static CSV", STAMP)
    toi, = tois
    assert (toi["tid"], toi["toi"], toi["pl_orbper"], toi["pl_trandep"]) == ("123", "101.01", "2.5", "1200")
    assert (toi["ra"], toi["dec"]) == (180.0, -1.5)
    ctois = targets.fetch_exofop_ctois(fetch=fetch)
    assert [row["promoted_to_toi"] for row in ctois] == ["", "202.01"]
    unpromoted, = targets.fetch_exofop_ctois(fetch=fetch, unpromoted_only=True)
    assert (unpromoted["tid"], unpromoted["ctoi"], unpromoted["ra"], unpromoted["dec"]) == ("123", "123.01", 180, -1.5)
    assert unpromoted["catalogue_retrieved_utc"] == STAMP
    assert unpromoted["catalogue_endpoint"] == targets.EXOFOP_CTOI_URL
    assert unpromoted["catalogue_query"] == "static CSV"
    assert calls == [targets.EXOFOP_TOI_URL, targets.EXOFOP_CTOI_URL, targets.EXOFOP_CTOI_URL]


def test_toi_dynamic_export_receipt_reaches_exact_refresh_and_scout(monkeypatch):
    calls = []
    monkeypatch.setattr(targets, "now_utc", lambda: STAMP)

    def export(url):
        calls.append(url)
        return SPLASH if url == targets.EXOFOP_TOI_URL else TOIS

    def tap(query):
        raise requests.Timeout(query)

    def mirror():
        return targets.fetch_exofop_tois(fetch=export)

    queued = {"name": "TOI-101.01", "tic": 123}
    lookup = targets.bulk_refresh_rows([queued], fetch=tap, fallback_exofop=True, exofop_fetch=mirror)
    refreshed = targets.refresh_queue_target(queued, fetch=lookup)
    assert refreshed["catalogue_endpoint"] == targets._EXOFOP_TOI_DYNAMIC
    assert refreshed["catalogue_query"] == "sort=toi&output=csv"
    assert refreshed["catalogue_retrieved_utc"] == STAMP
    monkeypatch.setattr(targets, "fetch_exofop_tois", lambda: targets._ExofopRows(
        lookup("tid = 123"), targets._EXOFOP_TOI_DYNAMIC, STAMP,
    ))
    result = cloud_scout.bootstrap({"bootstrap_source": "exoarchive", "bootstrap_top": 3}, fetch=tap)
    assert result["queries"][-1]["endpoint"] == targets._EXOFOP_TOI_DYNAMIC
    assert result["queries"][-1]["retrieved_utc"] == STAMP
    assert calls == [targets.EXOFOP_TOI_URL, targets._EXOFOP_TOI_DYNAMIC]


@pytest.mark.parametrize("body", [SPLASH, "<?xml version='1.0'?><VOTABLE/>", "ERROR no table", "FATAL outage",
                                  " \n", "toi,unrelated\n"])
def test_invalid_toi_tap_response_triggers_exofop_failover(body, monkeypatch):
    tap = SimpleNamespace(post=lambda *args, **kwargs: reply(body))
    monkeypatch.setattr("cygnus.ingest.netio.default_session", lambda: tap)
    monkeypatch.setattr(targets.throttle, "wait", lambda url: None)
    mirror = targets.fetch_exofop_tois(fetch=lambda url: TOIS)
    monkeypatch.setattr(targets, "fetch_exofop_tois", lambda: mirror)

    with pytest.raises(targets._InvalidTapResponse):
        targets._fetch("SELECT toi, tid FROM toi")
    refreshed = targets.refresh_queue_target({"name": "TOI-101.01", "tic": 123})
    assert refreshed["catalogue_endpoint"] == targets.EXOFOP_TOI_URL
    assert refreshed["catalogue_query"] == "static CSV" and refreshed["period_days"] == 2.5
    scout = cloud_scout.bootstrap({"bootstrap_source": "exoarchive", "bootstrap_top": 3})
    assert scout["state"] == "answered"
    assert "_InvalidTapResponse" in scout["queries"][0]["error"]
    assert scout["queries"][1] == dict(zip(("endpoint", "query", "retrieved_utc"), targets.exofop_receipt(mirror)))
    candidate, = scout["targets"]
    assert (candidate["name"], candidate["catalogue_query"]) == ("TOI-101.01", "static CSV")


@pytest.mark.parametrize("empty_query", [False, True])
def test_cloud_plan_replaces_failed_tap_query_with_mirror_provenance(tmp_path, monkeypatch, empty_query):
    monkeypatch.setattr(targets, "now_utc", lambda: STAMP)
    (tmp_path / "queue.csv").write_text("name,tic,rank\nTOI-101.01,123,1\n")
    mirror = targets.fetch_exofop_tois(fetch=lambda url: TOIS)

    def tap(query):
        raise requests.Timeout(query)

    def refresh(row):
        current = targets.refresh_queue_target(row, fetch=tap, exofop_fetch=lambda: mirror)
        if empty_query:
            current["catalogue_query"] = ""
        return current

    config = {"schema": "cygnus.cloud/1", "queue": "queue.csv", "limit": 1, "max_tier": "T0"}
    plan = cloud.make_plan(tmp_path, config, refresh=refresh)
    selected, = plan["selection"]
    assert selected["endpoint"] == targets.EXOFOP_TOI_URL and selected["request_utc"] == STAMP
    if empty_query:
        assert selected["query"] == "" and selected["state"] == "lookup_failed"
        assert "source provenance is missing" in selected["reason"] and not plan["targets"]
    else:
        assert selected["query"] == "static CSV" and selected["state"] == "selected"
        current = plan["targets"]["toi-101-01"]
        assert (current["catalogue_query"], current["period_days"], current["t0_bjd"]) == ("static CSV", 2.5, 2459150.25)


@pytest.mark.parametrize(("body", "error"), [
    (",\n", "missing a header"), ("a,b\n1,2,3\n", "malformed row"),
    ("a,b\n1\n", "malformed row"), ('a,b\n"1,2\n', "malformed CSV"),
])
def test_base_tap_csv_rejects_invalid_headers_and_rows(body, error):
    adapter = astronomy.SimbadAdapter(http=lambda *args, **kwargs: reply(body))
    with pytest.raises(AdapterError, match=error):
        adapter.tap_csv("https://example.invalid/tap/sync", "SELECT a, b FROM fixture")


@pytest.mark.parametrize("mast_needed", [False, True])
def test_gaia_cone_falls_back_from_esa_splash(mast_needed):
    calls = []
    target = Target("fixture", 120, -20)

    def http(url, **kwargs):
        calls.append(url)
        if url == f"{astronomy.GAIA_TAP}/sync":
            assert "gaiadr3.gaia_source" in kwargs["data"]["QUERY"]
            return reply(SPLASH)
        if url == astronomy.GAIA_GAVO_TAP:
            query = kwargs["params"]["QUERY"]
            assert "gaia.dr3lite" in query and "non_single_star" not in query
            assert "ORDER BY sep_deg, source_id" in query
            return reply("unrelated,columns\n" if mast_needed else f"source_id,ra,dec,pmra\n{SID},120,-20,0.3\n")
        assert url == astronomy.MAST_API and mast_needed
        assert json.loads(kwargs["params"]["request"]) == {
            "service": "Mast.Catalogs.GaiaDR3.Cone", "params": {"ra": 120, "dec": -20, "radius": 0.01},
            "format": "json", "pagesize": 5, "page": 1,
        }
        return reply(json.dumps({"status": "COMPLETE", "data": [
            {"source_id": int(SID), "ra": 120, "dec": -20, "non_single_star": 1},
            {"source_id": 10, "ra": 121, "dec": -20},
        ]}))

    ref, = astronomy.GaiaAdapter(http=http).discover(target, limit=5, radius_arcsec=36)
    expected = [f"{astronomy.GAIA_TAP}/sync", astronomy.GAIA_GAVO_TAP]
    assert calls == (expected + [astronomy.MAST_API] if mast_needed else expected)
    assert ref.extra["catalogue_endpoint"] == calls[-1]
    source, = ref.extra["rows"]
    assert source["source_id"] == SID
    assert source["non_single_star"] == (1 if mast_needed else None)
    assert "error" in ref.extra["catalogue_attempts"][0]


def test_gaia_empty_csv_stops_failover_and_invalid_responses_raise():
    calls = []
    target = Target("fixture", 120, -20)

    def http(url, **kwargs):
        calls.append(url)
        return reply("source_id,ra,dec\n")

    ref, = astronomy.GaiaAdapter(http=http).discover(target)
    assert ref.extra["rows"] == []
    assert calls == [f"{astronomy.GAIA_TAP}/sync"]
    with pytest.raises(AdapterUnavailable, match="Gaia DR3 cone failed"):
        astronomy.GaiaAdapter(http=lambda *args, **kwargs: reply(SPLASH)).discover(target)


def nss_votable(status="OK", datatype="long"):
    names = [col.strip().split(".")[-1] for col in nss_cloud._COLUMNS.split(",")]
    fields = []
    cells = []
    values = {"source_id": SID, "nss_solution_type": "SB1", "ra": "120", "dec": "-20", "period": "100",
              "semi_amplitude_primary": "40", "eccentricity": "0.2", "significance": "10"}
    for name in names:
        if name == "source_id":
            fields.append(f'<FIELD ID="datalinkID" name="source_id" datatype="{datatype}"/>')
        elif name == "nss_solution_type":
            fields.append('<FIELD name="nss_solution_type" datatype="char" arraysize="*"/>')
        else:
            fields.append(f'<FIELD name="{name}" datatype="double"/>')
        cells.append(f'<TD>{values.get(name, "")}</TD>')
    return (f'<VOTABLE version="1.3" xmlns="http://www.ivoa.net/xml/VOTable/v1.3"><RESOURCE type="results">'
            f'<INFO name="QUERY_STATUS" value="OK"/><TABLE>{"".join(fields)}'
            f'<DATA><TABLEDATA><TR>{"".join(cells)}</TR></TABLEDATA></DATA></TABLE>'
            f'<INFO name="QUERY_STATUS" value="{status}"/></RESOURCE></VOTABLE>')


def test_nss_aip_left_join_preserves_exact_integer_and_missing_mass(monkeypatch):
    calls = []

    def http(url, **kwargs):
        calls.append((url, kwargs.get("params") or kwargs.get("data")))
        return reply(SPLASH if url == nss_cloud.GAIA_NSS_TAP else nss_votable())

    monkeypatch.setattr(nss_cloud, "GaiaAdapter", lambda: astronomy.GaiaAdapter(http=http))
    monkeypatch.setattr(nss_cloud, "now_utc", lambda: STAMP)
    row = nss_cloud.refresh_nss_target({"gaia_dr3_id": SID})
    assert [url for url, _ in calls] == [nss_cloud.GAIA_NSS_TAP, nss_cloud.GAIA_AIP_NSS_TAP]
    aip_payload = calls[-1][1]
    assert aip_payload["FORMAT"] == "votable"
    assert "LEFT JOIN gaiadr3.astrophysical_parameters" in aip_payload["QUERY"]
    assert "OUTER JOIN" not in aip_payload["QUERY"]
    assert aip_payload["QUERY"].endswith(f"WHERE n.source_id = {SID}")
    assert row["catalogue_query"] == aip_payload["QUERY"]
    assert row["catalogue_endpoint"] == nss_cloud.GAIA_AIP_NSS_TAP
    assert row["catalogue_retrieved_utc"] == STAMP
    assert row["gaia_dr3_id"] == SID
    assert row["primary_mass_msun"] is None and row["period_error_days"] is None
    assert row["rv_amplitude_kms"] == 40
    candidates = nss_cloud.fetch_nss_candidates({"top": 3})
    assert [candidate["gaia_dr3_id"] for candidate in candidates] == [SID]
    assert "ORDER BY n.significance DESC, n.source_id ASC" in calls[-1][1]["QUERY"]


@pytest.mark.parametrize("body", [nss_votable(status="OVERFLOW"), nss_votable(datatype="double")])
def test_nss_aip_rejects_truncated_or_float_id_votable(body, monkeypatch):
    def http(url, **kwargs):
        return reply(SPLASH if url == nss_cloud.GAIA_NSS_TAP else body)

    monkeypatch.setattr(nss_cloud, "GaiaAdapter", lambda: astronomy.GaiaAdapter(http=http))
    with pytest.raises(AdapterUnavailable, match="Gaia NSS query failed"):
        nss_cloud.refresh_nss_target({"gaia_dr3_id": SID})


@pytest.mark.parametrize("force_expat_error", [False, True])
def test_nss_aip_malformed_xml_is_reported_as_unavailable(force_expat_error, monkeypatch):
    def http(url, **kwargs):
        return reply("source_id,ra,dec,period\n123,120,-20\n" if url == nss_cloud.GAIA_NSS_TAP else "<VOTABLE><RESOURCE>")

    def fail_parse(payload):
        raise ExpatError("unclosed XML fixture")

    if force_expat_error:
        monkeypatch.setattr("astropy.io.votable.parse", fail_parse)
    monkeypatch.setattr(nss_cloud, "GaiaAdapter", lambda: astronomy.GaiaAdapter(http=http))
    with pytest.raises(AdapterUnavailable, match="Gaia NSS query failed.*Gaia@AIP returned an invalid VOTable") as exc:
        nss_cloud.refresh_nss_target({"gaia_dr3_id": SID})
    assert isinstance(exc.value.__cause__, AdapterError)
    assert nss_cloud.GAIA_NSS_TAP in str(exc.value) and nss_cloud.GAIA_AIP_NSS_TAP in str(exc.value)


@pytest.mark.parametrize(("large", "rejected", "methods"), [
    (False, False, ["GET"]), (True, False, ["POST"]), (False, True, ["GET", "POST"]),
])
def test_mast_invoke_selects_get_or_post_without_changing_payload(large, rejected, methods):
    calls = []
    params = {"target_name": "x" * (2500 if large else 4)}

    def http(url, **kwargs):
        assert url == astronomy.MAST_API
        method = "GET" if "params" in kwargs else "POST"
        calls.append(method)
        assert json.loads((kwargs.get("params") or kwargs["data"])["request"]) == {
            "service": "Mast.Caom.Filtered", "params": params, "format": "json", "pagesize": 11, "page": 1,
        }
        return reply('{"status":"COMPLETE","data":[]}', 414 if rejected and method == "GET" else 200)

    result = astronomy.MastAdapter(http=http)._mashup("Mast.Caom.Filtered", params, pagesize=11)
    assert result["data"] == [] and calls == methods


MAST_CASES = [
    ("kplr011904151-2009131105131_llc.fits", "kepler/public/lightcurves/0119/011904151/", "missions/kepler/lightcurves/0119/011904151/"),
    ("ktwo200008644-c05_llc.fits", "k2/public/lightcurves/c5/200000000/08000/", "missions/k2/lightcurves/c5/200000000/08000/"),
    ("hlsp_qlp_tess_ffi_s0002-0000000070797900_tess_v01_llc.fits", "mast/hlsp/qlp/s0002/0000/0000/7079/7900/",
     "hlsps/qlp/s0002/0000/0000/7079/7900/"),
]


@pytest.mark.parametrize(("filename", "s3_path", "direct_path"), MAST_CASES)
def test_mast_s3_to_stsci_fallback_does_not_reuse_partial_bytes(filename, s3_path, direct_path, tmp_path, monkeypatch):
    s3 = f"https://stpubdata.s3.amazonaws.com/{s3_path}{filename}"
    direct = f"https://archive.stsci.edu/{direct_path}{filename}"
    ref = ProductRef("mast", filename, f"{astronomy.MAST_DL}?uri=mast:Kepler/product/{filename}")
    payload = b"SIMPLE  = T".ljust(2880, b" ")
    calls = []

    def fetch(url, dest, **kwargs):
        calls.append(url)
        partial = dest.with_name(dest.name + ".part")
        if url == s3:
            partial.write_bytes(b"origin-specific partial")
            raise requests.ConnectionError("offline S3 fixture")
        assert url == direct and not partial.exists()
        assert kwargs["max_bytes"] == 4096
        dest.write_bytes(payload)
        return {"truncated": False}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    adapter = astronomy.MastAdapter()
    dest = tmp_path / filename
    attempts = []
    receipt = adapter.download_product(ref, dest, max_bytes=4096, records=attempts)
    assert calls == [s3, direct]
    assert attempts[0]["endpoint"] == s3 and "ConnectionError" in attempts[0]["error"]
    assert receipt["endpoint"] == direct and receipt["sha256"] == hashlib.sha256(payload).hexdigest()
    assert dest.read_bytes() == payload
    assert list(tmp_path.iterdir()) == [dest]


@pytest.mark.parametrize("extension", ["lc", "tp"])
def test_mast_spoc_routes_for_exact_products(extension):
    filename = f"tess2018206045859-s0001-0000000052368076-0120-s_{extension}.fits"
    uri = f"{astronomy.MAST_DL}?uri=mast:TESS/product/{filename}"
    ref = ProductRef("mast", filename, uri)
    path = f"tid/s0001/0000/0000/5236/8076/{filename}"
    adapter = astronomy.MastAdapter()
    assert adapter.transport_urls(ref) == (
        f"https://stpubdata.s3.amazonaws.com/tess/public/{path}",
        f"https://archive.stsci.edu/missions/tess/{path}",
        uri,
    )
    assert adapter.transport_urls(replace(ref, expected_sha256="0" * 64)) == (uri,)


@pytest.mark.parametrize("pinned", [False, True])
def test_scout_spoc_cache_uses_the_verified_download_url(pinned, tmp_path, monkeypatch):
    import numpy as np
    from astropy.io import fits

    monkeypatch.delenv("CYGNUS_CACHE_DISABLE", raising=False)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path))
    monkeypatch.setenv("CYGNUS_CACHE", str(tmp_path / "cache"))
    filename = "tess2018206045859-s0001-0000000052368076-0120-s_tp.fits"
    uri = f"{astronomy.MAST_DL}?uri=mast:TESS/product/{filename}"
    s3 = f"https://stpubdata.s3.amazonaws.com/tess/public/tid/s0001/0000/0000/5236/8076/{filename}"
    fixture = tmp_path / "fixture.fits"
    fits.PrimaryHDU(np.ones((3, 3))).writeto(fixture)
    payload = fixture.read_bytes()
    checksum = hashlib.sha256(payload).hexdigest()
    ref = ProductRef("mast", filename, uri, format="fits_image", kind="image",
                     expected_sha256=checksum if pinned else None, size_bytes=len(payload))
    product = {"target": {"name": "fixture", "ra_deg": 10., "dec_deg": 20.}, "ref": ref.as_dict()}
    calls = []

    def fetch(url, dest, **kwargs):
        calls.append(url)
        dest.write_bytes(payload)
        return {"truncated": False}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    miss = cloud_scout.fetch_product(product, tmp_path / "miss.fits", len(payload))
    hit = cloud_scout.fetch_product(product, tmp_path / "hit.fits", len(payload))
    endpoint = uri if pinned else s3
    assert calls == [endpoint]
    assert miss["state"] == hit["state"] == "downloaded"
    assert miss["sha256"] == hit["sha256"] == checksum
    assert miss["download_endpoint"] == hit["download_endpoint"] == endpoint
    assert not miss["cache_hit"] and hit["cache_hit"]
    assert hit["queries"][0]["operation"] == "cache_materialize"


@pytest.mark.parametrize("matching_route", [1, 2, None])
def test_mast_unpinned_size_mismatch_advances_to_the_next_route(matching_route, tmp_path, monkeypatch):
    filename, _, _ = MAST_CASES[1]
    ref = ProductRef("mast", filename, f"{astronomy.MAST_DL}?uri=mast:K2/product/{filename}", size_bytes=2880)
    payload = b"SIMPLE  = T".ljust(ref.size_bytes, b" ")
    adapter = astronomy.MastAdapter()
    urls = adapter.transport_urls(ref)
    attempts = []

    def fetch(url, dest, **kwargs):
        dest.write_bytes(payload if url == matching_url else payload + b" " * 2880)
        return {"truncated": False}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    dest = tmp_path / filename
    matching_url = urls[matching_route] if matching_route is not None else None
    if matching_url is None:
        with pytest.raises(astronomy.MastIntegrityError, match="metadata size mismatch"):
            adapter.download_product(ref, dest, max_bytes=8192, records=attempts)
        assert [row["endpoint"] for row in attempts] == list(urls)
        assert not dest.exists()
    else:
        receipt = adapter.download_product(ref, dest, max_bytes=8192, records=attempts)
        assert [row["endpoint"] for row in attempts] == list(urls[:matching_route + 1])
        assert receipt["endpoint"] == matching_url and dest.read_bytes() == payload
    assert attempts[0]["error"].startswith("AdapterError:")


def test_mast_pinned_hash_mismatch_and_truncation_are_terminal(tmp_path, monkeypatch):
    filename, s3_path, _ = MAST_CASES[1]
    s3 = f"https://stpubdata.s3.amazonaws.com/{s3_path}{filename}"
    ref = ProductRef("mast", filename, s3, expected_sha256="0" * 64)
    payload = b"SIMPLE  = T".ljust(2880, b" ")
    calls = []
    truncated = False

    def fetch(url, dest, **kwargs):
        calls.append(url)
        dest.write_bytes(payload)
        return {"truncated": truncated}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    adapter = astronomy.MastAdapter()
    dest = tmp_path / filename
    with pytest.raises(astronomy.MastIntegrityError, match="pinned SHA-256 mismatch"):
        adapter.fetch(ref, dest)
    assert calls == [s3] and not dest.exists()
    with pytest.raises(astronomy.MastIntegrityError, match="metadata size mismatch"):
        adapter.fetch(replace(ref, expected_sha256=hashlib.sha256(payload).hexdigest(), size_bytes=4096), dest)
    assert calls == [s3, s3] and not dest.exists()
    truncated = True
    with pytest.raises(AdapterTruncated):
        adapter.fetch(replace(ref, expected_sha256=None), dest, max_bytes=2048)
    assert calls == [s3, s3, s3] and not dest.exists()


def test_blind_pool_bootstraps_leave_catalogue_ephemerides_in_source_rows(monkeypatch):
    monkeypatch.setattr(targets, "now_utc", lambda: STAMP)
    ct = cloud_scout.bootstrap({"bootstrap_source": "exofop_ctoi", "bootstrap_top": 3}, fetch=lambda _: CTOIS)
    tic, = ct["targets"]
    assert tic["tic"] == 123 and tic["route"] == "blind_transit" and "t0_bjd" not in tic
    assert tic["source_row"]["Period (days)"] == "2.5"
    calls = []

    def get(url, *, params, timeout):
        calls.append((url, params))
        return reply("kepid,kepoi_name,koi_disposition,koi_period,koi_time0bk,ra,dec\n"
                     "11904151,K00072.01,CONFIRMED,0.837,131.575,285.68,50.24\n")

    monkeypatch.setattr(cloud_scout, "_job_adapter", lambda _: SimpleNamespace(http_get=get))
    kois = cloud_scout.bootstrap({"bootstrap_source": "kepler_koi", "bootstrap_top": 3})
    koi, = kois["targets"]
    assert koi["kic"] == 11904151 and koi["name"] == "kplr011904151" and "period_days" not in koi
    assert koi["source_row"]["koi_disposition"] == "CONFIRMED"
    assert calls == [(targets.EXO_TAP, {"query": koi["catalogue_query"], "format": "csv"})]
    assert "FROM cumulative ORDER BY kepid, kepoi_name" in koi["catalogue_query"]


def test_spoc_pool_delegates_manifest_ingest_and_limits_coverage(tmp_path, monkeypatch):
    from cygnus import spoc_index

    db = tmp_path / "pool.sqlite"

    def index(sector, tics):
        url = f"https://archive.stsci.edu/example/sector_{sector}.sh"
        body = []
        for tic in tics:
            pid = f"tess2022138205153-s{sector:04d}-{tic:016d}-0224-s_lc.fits"
            body.append(f"curl -o {pid} {spoc_index.spoc_urls_for_product(pid)[2]}")
        return spoc_index.index_sector_manifest(sector, "\n".join(body), url, db_path=db)

    index(3, [123])
    calls = []

    def fetch(sectors, db_path):
        calls.append((sectors, db_path))
        return {1: index(1, [123, 456, 789]), 2: index(2, [456, 789])}

    monkeypatch.setattr(spoc_index, "fetch_and_index_sectors", fetch)
    pool = cloud_scout.fetch_spoc_pool([1, 2], db_path=db, toi_tics=[789], min_sectors=2)
    assert calls == [([1, 2], db)]
    assert pool["tics"] == [456]
    assert [m["sector"] for m in pool["manifests"]] == [1, 2]
    assert all(len(m["sha256"]) == 64 and m["retrieved_utc"] for m in pool["manifests"])


@pytest.mark.parametrize("mirror_first", [False, True])
def test_prior_art_mirror_order_parity_and_provenance(monkeypatch, mirror_first):
    monkeypatch.setenv("CYGNUS_MIRROR_FIRST", "1" if mirror_first else "0")
    calls = []

    def post(url, *, data, **kwargs):
        calls.append((url, data))
        if url in (catalogue.SIMBAD_TAP[0], catalogue.VIZIER_TAP[0]):
            return reply(SPLASH)
        assert url == catalogue.SIMBAD_TAP[2 if mirror_first else 1]
        return reply("main_id,otype,ra,dec\nTest,Star,120,-20\n")

    def get(url, *, params, **kwargs):
        calls.append((url, params))
        return reply("#RESOURCE=VSX\nName\tType\tPeriod\tRAJ2000\tDEJ2000\n"
                     "\t\td\tdeg\tdeg\n----\t----\t----\t----\t----\nTest\tEA\t2\t120\t-20\n")

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", get)
    audit = priorart.catalogue_audit(120, -20, services=["SIMBAD", "VSX"])
    order = [catalogue.VIZIER_ASU[0], catalogue.SIMBAD_TAP[2 if mirror_first else 1]]
    if not mirror_first:
        order = [catalogue.VIZIER_TAP[0], order[0], catalogue.SIMBAD_TAP[0], order[1]]
        assert calls[-2][1] == calls[-1][1]
    assert [url for url, _ in calls] == order
    assert audit["VSX"]["matches"] == ["Test (type EA, P 2 d)"]
    assert audit["VSX"]["endpoint"] == catalogue.VIZIER_ASU[0]
    params = parse_qs(urlsplit(audit["VSX"]["query"]).query)
    assert params["-c"] == ["120.0000000-20.0000000"]
    assert params["-source"] == ["B/vsx/vsx"]
    assert audit["SIMBAD"]["endpoint"] == order[-1]


@pytest.mark.parametrize("units", ["", "\t\td\tdeg\tdeg\n"], ids=["no-units", "with-units"])
def test_vizier_vsx_accepts_separator_with_optional_units(units):
    body = ("Name\tType\tPeriod\tRAJ2000\tDEJ2000\n" + units
            + "----\t----\t----\t----\t----\nTest\tEA\t2\t120\t-20\n")
    _, rows, _ = catalogue._asu_rows(body, 1)
    assert rows == [{"Name": "Test", "Type": "EA", "Period": "2", "RAJ2000": "120", "DEJ2000": "-20"}]


def test_total_prior_art_outage_remains_inconclusive(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: reply(SPLASH))
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: reply("# proxy maintenance"))
    audit = priorart.catalogue_audit(120, -20, services=["VSX", "SIMBAD"])
    assert all(row["state"] == "error" for row in audit.values())
    assert len(audit["VSX"]["attempts"]) == len(catalogue.VIZIER_TAP) + len(catalogue.VIZIER_ASU)
    assert len(audit["SIMBAD"]["attempts"]) == len(catalogue.SIMBAD_TAP)
