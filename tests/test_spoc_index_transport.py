"""Offline tests of SPOC holdings, observation queries and FITS transport."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from types import ModuleType

import pytest
import requests
from _multi_fixtures import make_ctx, write_spoc
from astropy.io import fits

from cygnus import spoc_index
from cygnus.campaign import steps as campaign_steps
from cygnus.campaign import vet
from cygnus.ingest import netio
from cygnus.multi import steps

TIC = 8195886
LC = "tess2018206045859-s0001-0000000008195886-0120-s_lc.fits"
STSCI = "https://archive.stsci.edu/missions/tess/tid/s0001/0000/0000/0819/5886/" + LC
S3 = "https://stpubdata.s3.amazonaws.com/tess/public/tid/s0001/0000/0000/0819/5886/" + LC
MAST = "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast%3ATESS%2Fproduct%2F" + LC


def product_id(tic, sector=1, release=120):
    return f"tess2018206045859-s{sector:04d}-{tic:016d}-{release:04d}-s_lc.fits"


def manifest(*products):
    return "#! /bin/sh\n" + "".join(f"curl -C - -L -o {pid} {steps.MAST_DOWNLOAD.format(pid=pid)}\n" for pid in products)


def response(url, body, status=200, **headers):
    out = requests.Response()
    out.url = url
    out.status_code = status
    out.headers.update(headers)
    out.raw = io.BytesIO(body)
    return out


class ArchiveResponses(requests.adapters.BaseAdapter):
    def __init__(self, replies):
        self.replies = replies
        self.calls = []

    def send(self, request, **kwargs):
        self.calls.append(request)
        assert request.method == "GET"
        assert kwargs["timeout"] > 0
        reply = self.replies[request.url].pop(0)
        reply.request = request
        return reply

    def close(self):
        pass


def transport(monkeypatch, replies):
    adapter = ArchiveResponses(replies)
    sess = requests.Session()
    sess.mount("https://", adapter)
    monkeypatch.setattr(netio, "session", lambda: sess)
    return adapter.calls


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected archive request")

    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setenv("CYGNUS_RATE_S", "0")
    monkeypatch.delenv("CYGNUS_CACHE_DISABLE", raising=False)
    monkeypatch.setattr(netio, "session", unexpected)
    monkeypatch.setattr(requests, "get", unexpected)
    monkeypatch.setattr(steps, "_query_mast_observations", unexpected)


def test_manifest_parses_exact_lc_urls_and_excludes_other_commands():
    other = product_id(42)
    slash_pid = product_id(84)
    _, direct, _ = spoc_index.spoc_urls_for_product(other)
    tp = LC.replace("_lc.fits", "_tp.fits")
    fast = LC.replace("-s_lc.fits", "-a_fast-lc.fits")
    wrong_sector = product_id(99, 2)
    wrong_tic_path = STSCI.replace("/0819/5886/", "/0819/5887/")
    text = manifest(LC, LC, tp, fast, wrong_sector) + "\n".join([
        f'curl -fL --output "{other}" "{direct}"',
        f"curl -C - -L -o {slash_pid} https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product/{slash_pid}",
        f"# curl -O {direct}",
        f"echo 'curl -O {STSCI}'",
        f"curl -O {STSCI}; echo invalid",
        f"curl -o {LC} {direct}",
        f"curl -O {wrong_tic_path}",
        f"curl -O {STSCI.replace('archive.stsci.edu', 'archive.stsci.edu.invalid')}",
    ])
    assert spoc_index.parse_sector_manifest(text, 1) == [
        {"tic": TIC, "sector": 1, "product_id": LC, "s3_url": S3, "stsci_url": STSCI,
         "mast_uri": f"mast:TESS/product/{LC}"},
        {"tic": 42, "sector": 1, "product_id": other, "s3_url": spoc_index.spoc_urls_for_product(other)[0],
         "stsci_url": direct, "mast_uri": f"mast:TESS/product/{other}"},
        {"tic": 84, "sector": 1, "product_id": slash_pid, "s3_url": spoc_index.spoc_urls_for_product(slash_pid)[0],
         "stsci_url": spoc_index.spoc_urls_for_product(slash_pid)[1], "mast_uri": f"mast:TESS/product/{slash_pid}"},
    ]
    assert spoc_index.spoc_urls_for_product(LC) == [S3, STSCI, MAST]
    assert spoc_index.spoc_urls_for_product(tp) == [url.replace(LC, tp) for url in (S3, STSCI, MAST)]
    assert spoc_index.spoc_urls_for_product("../" + LC) == []
    assert spoc_index.spoc_urls_for_product(fast) == []


def test_index_refresh_lookup_join_and_recorded_provenance(tmp_path):
    db_path = tmp_path / "archive" / "index.sqlite"
    assert spoc_index.lookup_spoc_lcs(TIC, db_path=db_path) == []
    assert spoc_index.outside_toi_tics([], db_path) == []
    assert not db_path.exists()
    second = product_id(TIC, 2)
    first = manifest(LC, product_id(42), product_id(42, release=121))
    second_text = manifest(second, product_id(7, 2))
    assert spoc_index.index_sector_manifest(1, first, "sector1", db_path) == 3
    assert spoc_index.index_sector_manifest(2, second_text, "sector2", db_path) == 2

    assert [p["product_id"] for p in spoc_index.lookup_spoc_lcs(TIC, db_path=db_path)] == [LC, second]
    [row] = spoc_index.lookup_spoc_lcs(str(TIC), 1, 2458330.5, db_path)
    assert row["data_uri"] == row["mast_uri"] and row["covers_known_epoch"] is None
    assert spoc_index.lookup_spoc_lcs(TIC, 0, db_path=db_path) == []
    assert spoc_index.outside_toi_tics([str(TIC), TIC], db_path) == [7, 42]
    assert spoc_index.outside_toi_tics([], db_path, min_sectors=2) == [TIC]
    assert spoc_index.outside_toi_tics(range(100, 5100), db_path) == [7, 42, TIC]

    with pytest.raises(ValueError, match="no recognized SPOC"):
        spoc_index.index_sector_manifest(1, "<html>unavailable</html>", "invalid", db_path)
    assert len(spoc_index.lookup_spoc_lcs(42, db_path=db_path)) == 2
    replacement = manifest(LC)
    assert spoc_index.index_sector_manifest(1, replacement, "sector1-refresh", db_path) == 1
    assert spoc_index.outside_toi_tics([], db_path) == [7, TIC]
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        sector, url, retrieved, sha, count = db.execute("SELECT * FROM manifests WHERE sector = 1").fetchone()
        assert (sector, url, sha, count) == (1, "sector1-refresh", hashlib.sha256(replacement.encode()).hexdigest(), 1)
        assert datetime.fromisoformat(retrieved).utcoffset() == timedelta(0)
        index_names = {row[1] for row in db.execute("PRAGMA index_list(products)")}
        assert {"products_tic", "products_sector"} <= index_names


def test_index_refresh_commits_while_a_reader_holds_a_snapshot(tmp_path):
    db_path = tmp_path / "index.sqlite"
    replacement = product_id(TIC, release=121)
    spoc_index.index_sector_manifest(1, manifest(LC), "original", db_path)

    with ThreadPoolExecutor(max_workers=1) as pool, closing(sqlite3.connect(db_path)) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        reader.execute("BEGIN")
        assert reader.execute("SELECT product_id FROM products").fetchall() == [(LC,)]
        assert reader.execute("SELECT url FROM manifests").fetchall() == [("original",)]

        refreshed = pool.submit(spoc_index.index_sector_manifest, 1, manifest(replacement), "refreshed", db_path)
        assert refreshed.result(timeout=5) == 1
        assert reader.execute("SELECT product_id FROM products").fetchall() == [(LC,)]
        assert reader.execute("SELECT url FROM manifests").fetchall() == [("original",)]
        [row] = spoc_index.lookup_spoc_lcs(TIC, db_path=db_path)
        assert row["product_id"] == replacement
        assert spoc_index.outside_toi_tics([], db_path) == [TIC]
        reader.rollback()
        assert reader.execute("SELECT url FROM manifests").fetchall() == [("refreshed",)]


def test_fetch_manifests_uses_official_endpoints_and_hashes_original_bytes(monkeypatch, tmp_path):
    base = "https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_"
    payloads = [manifest(LC).replace("\n", "\r\n").encode(), manifest(product_id(TIC, 2)).encode()]
    urls = [f"{base}{sector}_lc.sh" for sector in (1, 2)]
    calls = []

    def get(url, *, timeout):
        calls.append(url)
        assert timeout == (6.0, 60.0)
        return response(url, payloads[urls.index(url)])

    monkeypatch.setattr(requests, "get", get)
    assert spoc_index.fetch_and_index_sectors([1, "2", 1]) == {1: 1, 2: 1}
    assert calls == urls
    path = tmp_path / "scratch" / "indexes" / "spoc_lc.sqlite"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT url, sha256 FROM manifests ORDER BY sector").fetchall() == [
            (url, hashlib.sha256(data).hexdigest()) for url, data in zip(urls, payloads)]


def caom_rows(monkeypatch, pages):
    calls = []

    def get(url, *, params, timeout):
        assert url == "https://mast.stsci.edu/api/v0/invoke"
        assert timeout == (6.0, 60.0)
        query = json.loads(params["request"])
        calls.append(query)
        return response(url, json.dumps(pages[query["page"] - 1]).encode())

    monkeypatch.setattr(requests, "get", get)
    return calls


def obs_row(pid, lo=58324.8, hi=58352.7):
    return {"dataURL": f"mast:TESS/product/{pid}", "t_min": lo, "t_max": hi}


def test_direct_caom_get_reads_all_pages(monkeypatch):
    one, two = obs_row(LC), obs_row(product_id(TIC, 2))
    calls = caom_rows(monkeypatch, [
        {"status": "COMPLETE", "data": [row], "paging": {"page": n, "pagesFiltered": 2}}
        for n, row in enumerate((one, two), 1)
    ])
    assert steps.query_mast_caom_get({"target_name": str(TIC), "obs_collection": ["TESS"]}, "dataURL,t_min,t_max") == [one, two]
    assert [call["page"] for call in calls] == [1, 2]
    assert calls[0]["service"] == "Mast.Caom.Filtered"
    assert calls[0]["params"] == {"columns": "dataURL,t_min,t_max", "filters": [
        {"paramName": "target_name", "values": [str(TIC)]}, {"paramName": "obs_collection", "values": ["TESS"]}]}


@pytest.mark.parametrize("page_count", [True, False])
def test_direct_caom_get_rejects_boolean_page_counts(monkeypatch, page_count):
    caom_rows(monkeypatch, [{"status": "COMPLETE", "data": [], "paging": {"page": 1, "pagesFiltered": page_count}}])
    with pytest.raises(ValueError, match="invalid page count"):
        steps.query_mast_caom_get({"target_name": str(TIC)})


def test_discovery_fills_partial_index_from_caom_without_an_epoch(monkeypatch):
    indexed = product_id(TIC, 2)
    caom_only = product_id(TIC, 3)
    spoc_index.index_sector_manifest(2, manifest(indexed), "two")
    calls = caom_rows(monkeypatch, [{"status": "COMPLETE", "data": [
        obs_row(indexed), obs_row(caom_only), obs_row(caom_only),
    ]}])
    rows = steps._discover_spoc_lcs(TIC, 3)
    assert [(p["product_id"], p["covers_known_epoch"]) for p in rows] == [(indexed, None), (caom_only, None)]
    assert rows[0]["s3_url"] == spoc_index.spoc_urls_for_product(indexed)[0]
    assert len(calls) == 1


@pytest.mark.parametrize("discover", [steps._discover_spoc_lcs, campaign_steps._discover_spoc_lcs])
def test_discovery_merges_index_and_prefers_caom_epoch_coverage(monkeypatch, discover):
    covering = product_id(TIC, 2)
    indexed_only = product_id(TIC, 3)
    spoc_index.index_sector_manifest(1, manifest(LC), "one")
    spoc_index.index_sector_manifest(3, manifest(indexed_only), "three")
    assert [p["product_id"] for p in discover(TIC, 2)] == [LC, indexed_only]
    calls = caom_rows(monkeypatch, [{"status": "COMPLETE", "data": [
        obs_row(LC), obs_row(covering, 58360, 58388), obs_row(covering, 58360, 58388),
        obs_row(covering.replace("-s_lc.fits", "-a_fast-lc.fits")), obs_row(product_id(7, 2)),
    ]}])
    rows = discover(TIC, 3, 2458370.5)
    assert [(p["product_id"], p["covers_known_epoch"]) for p in rows] == [
        (covering, True), (indexed_only, None), (LC, False)]
    assert rows[-1]["s3_url"] == S3
    assert len(calls) == 1


@pytest.mark.parametrize("body", [b"<html>unavailable</html>", b'{"status":"EXECUTING","data":[]}',
                                  b'{"status":"COMPLETE","data":[{"unexpected":0}]}'])
def test_caom_bad_payload_uses_legacy_discovery(monkeypatch, body):
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: response(url, body))
    calls = []

    def legacy(**criteria):
        calls.append(criteria)
        return [obs_row(LC, None, None)]

    monkeypatch.setattr(steps, "_query_mast_observations", legacy)
    [row] = steps._discover_spoc_lcs(TIC, 2, 2458330.5)
    assert row["product_id"] == LC and row["covers_known_epoch"] is None
    assert calls == [{**steps.SPOC_CAOM_FILTERS, "target_name": str(TIC)}]


def test_caom_empty_response_is_valid_for_index_miss(monkeypatch):
    calls = caom_rows(monkeypatch, [{"status": "COMPLETE", "data": [], "paging": {"page": 1, "pagesFiltered": 0}}])
    assert steps._discover_spoc_lcs(TIC, 2) == []
    assert len(calls) == 1


def test_discovery_falls_back_after_caom_timeout(monkeypatch):
    def timed_out(*args, **kwargs):
        raise requests.Timeout("synthetic timeout")

    monkeypatch.setattr(requests, "get", timed_out)
    monkeypatch.setattr(steps, "_query_mast_observations", lambda **criteria: [obs_row(LC)])
    assert steps._discover_spoc_lcs(TIC, 1)[0]["product_id"] == LC


@pytest.mark.parametrize("discover", [steps._discover_spoc_lcs, campaign_steps._discover_spoc_lcs])
def test_discovery_falls_back_to_local_index_with_epoch_on_caom_outage(monkeypatch, discover):
    second = product_id(TIC, 2)
    spoc_index.index_sector_manifest(1, manifest(LC), "one")
    spoc_index.index_sector_manifest(2, manifest(second), "two")

    def caom_down(*args, **kwargs):
        raise requests.ConnectionError("synthetic caom outage")

    def legacy_down(**criteria):
        raise RuntimeError("RemoteServiceError")

    monkeypatch.setattr(requests, "get", caom_down)
    monkeypatch.setattr(steps, "_query_mast_observations", legacy_down)
    rows = discover(TIC, 2, 2458370.5)
    assert [(p["product_id"], p["covers_known_epoch"]) for p in rows] == [(LC, None), (second, None)]
    assert rows[0]["s3_url"] == S3


def test_runner_file_fallback_preserves_pins_cache_and_ledger(monkeypatch, tmp_path):
    data = write_spoc(tmp_path / "fixture.fits", n=200, sector=1).read_bytes()
    wrong = data[:-1] + b"X"
    pin = hashlib.sha256(data).hexdigest()
    calls = transport(monkeypatch, {S3: [response(S3, b"missing", 404)], STSCI: [response(STSCI, wrong)],
                                    MAST: [response(MAST, data)]})
    product = {"product_id": LC, "expected_sha256": pin.upper(), "expected_bytes": len(data), "tic": TIC, "sector": 1}
    ctx = make_ctx(tmp_path, {"input": {"products": [product]}})
    result = steps.step_fetch_products(ctx, {})["products"][LC]
    assert [req.url for req in calls] == [S3, STSCI, MAST]
    assert all("Range" not in req.headers for req in calls)
    assert result["pinned"] and result["fetched_now"] and result["sha256"] == pin
    assert (ctx.scratch / LC).read_bytes() == data
    [row] = ctx.ledger.products("MAST")
    assert row["url"] == MAST
    ctx.ledger.close()

    second = make_ctx(tmp_path, {"campaign_id": "new-ctx", "input": {"products": [product]}})
    result = campaign_steps.step_fetch_products(second, {})["products"][LC]
    assert result["pinned"] and not result["fetched_now"] and result["sha256"] == pin
    assert (second.scratch / LC).read_bytes() == data
    assert len(calls) == 3
    second.ledger.close()


@pytest.mark.parametrize("interruption", [requests.ConnectionError, OSError])
def test_campaign_file_uses_stsci_after_interrupted_s3_stream(monkeypatch, tmp_path, interruption):
    class InterruptedStream(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise interruption("synthetic interrupted stream")
            return super().read(128)

    data = write_spoc(tmp_path / "fixture.fits", n=200, sector=1).read_bytes()
    interrupted = response(S3, b"")
    interrupted.raw = InterruptedStream(data)
    calls = transport(monkeypatch, {S3: [interrupted], STSCI: [response(STSCI, data)]})
    product = {"product_id": LC, "tic": TIC, "sector": 1, "expected_sha256": hashlib.sha256(data).hexdigest().upper()}
    ctx = make_ctx(tmp_path, {"input": {"products": [product]}})
    result = campaign_steps.step_fetch_products(ctx, {})["products"][LC]
    assert [req.url for req in calls] == [S3, STSCI]
    assert "Range" not in calls[1].headers
    assert result["fetched_now"] and result["sha256"] == hashlib.sha256(data).hexdigest()
    assert list(ctx.scratch.iterdir()) == [ctx.scratch / LC]
    [row] = ctx.ledger.products("MAST")
    assert row["url"] == STSCI
    ctx.ledger.close()


def test_spoc_fallback_handles_oserror_with_a_requests_stub(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "requests", ModuleType("requests"))
    calls = []

    def fetch(url, staged, **kwargs):
        calls.append(url)
        partial = staged.with_name(staged.name + ".part")
        assert not partial.exists()
        if url == S3:
            partial.write_bytes(b"partial")
            raise OSError("interrupted transfer")
        staged.write_bytes(b"SIMPLE synthetic product")

    monkeypatch.setattr(netio, "fetch_to_file", fetch)
    dest = tmp_path / LC
    url, _ = spoc_index.fetch_spoc_product([S3, STSCI], dest, timeout_s=10)
    assert url == STSCI and calls == [S3, STSCI]
    assert dest.read_bytes() == b"SIMPLE synthetic product"


def test_spoc_fallback_rejects_all_invalid_routes_without_publishing(monkeypatch, tmp_path):
    calls = transport(monkeypatch, {S3: [response(S3, b"<html>invalid</html>")],
                                    STSCI: [response(STSCI, b"missing", 404)], MAST: [response(MAST, b"SIMPLE wrong")]})
    dest = tmp_path / LC
    with pytest.raises(RuntimeError, match="checksum/size mismatch"):
        spoc_index.fetch_spoc_product([S3, STSCI, MAST], dest, timeout_s=120, expected_sha256="0" * 64)
    assert [req.url for req in calls] == [S3, STSCI, MAST]
    assert not list(tmp_path.iterdir())


def test_spoc_byte_cap_leaves_no_file_and_skips_further_routes(monkeypatch, tmp_path):
    calls = transport(monkeypatch, {S3: [response(S3, b"SIMPLE oversized download")]})
    url, receipt = spoc_index.fetch_spoc_product([S3, STSCI, MAST], tmp_path / LC, timeout_s=120, max_bytes=8)
    assert url == S3 and receipt["truncated"] and receipt["bytes"] == 8
    assert len(calls) == 1
    assert not list(tmp_path.iterdir())


def test_vet_pixel_fallback_follows_mast_redirect_and_reuses_local_file(monkeypatch, tmp_path):
    tpf = LC.replace("_lc.fits", "_tp.fits")
    s3, stsci, mast = spoc_index.spoc_urls_for_product(tpf)
    buffer = io.BytesIO()
    fits.PrimaryHDU().writeto(buffer)
    data = buffer.getvalue()
    calls = transport(monkeypatch, {s3: [response(s3, b"missing", 403), response(s3, data)],
                                    stsci: [response(stsci, b"missing", 404)],
                                    mast: [response(mast, b"", 302, Location=s3)]})
    dest = vet.tpf_for(LC, tmp_path)
    assert dest == tmp_path / "tpf" / tpf and dest.read_bytes() == data
    assert vet._mast_file(f"mast:TESS/product/{tpf}", dest) == dest
    assert [req.url for req in calls] == [s3, stsci, mast, s3]
    assert list(dest.parent.iterdir()) == [dest]


def test_neighbour_lcs_uses_filtered_cone_and_alternate_file_route(monkeypatch, tmp_path):
    def neighbour(tic, dra, pid):
        return {"target_name": str(tic), "s_ra": 10.0 + dra, "s_dec": 20.0,
                "dataURL": f"mast:TESS/product/{pid}"}

    def lc_bytes(pid, dra, ccd):
        path = write_spoc(tmp_path / pid, n=200, sector=1)
        with fits.open(path, mode="update") as hdus:
            hdus[0].header.update({"RA_OBJ": 10.0 + dra, "CAMERA": 1, "CCD": ccd, "TESSMAG": 11.0})
        return path.read_bytes()

    usable, other_ccd, missing = (product_id(n) for n in (22, 33, 44))
    fast = product_id(66).replace("-s_lc.fits", "-a_fast-lc.fits")
    requests_seen = caom_rows(monkeypatch, [{"status": "COMPLETE", "data": [
        neighbour(22, 0.04, usable), neighbour(33, 0.02, other_ccd), neighbour(44, 0.03, missing),
        neighbour(TIC, 0.00, LC), neighbour(66, 0.01, fast), neighbour("unrelated", 0.00, "wrong_lc.fits"),
    ]}])
    usable_s3, usable_stsci, _ = spoc_index.spoc_urls_for_product(usable)
    other_s3, *_ = spoc_index.spoc_urls_for_product(other_ccd)
    missing_routes = spoc_index.spoc_urls_for_product(missing)
    files = transport(monkeypatch, {usable_s3: [response(usable_s3, b"", 404)],
                                    usable_stsci: [response(usable_stsci, lc_bytes(usable, 0.04, 2))],
                                    other_s3: [response(other_s3, lc_bytes(other_ccd, 0.02, 3))],
                                    **{url: [response(url, b"missing", 404)] for url in missing_routes}})
    rows = vet.neighbour_lcs(10., 20., 1, 1, 2, TIC, tmp_path / "vet", n_max=2, radius_deg=0.8)
    [query] = requests_seen
    assert query["service"] == "Mast.Caom.Filtered.Position"
    assert query["params"]["position"] == "10.0, 20.0, 0.8"
    assert {f["paramName"]: f["values"] for f in query["params"]["filters"]} == {
        "obs_collection": ["TESS"], "provenance_name": ["SPOC"], "dataproduct_type": ["timeseries"],
        "sequence_number": [1]}
    assert [req.url for req in files] == [other_s3, *missing_routes, usable_s3, usable_stsci]
    assert [row["product"] for row in rows] == [missing, usable]
    assert "404" in rows[0]["error"]
    assert rows[1]["tic"] == "22" and rows[1]["lc"].ccd == 2


def test_neighbour_caom_outage_raises_without_legacy_post(monkeypatch, tmp_path):
    def timed_out(*args, **kwargs):
        raise requests.Timeout("synthetic timeout")

    monkeypatch.setattr(requests, "get", timed_out)
    with pytest.raises(requests.Timeout):
        vet.neighbour_lcs(10., 20., 1, 1, 2, TIC, tmp_path)


def test_throttle_state_dir_honors_cygnus_ratelimit_dir(monkeypatch, tmp_path):
    from cygnus import throttle

    shared = tmp_path / "shared_rl"
    child_scratch = tmp_path / "child_scratch"
    monkeypatch.setenv("CYGNUS_SCRATCH", str(child_scratch))
    monkeypatch.setenv("CYGNUS_RATELIMIT_DIR", str(shared))

    assert throttle._state_dir() == shared
    assert shared.is_dir()
    assert not (child_scratch / "ratelimit").exists()


def test_spoc_index_honors_cygnus_spoc_db(monkeypatch, tmp_path):
    parent_db = tmp_path / "parent_indexes" / "spoc_lc.sqlite"
    parent_db.parent.mkdir(parents=True)
    url = spoc_index.spoc_urls_for_product(LC)[0]
    manifest = f"curl -C - -L -o {LC} {url}\n"
    assert spoc_index.index_sector_manifest(1, manifest, "https://archive.stsci.edu/test.sh", db_path=parent_db) == 1

    child_scratch = tmp_path / "child_scratch"
    monkeypatch.setenv("CYGNUS_SCRATCH", str(child_scratch))
    monkeypatch.setenv("CYGNUS_SPOC_DB", str(parent_db))

    rows = spoc_index.lookup_spoc_lcs(TIC, max_products=4)
    assert [row["product_id"] for row in rows] == [LC]
    assert not (child_scratch / "indexes").exists()


def test_direct_caom_get_repeats_a_timed_out_request_once(monkeypatch):
    one = obs_row(LC)
    attempts = []

    def get(url, *, params, timeout):
        attempts.append(timeout)
        if len(attempts) == 1:
            raise requests.ReadTimeout("read timed out")
        return response(url, json.dumps({"status": "COMPLETE", "data": [one],
                                         "paging": {"page": 1, "pagesFiltered": 1}}).encode())

    monkeypatch.setattr(requests, "get", get)
    assert steps.query_mast_caom_get({"target_name": str(TIC)}, "dataURL,t_min,t_max") == [one]
    assert attempts == [(6.0, 60.0), (6.0, 60.0)]


def test_manifest_fetch_gives_up_after_one_repeat(monkeypatch):
    attempts = []

    def get(url, *, timeout):
        attempts.append(url)
        raise requests.ReadTimeout("read timed out")

    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(requests.ReadTimeout):
        spoc_index.fetch_and_index_sectors([5])
    assert len(attempts) == 2
