"""Unit tests for cygnus.ingest.netio (cybernetic paths only; no network)."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest
import requests

from cygnus import targets, throttle
from cygnus.ingest import netio
from cygnus.ingest.netio import md5_file, session, sha256_file


def test_sha256_and_md5_of_known_bytes(tmp_path: Path):
    blob = b"cygnus test payload" + b"x" * (1024 * 512 + 7)  # cross several read chunk sizes
    p = tmp_path / "blob.bin"
    p.write_bytes(blob)
    assert sha256_file(p) == hashlib.sha256(blob).hexdigest()
    assert md5_file(p) == hashlib.md5(blob).hexdigest()


def test_session_carries_user_agent():
    with session() as s, session() as another:
        assert s is not another
        assert s.headers["User-Agent"] == netio.USER_AGENT
        for prefix in ("http://", "https://"):
            adapter = s.adapters[prefix]
            assert (adapter._pool_connections, adapter._pool_maxsize) == (16, 16)


def test_default_session_reuses_connections_within_each_thread():
    sync = Barrier(2)

    def worker():
        first = netio.default_session()
        sync.wait(timeout=5)
        assert netio.default_session() is first
        return first

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _: worker(), range(2))
    assert first is not second and first is not netio.default_session()
    first.close()
    second.close()


class Response:
    def __init__(self, status, *, headers=None, chunks=(), text=""):
        self.status_code, self.headers, self.chunks, self.text = status, headers or {}, chunks, text

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, **_):
        return iter(self.chunks)


@pytest.mark.parametrize(("header", "delay"), [("7", 7), ("0", 1), ("200", 90), ("NaN", 3), (None, 3)])
def test_download_retry_after_preserves_range_and_receipt(tmp_path, monkeypatch, header, delay):
    sleeps, ranges = [], []
    responses = iter([Response(429, headers={"Retry-After": header}), Response(206, chunks=[b"def"])])

    def request(method, url, *, headers, **kwargs):
        ranges.append(headers.get("Range"))
        return next(responses)

    url = "https://example.invalid/product"
    dest = tmp_path / "product"
    part = tmp_path / "product.part"
    part.write_bytes(b"abc")
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio.time, "sleep", sleeps.append)
    monkeypatch.setattr(netio.default_session(), "request", request)
    assert netio.fetch_to_file(url, dest, max_retries=2) == {
        "url": url, "path": str(dest), "bytes": 6, "resumed": True,
        "truncated": False, "http_status": 206, "note": "",
    }
    assert sleeps == [delay] and ranges == ["bytes=3-", "bytes=3-"]
    assert dest.read_bytes() == b"abcdef" and not part.exists()


def test_download_marks_truncation_at_a_chunk_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio.default_session(), "request", lambda *a, **k: Response(200, chunks=[b"abc", b"d"]))
    dest = tmp_path / "product"
    assert netio.fetch_to_file("https://example.invalid/product", dest, max_bytes=3)["truncated"]
    assert dest.read_bytes() == b"abc"


def test_existing_partial_is_trimmed_to_the_download_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio.default_session(), "request", lambda *a, **k: pytest.fail("unexpected request"))
    dest = tmp_path / "product"
    dest.with_suffix(".part").write_bytes(b"x" * 200)

    result = netio.fetch_to_file("https://example.invalid/product", dest, max_bytes=64)

    assert dest.stat().st_size == 64
    assert result["bytes"] == 64
    assert result["truncated"] is True


@pytest.mark.parametrize("full_get_status", [200, 416])
def test_unsatisfiable_range_restarts_with_one_full_get(tmp_path, monkeypatch, full_get_status):
    body = b"complete product"
    dest = tmp_path / "product"
    part = dest.with_suffix(".part")
    part.write_bytes(b"x" * (len(body) + 10))
    ranges = []

    def request(method, url, *, headers, **kwargs):
        requested = headers.get("Range")
        ranges.append(requested)
        if requested:
            assert int(requested.split("=")[1].removesuffix("-")) > len(body)
            return Response(416)
        assert not part.exists()
        return Response(full_get_status, chunks=[body])

    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio.time, "sleep", lambda _: pytest.fail("range reset should retry immediately"))
    monkeypatch.setattr(netio.default_session(), "request", request)
    url = "https://example.invalid/product"
    if full_get_status == 200:
        result = netio.fetch_to_file(url, dest, max_retries=1)
        assert dest.read_bytes() == body
        assert result["resumed"] is False
    else:
        with pytest.raises(requests.HTTPError, match="416"):
            netio.fetch_to_file(url, dest, max_retries=5)
        assert not dest.exists()
    assert ranges == [f"bytes={len(body) + 10}-", None]


@pytest.mark.parametrize("runner", ["multi", "campaign"])
def test_fetch_products_removes_capped_download_before_caching(tmp_path, monkeypatch, runner):
    steps = import_module(f"cygnus.{runner}.steps")
    declared = {"product_id": "declared-large.fits", "size_bytes": 4096}
    product = {"product_id": "unknown-size.fits"}
    notes, receipts, cache_lookups = [], [], []
    ctx = SimpleNamespace(scratch=tmp_path, notes=notes, note=notes.append,
                          spec={"input": {"products": [declared, product]}},
                          ledger_has_product=lambda *a: pytest.fail("truncated product reached the ledger"))

    def download(url, path, **kwargs):
        result = fetch_to_file(url, path, **kwargs)
        receipts.append((path.name, path.stat().st_size, result))
        return result

    def cache_lookup(path, *args, **kwargs):
        cache_lookups.append(path.name)

    fetch_to_file = netio.fetch_to_file
    monkeypatch.delenv("CYGNUS_CACHE_DISABLE", raising=False)
    monkeypatch.setattr(steps, "_cache", lambda: SimpleNamespace(
        materialize=cache_lookup, store=lambda *a, **k: pytest.fail("truncated bytes reached the cache")))
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio.default_session(), "request", lambda *a, **k: Response(200, chunks=[b"x" * 4096]))
    monkeypatch.setattr(netio, "fetch_to_file", download)

    with pytest.raises(RuntimeError, match="exceeded the 1024-byte download cap"):
        steps.step_fetch_products(ctx, {"max_product_bytes": 1024})

    [(name, retained, result)] = receipts
    assert cache_lookups == [name] == [product["product_id"]]
    assert retained == result["bytes"] == 1024 and result["truncated"] is True
    assert any(declared["product_id"] in note for note in notes)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("supports_cap", [True, False], ids=["streaming-cap", "legacy-adapter"])
def test_registered_archive_rejects_oversized_download(tmp_path, monkeypatch, supports_cap):
    from cygnus.multi import steps
    from cygnus.multi.archives.astronomy import EsoAdapter

    if not supports_cap:
        fetch = EsoAdapter.fetch

        def fetch_without_cap(self, ref, dest, *, timeout_s):
            return fetch(self, ref, dest, timeout_s=timeout_s)

        monkeypatch.setattr(EsoAdapter, "fetch", fetch_without_cap)

    oversized = {"archive": "eso", "product_id": "large.fits", "format": "fits_image",
                 "url": "https://example.invalid/large.fits"}
    small = {"archive": "eso", "product_id": "small.txt", "format": "text"}
    (tmp_path / "eso__small.txt").write_text("complete product")
    notes, downloads, cache_writes, ledger_products = [], [], [], []
    ctx = SimpleNamespace(scratch=tmp_path, notes=notes, note=notes.append, check=lambda *args: None,
                          spec={"input": {"products": [oversized, small]}}, campaign_id="test",
                          ledger_has_product=lambda *args: False,
                          ledger=SimpleNamespace(add_product=lambda archive, pid, **kwargs:
                                                 ledger_products.append((archive, pid))))
    fetch_to_file = netio.fetch_to_file

    def download(url, path, **kwargs):
        result = fetch_to_file(url, path, **kwargs)
        downloads.append((kwargs.get("max_bytes"), path.stat().st_size, result["truncated"]))
        return result

    monkeypatch.delenv("CYGNUS_CACHE_DISABLE", raising=False)
    monkeypatch.setattr(steps, "_cache", lambda: SimpleNamespace(
        materialize=lambda *args, **kwargs: None, store=lambda path, *args, **kwargs: cache_writes.append(path)))
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio, "default_session", lambda: SimpleNamespace(
        request=lambda *a, **k: Response(200, chunks=[b"x" * 4096])))
    monkeypatch.setattr(netio, "fetch_to_file", download)

    result = steps.step_fetch_products(ctx, {"max_product_bytes": 1024})

    assert downloads == ([(1024, 1024, True)] if supports_cap else [(None, 4096, False)])
    assert {path.name for path in tmp_path.iterdir()} == {"eso__small.txt"}
    assert set(result["products"]) == {"small.txt"}
    assert cache_writes == [] and ledger_products == [("eso", "small.txt")]
    assert any("large.fits" in note and "1024" in note for note in notes)


def test_skyview_adapter_streams_with_byte_cap(tmp_path, monkeypatch):
    from cygnus.multi import steps

    oversized = {"archive": "skyview", "product_id": "cutout.fits", "format": "fits_image",
                 "survey": "DSS2 Blue", "position": "10.0,20.0", "size_deg": 0.1, "pixels": 64}
    small = {"archive": "skyview", "product_id": "small.txt", "format": "text"}
    (tmp_path / "skyview__small.txt").write_text("complete product")
    notes, downloads = [], []
    ctx = SimpleNamespace(scratch=tmp_path, notes=notes, note=notes.append, check=lambda *args: None,
                          spec={"input": {"products": [oversized, small]}}, campaign_id="test",
                          ledger_has_product=lambda *args: False,
                          ledger=SimpleNamespace(add_product=lambda *args, **kwargs: None))
    fetch_to_file = netio.fetch_to_file

    def download(url, path, **kwargs):
        result = fetch_to_file(url, path, **kwargs)
        downloads.append((kwargs.get("max_bytes"), path.stat().st_size, result["truncated"]))
        return result

    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio, "default_session", lambda: SimpleNamespace(
        request=lambda *a, **k: Response(200, chunks=[b"SIMPLE  =                    T" + b"x" * 4096])))
    monkeypatch.setattr(netio, "fetch_to_file", download)

    result = steps.step_fetch_products(ctx, {"max_product_bytes": 1024})

    assert downloads == [(1024, 1024, True)]
    assert {path.name for path in tmp_path.iterdir()} == {"skyview__small.txt"}
    assert set(result["products"]) == {"small.txt"}


def test_inline_catalogue_adapters_enforce_max_bytes(tmp_path):
    from cygnus.multi.archives import astronomy as a
    from cygnus.multi.archives.base import AdapterTruncated, ProductRef

    for cls in (a.GaiaAdapter, a.VizierAdapter, a.SimbadAdapter, a.NedAdapter, a.IrsaAdapter, a.ExoArchiveAdapter):
        ref = ProductRef(cls.name, "rows.csv", format="csv", kind="table",
                         extra={"inline": True, "rows": [{"id": "12345"}]})
        dest = tmp_path / f"{cls.name}.csv"
        with pytest.raises(AdapterTruncated):
            cls().fetch(ref, dest, max_bytes=1)
        assert not dest.exists()


def test_tap_retries_transport_and_transient_status_in_pooled_session(monkeypatch):
    waits, sleeps, queries = [], [], []
    responses = iter([requests.ConnectionError("connection lost"), Response(503, headers={"Retry-After": "2"}),
                      Response(200, text="toi,tid\n2.01,2\n")])

    def post(url, *, data, **kwargs):
        assert url == targets.EXO_TAP
        queries.append(data["QUERY"])
        answer = next(responses)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(netio.default_session(), "post", post)
    monkeypatch.setattr(throttle, "wait", waits.append)
    monkeypatch.setattr(targets.time, "sleep", sleeps.append)
    assert targets._fetch("SELECT ...") == [{"toi": "2.01", "tid": "2"}]
    assert waits == [targets.EXO_TAP] * 3 and queries == ["SELECT ..."] * 3 and sleeps == [3, 2]


def test_tap_does_not_retry_permanent_http_errors(monkeypatch):
    waits = []
    monkeypatch.setattr(netio.default_session(), "post", lambda *a, **k: Response(400))
    monkeypatch.setattr(throttle, "wait", waits.append)
    with pytest.raises(requests.HTTPError, match="400"):
        targets._fetch("invalid")
    assert waits == [targets.EXO_TAP]
