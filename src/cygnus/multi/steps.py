"""Campaign steps. Each takes (ctx, params) and returns a JSON-serialisable result.

Steps write measurements to the ledger through ``ctx.measure`` and update the campaign's
record checks through ``ctx.check``; they never invent a value, and an unavailable test is
left ``not_tested``. Register new steps in ``STEPS``.
"""

from __future__ import annotations

import inspect
import json
import math
import os
import sqlite3
from pathlib import Path
from typing import Any, Callable

from ..campaign import steps as native
from ..campaign.steps import (  # noqa: F401 - keep the shared step helpers importable here
    _cache,
    _channel_info,
    _excluded,
    _independent,
    _known_epochs,
    _persistent_intervals,
    _screen_channels,
    _target_for,
    _threshold,
    _veto_mask,
    jnum,
    portable,
    resolve,
    significance_state,
    step_prior_art,
    step_target_queue,
)
from ..fileio import sha256_file as _sha256
from ..spoc_index import fetch_spoc_product, lookup_spoc_lcs, spoc_urls_for_product
from . import systematics as systematics
from .lightcurve import read_campaign_lc, read_spoc

MAST_DOWNLOAD = "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast%3ATESS%2Fproduct%2F{pid}"


# ------------------------------------------------------------------ products
# note markers that mean an archive could not answer (an outage or a misconfiguration), never "no data"
UNAVAILABLE_NOTE, DISCOVERY_FAILED_NOTE, NOT_FETCHED_NOTE = "archive unavailable", "discovery failed", "not fetched"
NOT_REGISTERED_NOTE = "is not registered"
MAST_TIMEOUT_S = 120   # per MAST request; a hung service fails the step (retryable) instead of stalling it
MAST_CONNECT_TIMEOUT_S = 6.0   # cap per-IP TCP connect so dropped SYNs fail fast instead of 540s OS retries
MAST_INVOKE = "https://mast.stsci.edu/api/v0/invoke"
SPOC_CAOM_FILTERS = {"obs_collection": "TESS", "provenance_name": "SPOC", "dataproduct_type": "timeseries"}


def query_mast_caom_get(filters, columns="*", timeout=(6.0, 20.0), *, position=None) -> list[dict]:
    """Read CAOM rows directly, with an optional (RA, Dec, radius) cone in degrees."""
    import requests

    from ..throttle import wait

    service = "Mast.Caom.Filtered"
    params = {"columns": columns, "filters": [
        {"paramName": name, "values": list(values) if isinstance(values, (list, tuple)) else [values]}
        for name, values in filters.items()
    ]}
    if position is not None:
        service = "Mast.Caom.Filtered.Position"
        params["position"] = ", ".join(str(float(value)) for value in position)
    request = {"service": service, "params": params, "format": "json", "pagesize": 1000, "page": 1}
    required = {column.strip() for column in columns.split(",")} if columns != "*" else set()
    rows = []
    while True:
        wait(MAST_INVOKE)
        response = requests.get(MAST_INVOKE, params={"request": json.dumps(request)}, timeout=timeout)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("status") not in (None, "COMPLETE"):
            raise ValueError(f"{service} returned an invalid or incomplete response")
        data = body.get("data")
        if not isinstance(data, list) or any(not isinstance(row, dict) or not required <= row.keys() for row in data):
            raise ValueError(f"{service} returned invalid rows")
        rows.extend(data)
        paging = body.get("paging") or {}
        page = request["page"]
        if not isinstance(paging, dict) or paging.get("page", page) != page:
            raise ValueError(f"{service} returned invalid pagination")
        pages = paging.get("pagesFiltered", page)
        if type(pages) is not int or pages < 0:
            raise ValueError(f"{service} returned an invalid page count")
        if page >= pages:
            return rows
        request["page"] += 1


def _query_mast_observations(**criteria):
    """Query MAST Observations with a bounded per-request connect/read timeout and short retries.

    astroquery.mast's PortalAPI._request omits ``timeout=`` when delegating to
    ``BaseQuery._request``, which leaves ``requests`` at ``connect timeout=None``.
    On a 4-IP DNS cluster where a node drops SYN packets, an unbounded connect
    stalls for ~540 s before failing. Wrapping the session's default timeout to
    ``(MAST_CONNECT_TIMEOUT_S, MAST_TIMEOUT_S)`` caps each dropped connect and
    lets a short retry hit a healthy node in seconds.
    """
    import time

    import requests
    from astroquery.mast import Observations, conf

    from ..throttle import wait

    conf.timeout = MAST_TIMEOUT_S
    portal = getattr(Observations, "_portal_api_connection", None)
    session = getattr(portal, "_session", None)
    if session is not None and not getattr(session, "_cygnus_timeout_wrapped", False):
        orig_request = session.request

        def _bounded_request(method, url, *args, **kwargs):
            if kwargs.get("timeout") is None:
                kwargs["timeout"] = (MAST_CONNECT_TIMEOUT_S, MAST_TIMEOUT_S)
            return orig_request(method, url, *args, **kwargs)

        session.request = _bounded_request
        session._cygnus_timeout_wrapped = True

    last_exc = None
    for attempt in range(3):
        wait("mast.stsci.edu")
        try:
            return Observations.query_criteria(**criteria)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, TimeoutError) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc


def _discover_spoc_lcs(tic: int, max_products: int, t0_bjd: float | None = None) -> list[dict]:
    """Find exact SPOC 120-second products in the local index or CAOM.

    An epoch search joins the manifest holdings with the CAOM observation windows.
    CAOM bounds in MJD give an approximate sector-level preference for a BJD epoch.
    """
    import requests

    if max_products <= 0:
        return []
    try:
        indexed = lookup_spoc_lcs(tic, max_products, t0_bjd)
    except (OSError, sqlite3.Error):
        indexed = []
    if t0_bjd is None and len(indexed) >= max_products:
        return indexed
    criteria = {**SPOC_CAOM_FILTERS, "target_name": str(tic)}
    try:
        obs = query_mast_caom_get(criteria, columns="dataURL,t_min,t_max")
    except (requests.RequestException, ValueError):
        try:
            obs = _query_mast_observations(**criteria)
        except Exception:
            if indexed:
                return indexed[:max_products]
            raise
    products = {row["product_id"]: row for row in indexed}
    seen = set()
    epoch_mjd = None if t0_bjd is None else t0_bjd - 2400000.5
    for o in obs:
        uri = str(o["dataURL"])
        fn = uri.rsplit("/", 1)[-1]
        if not fn.endswith("-s_lc.fits") or not spoc_urls_for_product(fn) or fn in seen:
            continue
        _, sector, product_tic, *_ = fn.split("-")
        if int(product_tic) != int(tic):
            continue
        seen.add(fn)
        lo, hi = jnum(o["t_min"]), jnum(o["t_max"])
        covers = None if epoch_mjd is None or lo is None or hi is None or lo > hi else lo <= epoch_mjd <= hi
        products[fn] = {**products.get(fn, {}), "product_id": fn, "tic": tic, "sector": int(sector[1:]),
                        "data_uri": uri, "covers_known_epoch": covers}
    return sorted(products.values(), key=lambda row: (row["covers_known_epoch"] is not True,
                                                       row["covers_known_epoch"] is False, row["product_id"]))[:max_products]


def _read_lc(path, prod: dict):
    """Read a fetched product into the screen's light-curve shape, honouring its archive format.

    A pinned/discovered SPOC product keeps the exact old reader; anything from a
    non-MAST archive goes through the generic reader, which records which columns
    became SAP and PDCSAP.
    """
    fmt = prod.get("format") or "spoc_lc"
    if fmt in ("spoc_lc", "tess_lc") and prod.get("archive") in (None, "MAST"):
        try:
            return read_spoc(path)
        except ValueError:
            pass   # fall through to the generic reader
    return read_campaign_lc(path, fmt=fmt)


def _read_product(product: dict):
    return _read_lc(resolve(product["path"]), product)


def _discover_via_adapters(ctx, t: dict, opts: dict) -> list[dict]:
    """Discover products for one target from every archive named in ``opts['archives']``.

    Returns a flat list of product dicts ready for the fetch loop. Each names its
    archive and format so the download and read paths can dispatch correctly. An
    archive that cannot be queried is recorded as a note (not tested), never as an
    empty result.
    """
    from .archives import base as _base

    names = opts.get("archives")
    if not names:
        return []
    target = _base.Target.from_mapping({**t, **{k: opts.get(k) for k in
                                                 ("t0_bjd", "period_days", "depth_ppm", "duration_h") if opts.get(k) is not None}})
    out = []
    for name in names:
        try:
            adapter = _base.get(name)
        except KeyError:
            ctx.note(f"{t['name']}: archive adapter {name!r} {NOT_REGISTERED_NOTE}; skipped.")
            continue
        per = dict(opts.get("options", {}).get(name, {}))
        if not adapter.row_limited:
            # a product count; catalogue adapters read ``limit`` as a TOP row cap and keep their own default
            per.setdefault("limit", int(opts.get("max_products_per_target", 3)))
        try:
            refs = adapter.discover(target, **per)
        except _base.AdapterUnavailable as exc:
            ctx.note(f"{t['name']}/{name}: {UNAVAILABLE_NOTE} — {exc}")
            continue
        except Exception as exc:  # noqa: BLE001
            ctx.note(f"{t['name']}/{name}: {DISCOVERY_FAILED_NOTE} — {type(exc).__name__}: {exc}")
            continue
        row_cap = None
        if adapter.row_limited:
            row_cap = per.get("limit", inspect.signature(adapter.discover).parameters["limit"].default)
        for ref in refs:
            d = ref.as_dict()
            rows = (d.get("extra") or {}).get("rows")
            if row_cap is not None and isinstance(rows, list) and len(rows) >= int(row_cap):
                d["truncated"] = f"{len(rows)} rows returned = the TOP {row_cap} cap; the table may be incomplete"
                ctx.note(f"{t['name']}/{name}: {ref.product_id} hit the TOP {row_cap} row cap; the table may be incomplete.")
            # flatten the adapter's extra fields (inline rows, ZTF cone parameters, sector, ...) so the fetch
            # loop hands them back to adapter.fetch as ProductRef.extra, not nested one level deeper
            for k, v in d.pop("extra", {}).items():
                d.setdefault(k, v)
            d["target"] = t["name"]
            d["tic"] = t.get("tic")
            d["archive"] = ref.archive
            out.append(d)
    return out


def _fetch_product(ctx, p: dict, dirs: list[Path], max_bytes=None) -> tuple[str, dict] | None:
    """Locate or download one pinned/discovered product, verify it and register it in the ledger.

    Returns ``(product_id, entry)`` for a step's ``products`` map, or None when the product was skipped
    with a note (over the size gate, or an adapter that cannot deliver it). Shared by ``fetch_products``
    and ``fetch_independent``."""
    from cygnus.ingest.netio import fetch_to_file

    from .archives import base as _base

    pid = p["product_id"]
    archive = p.get("archive") or "MAST"
    max_bytes = int(max_bytes) if max_bytes else None
    if max_bytes is not None and p.get("size_bytes") and int(p["size_bytes"]) > max_bytes:
        ctx.note(f"{p.get('target') or pid}/{archive}: {pid} skipped before download — archive states "
                 f"{int(p['size_bytes'])} bytes > max_product_bytes {max_bytes}.")
        return None
    fmt = p.get("format") or "spoc_lc"
    # namespace scratch file names by archive so same-named products cannot collide
    fname = pid if archive == "MAST" else f"{archive}__{pid}"
    # an inline product is a query result carried by discovery: always rewrite it, so a cached file from an
    # earlier (different or truncated) query is never reused under the same name
    path = None if p.get("inline") else next((d / fname for d in dirs if (d / fname).is_file()), None)
    url = p.get("url") or (MAST_DOWNLOAD.format(pid=pid) if archive.upper() == "MAST" else None)
    source_url = url
    spoc_urls = spoc_urls_for_product(pid) if archive.upper() == "MAST" else []
    expected_sha256, expected_bytes = p.get("expected_sha256"), p.get("expected_bytes")
    cache = None
    fetched = False
    digest = size = None
    if path is None:
        if not p.get("inline") and os.environ.get("CYGNUS_CACHE_DISABLE") != "1":
            cache = _cache()
        if cache is not None:
            dest = ctx.scratch / fname
            try:
                if cache.materialize(dest, archive, pid, url=url, expected_sha256=expected_sha256,
                                     expected_bytes=expected_bytes, max_bytes=max_bytes) is not None:
                    path = dest
            except Exception:  # noqa: BLE001, S110 - Archive retrieval remains available after a cache error.
                pass
    if path is None:
        path = ctx.scratch / fname
        try:
            adapter = _base.get(archive.lower() if archive.lower() in _base.available() else archive)
        except KeyError:
            adapter = None
        if spoc_urls:
            source_url, download = fetch_spoc_product(spoc_urls, path, timeout_s=120, max_bytes=max_bytes,
                                                      expected_sha256=expected_sha256, expected_bytes=expected_bytes)
            if download.get("truncated"):
                ctx.note(f"{pid} exceeded the {max_bytes}-byte download cap. The partial product was removed.")
                return None
            digest, size = download["sha256"], download["bytes"]
        elif url and (archive.upper() == "MAST" or adapter is None):
            fetch_kwargs = {"timeout_s": 120, **({"max_bytes": max_bytes} if max_bytes is not None else {})}
            download = fetch_to_file(url, path, **fetch_kwargs)
            if download and download.get("truncated"):
                path.unlink(missing_ok=True)
                ctx.note(f"{pid} exceeded the {max_bytes}-byte download cap. The partial product was removed.")
                return None
        elif adapter is not None:
            extra = {k: v for k, v in p.items()
                     if k not in ("product_id", "url", "format", "expected_sha256", "description", "target")}
            options = {"max_bytes": max_bytes}
            try:
                inspect.signature(adapter.fetch).bind_partial(**options)
            except (TypeError, ValueError):
                options = {}
            try:
                adapter.fetch(_base.ProductRef(archive=archive, product_id=pid, url=url, format=fmt,
                                               expected_sha256=p.get("expected_sha256"), extra=extra),
                              path, timeout_s=120, **options)
            except _base.AdapterTruncated as exc:
                path.unlink(missing_ok=True)
                ctx.note(str(exc))
                return None
            except _base.AdapterUnavailable as exc:
                # e.g. observing routes (a request queue, nothing archived yet): a note, not a crash
                ctx.note(f"{p.get('target') or pid}/{archive}: {NOT_FETCHED_NOTE} — {exc}")
                return None
            if max_bytes is not None and path.is_file() and path.stat().st_size > max_bytes:
                path.unlink(missing_ok=True)
                ctx.note(f"{pid} exceeded the {max_bytes}-byte download cap. The oversized product was removed.")
                return None
        else:
            raise RuntimeError(f"{pid}: no URL and no adapter for archive {archive!r}")
        fetched = True
    if digest is None:
        digest, size = _sha256(path), path.stat().st_size
    if ((expected_sha256 and digest != expected_sha256.lower()) or
            (expected_bytes not in (None, "") and size != int(expected_bytes))):
        raise RuntimeError(f"{pid}: checksum/size mismatch (sha256 {digest}, {size} bytes); refusing to analyse")
    if fetched and cache is not None and not p.get("truncated"):
        try:
            cache.store(path, archive, pid, url=url, expected_sha256=expected_sha256)
        except Exception:  # noqa: BLE001, S110 - The download already passed its integrity checks.
            pass
    if not ctx.ledger_has_product(archive, pid):
        ctx.ledger.add_product(archive, pid, url=source_url, local_path=path,
                               checksum=digest, license_=p.get("license", "see DATA_SOURCES.md"),
                               extra={"campaign": ctx.campaign_id, "tic": p.get("tic"),
                                      "sector": p.get("sector"), "format": fmt})
    return pid, {"path": portable(path), "sha256": digest, "bytes": size, "fetched_now": fetched,
                "pinned": bool(p.get("expected_sha256")), "target": p.get("target"), "tic": p.get("tic"),
                "sector": p.get("sector"), "covers_known_epoch": p.get("covers_known_epoch"),
                "archive": archive, "format": fmt, "url": p.get("url"),
                "kind": p.get("kind") or _base.kind_for_format(fmt),
                "description": p.get("description", ""),
                **({"truncated": p["truncated"]} if p.get("truncated") else {})}


def step_fetch_products(ctx, params: dict) -> dict:
    """Locate or download each product, verify it, and register it in the ledger.

    Pinned products (``input.products`` with ``expected_sha256``) must match exactly. Products
    discovered from a target queue are recorded with the SHA-256 of their first retrieval. Products
    may come from any registered archive (``from_targets.archives``/``from_queue.archives``); MAST
    SPOC light curves keep their original discovery path when no archives are named.
    """
    from .archives import base as _base

    wanted = [dict(p) for p in ctx.spec.get("input", {}).get("products", [])]
    for p in wanted:
        p.setdefault("archive", "MAST")
        p.setdefault("format", "spoc_lc")
        p.setdefault("kind", _base.kind_for_format(p["format"]))
    q = params.get("from_queue")
    pool = []
    if q:
        pool += [(t, q) for t in ctx.result("target_queue")["queue"][: int(q.get("top", 5))]]
    ft = params.get("from_targets")
    if ft:
        pool += [(t, ft) for t in ctx.spec.get("targets", []) if t.get("tic") or ft.get("archives")]
    for t, opts in pool:
        # explicit archive selection goes through adapters; otherwise keep the MAST SPOC path
        if opts.get("archives"):
            found = _discover_via_adapters(ctx, t, opts)
            if not found:
                ctx.note(f"{t['name']}: no products discovered from archives {opts['archives']}.")
            wanted.extend(found)
        elif t.get("tic"):
            found = _discover_spoc_lcs(int(t["tic"]), int(opts.get("max_products_per_target", 2)), t.get("t0_bjd"))
            if not found:
                ctx.note(f"{t['name']}: no SPOC 120-s light curve found at MAST for TIC {t['tic']}.")
            for p in found:
                p["target"] = t["name"]
                p["archive"] = "MAST"
                p["format"] = "spoc_lc"
                p["kind"] = "lightcurve"
                wanted.append(p)
    from cygnus.config import scratch_dir

    # "scratch:<subdir>" keeps machine-specific paths out of committed specs
    dirs = [ctx.scratch] + [scratch_dir(d[8:]) if str(d).startswith("scratch:") else Path(d)
                            for d in params.get("search_dirs", [])]
    out = {}
    n_notes_before_fetch = len(ctx.notes)
    max_bytes = params.get("max_product_bytes")      # optional pre-download size gate (archives that state sizes)
    for p in wanted:
        got = _fetch_product(ctx, p, dirs, max_bytes)
        if got:
            out[got[0]] = got[1]
    if not out:
        detail = "; ".join(ctx.notes[-4:]) if ctx.notes else "no archives produced a product"
        # every archive answered and none holds a product: a documented exclusion. An archive that
        # could not be queried or fetched (an outage) is a failure, so a retry can still find data.
        outage = any(m in n for n in ctx.notes for m in (UNAVAILABLE_NOTE, DISCOVERY_FAILED_NOTE, NOT_FETCHED_NOTE, NOT_REGISTERED_NOTE))
        if outage or not pool or len(ctx.notes) > n_notes_before_fetch:
            raise RuntimeError(f"no products to analyse (none pinned, none discovered) — {detail}")
        note = "no products to analyse: none pinned and none found for the requested targets (" + detail + ")"
        ctx.note(note)
        ctx.check("Product integrity (SHA-256)", "not_tested", note)
        ctx.outcome = ("pipeline_check", None)   # a no-data target is a pipeline outcome, not a bound
        return {"products": {}, "lightcurve_products": [], "excluded": True, "exclusion": note}
    archives = sorted({v["archive"] for v in out.values()})
    # the residual screen needs a densely sampled series: an empty or sparse/irregular light curve
    # (e.g. a ZTF magnitude series of a bright star) stays a fetched product but is not screened
    min_usable = int(params.get("min_usable_cadences", 100))
    max_cadence = float(params.get("max_cadence_s", 1800.0))
    unsuitable = {}
    for pid, v in out.items():
        if v["kind"] != "lightcurve":
            continue
        try:
            lc = _read_lc(resolve(v["path"]), v)
            n_ok, cad = int(lc.usable.sum()), float(lc.cadence_s)
            why = (f"{n_ok} usable cadence(s) < {min_usable}" if n_ok < min_usable else
                   f"cadence {cad:.0f} s > {max_cadence:.0f} s (sparse/irregular sampling; the contiguous-cadence "
                   "screen does not apply)" if cad > max_cadence else None)
            v["screen_suitability"] = {"usable_cadences": n_ok, "cadence_s": cad, "screenable": why is None,
                                       **({"reason": why} if why else {})}
        except Exception as exc:  # noqa: BLE001 - an unreadable product is reported, not screened
            why = f"unreadable as a light curve: {type(exc).__name__}: {str(exc)[:160]}"
            v["screen_suitability"] = {"screenable": False, "reason": why}
        if why:
            unsuitable[pid] = why
            ctx.note(f"{pid}: not screened — {why}.")
    lightcurves = [pid for pid, v in out.items() if v["kind"] == "lightcurve" and pid not in unsuitable]
    if any(v["kind"] == "lightcurve" for v in out.values()):
        ctx.check("Light-curve suitability for the residual screen", "passed" if not unsuitable else "inconclusive",
                  f"{len(lightcurves)} light curve(s) screenable"
                  + (f"; {len(unsuitable)} excluded: " + "; ".join(f"{k}: {w}" for k, w in list(unsuitable.items())[:3])
                     if unsuitable else ""))
    ctx.check("Product integrity (SHA-256)", "passed",
              f"{len(out)} product(s) from {', '.join(archives)} verified; pinned checksums matched"
              if any(v["pinned"] for v in out.values())
              else f"{len(out)} product(s) from {', '.join(archives)} checksummed at first retrieval")
    if not lightcurves:
        ctx.note("No light-curve product was retrieved; only image/table/text products are available to screen."
                 if not any(v["kind"] == "lightcurve" for v in out.values()) else
                 "Every retrieved light curve was unsuitable for the residual screen (reasons above); none was screened.")
    return {"products": out, "lightcurve_products": lightcurves}


def _lightcurve_products(ctx) -> dict[str, dict]:
    """The fetched products that are analysable time series, keyed by product id.

    Image, table and text products are context only; the screen steps never try to
    read them as light curves. Falling back to all products keeps old specs, whose
    entries predate the ``kind`` field, working.
    """
    prods = ctx.result("fetch_products")["products"]
    lc = ctx.optional_result("fetch_products", {}).get("lightcurve_products")
    if lc is None:
        return prods
    return {pid: prods[pid] for pid in lc if pid in prods}


# ------------------------------------------------------------------ veto windows
def group_entries(entries: list[dict], n_windows: int, *, single_channel: bool = False) -> list[dict]:
    """Merge overlapping entries and report the channels that support each event."""
    return native._group_entries(entries, n_windows, single_channel=single_channel, multi=True)

# ------------------------------------------------------------------ residual screen
def step_residual_screen(ctx, params: dict) -> dict:
    return native._residual_screen(ctx, params, _lightcurve_products, _read_product, multi=True)

# ------------------------------------------------------------------ BLS recovery
def step_bls_recovery(ctx, params: dict) -> dict:
    return native._bls_recovery(ctx, params, _read_product)

# ------------------------------------------------------------------ calibration (null + injection–recovery)
def step_calibrate_screen(ctx, params: dict) -> dict:
    return native._calibrate_screen(ctx, params, _lightcurve_products, _read_product, multi=True)

# ------------------------------------------------------------------ positive control: the catalogued signal
def step_known_signal_recovery(ctx, params: dict) -> dict:
    return native._known_signal_recovery(ctx, params, _lightcurve_products, _read_product, multi=True)

# ------------------------------------------------------------------ repeat events and period aliases
def step_period_aliases(ctx, params: dict) -> dict:
    return native._period_aliases(ctx, params, _lightcurve_products, _read_product, multi=True)

# ------------------------------------------------------------------ prior art
# ------------------------------------------------------------------ target queue
# ------------------------------------------------------------------ context products
def step_context_products(ctx, params: dict) -> dict:
    """Record the non-light-curve products a multi-archive fetch retrieved.

    A campaign that names several archives usually gets context as well as time
    series: Gaia neighbours, a SkyView/Legacy cutout, NED matches. Those are read
    (so a malformed file is caught) and summarised — row counts, image shapes,
    byte sizes — but they are never screened as light curves. Writes
    ``context.json``; the check is ``not_tested`` when the campaign fetched no
    context products, rather than ``passed`` on an empty set.
    """
    from .readers import read_product

    prods = ctx.result("fetch_products")["products"]
    others = {pid: p for pid, p in prods.items() if p.get("kind") != "lightcurve"}
    out = {}
    for pid, p in others.items():
        entry = {"archive": p["archive"], "format": p["format"], "kind": p.get("kind"),
                 "description": p.get("description", ""), "bytes": p.get("bytes"), "sha256": p.get("sha256")}
        try:
            obj = read_product(resolve(p["path"]), fmt=p["format"])
            if isinstance(obj, dict) and "rows" in obj:
                entry.update({"n_rows": int(obj["rows"] if isinstance(obj["rows"], int) else len(obj["rows"])),
                              "columns": [str(c) for c in obj.get("columns", [])][:20]})
            elif isinstance(obj, dict) and "shape" in obj:
                entry.update({"image_shape": [int(s) for s in obj["shape"]]})
                phot = _cutout_photometry(ctx, pid, obj, float(params.get("aperture_arcsec", 5.0)))
                if phot:
                    entry["photometry"] = phot
                    for b in phot.get("bands", []):
                        if b.get("mag") is not None:
                            ctx.measure("cutout_aperture_mag", b["mag"], unit="mag",
                                        method=f"{b['band']}: {phot['aperture_arcsec']:g}\" aperture, annulus sky; {b['zeropoint']}",
                                        products=[pid])
            elif isinstance(obj, dict) and "text" in obj:
                entry.update({"text_bytes": len(obj["text"])})
            else:
                entry.update({"object": type(obj).__name__})
        except Exception as exc:  # noqa: BLE001 - a context product that will not read is recorded as such
            entry["read_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        out[pid] = entry
        ctx.measure("context_product_bytes", int(p.get("bytes") or 0), unit="byte",
                    method="fetched context product size", products=[pid])
    (ctx.outdir / "context.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    if others:
        kinds = sorted({v["kind"] for v in others.values()})
        errs = [pid for pid, v in out.items() if "read_error" in v]
        ctx.check("Context products read", "passed" if not errs else "inconclusive",
                  f"{len(others)} non-light-curve product(s) ({', '.join(kinds)}) recorded in context.json"
                  + (f"; {len(errs)} failed to read: {', '.join(errs[:3])}" if errs else ""))
    else:
        ctx.check("Context products read", "not_tested", "the campaign fetched no non-light-curve products")
    return {"products": out, "file": ctx.rel(ctx.outdir / "context.json")}


def _cutout_photometry(ctx, pid: str, img: dict, aperture_arcsec: float) -> dict | None:
    """Aperture photometry of the target on an image cutout with a celestial WCS.

    Magnitudes only where the header states a zero point (Legacy Survey/SDSS nanomaggies, 2MASS
    MAGZP); otherwise instrumental counts. A 3-D cutout (one plane per band, as Legacy Survey
    returns) is measured plane by plane, named from ``BAND<i>`` keywords when present. Colours are
    formed only between calibrated bands of the same product.
    """
    import numpy as np

    from . import measures as _m

    wcs, data, hdr = img.get("wcs"), np.asarray(img["data"], float), img["header"]
    tgt = _target_for(ctx, pid) or next((t for t in ctx.spec.get("targets", []) if t.get("ra_deg") is not None), None)
    if tgt is None:
        return None
    if wcs is None:
        return {"measured": False, "reason": img.get("wcs_note") or "no celestial WCS"}
    x, y = (float(v) for v in wcs.celestial.world_to_pixel_values(float(tgt["ra_deg"]), float(tgt["dec_deg"])))
    try:
        from astropy.wcs.utils import proj_plane_pixel_scales

        scale = float(np.mean(np.abs(proj_plane_pixel_scales(wcs.celestial))) * 3600)   # arcsec per pixel (plain degrees)
    except Exception:  # noqa: BLE001
        return {"measured": False, "reason": "pixel scale unreadable from the WCS"}
    r = aperture_arcsec / scale
    zp, zp_note = _m.image_zeropoint(hdr)
    planes = [data] if data.ndim == 2 else list(data) if data.ndim == 3 else []
    bands = []
    for i, plane in enumerate(planes):
        name = str(hdr.get(f"BAND{i}", "")).strip() or (str(hdr.get("FILTER", "")).strip() if len(planes) == 1 else f"plane{i}")
        ph = _m.aperture_photometry(plane, x, y, r, 2.5 * r, 4 * r)
        b = {"band": name or "unnamed", **ph, "zeropoint": zp_note, "mag": None}
        if ph.get("measured") and zp is not None and ph["flux"] > 0:
            b["mag"] = zp - 2.5 * math.log10(ph["flux"])
            b["mag_err"] = 1.0857 * ph["flux_err_sky"] / ph["flux"] if ph["flux_err_sky"] else None
        bands.append(b)
    cal = [b for b in bands if b["mag"] is not None]
    colours = {f"{a['band']}-{c['band']}": a["mag"] - c["mag"] for i, a in enumerate(cal) for c in cal[i + 1:]}
    return {"measured": any(b.get("measured") for b in bands), "target_pixel_xy": [x, y], "pixel_scale_arcsec": scale,
            "aperture_arcsec": aperture_arcsec, "bands": bands, "colours": colours,
            "caveat": "blended light inside the aperture is included; no aperture correction"}


# ------------------------------------------------------------------ per-source checks
def _aggregate_state(states: list[str]) -> str:
    if not states:
        return "not_tested"
    for s in ("failed", "inconclusive", "not_tested"):
        if s in states:
            return s
    return "passed"


def step_source_checks(ctx, params: dict) -> dict:
    """Run each archive adapter's own checks on its fetched products.

    This is where per-source vetting lives: Gaia returns astrometric fidelity
    flags, MAST its quality-flag census, MPC the observation count from its data
    API, catalogue adapters the nearest match, image archives the finite-pixel and
    background census. One check per archive is written to the sky record; the full
    per-product detail goes to ``source_checks.json``. An archive with no
    registered adapter, or a check that raises, is recorded as not tested or
    inconclusive — never passed.
    """
    from .archives import base as _base

    prods = ctx.result("fetch_products")["products"]
    out: dict[str, list[dict]] = {}
    by_archive: dict[str, list[str]] = {}
    for pid, p in prods.items():
        archive = p.get("archive") or "MAST"
        fmt = p.get("format") or "spoc_lc"
        try:
            adapter = _base.get(archive.lower() if archive.lower() in _base.available() else archive)
        except KeyError:
            checks = [{"name": f"{archive} adapter", "state": "not_tested", "note": "no adapter registered"}]
        else:
            target = _target_for(ctx, pid)
            tgt = _base.Target.from_mapping(target) if target else None
            ref = _base.ProductRef(archive=archive, product_id=pid, url=p.get("url"), format=fmt,
                                   kind=p.get("kind") or _base.kind_for_format(fmt),
                                   expected_sha256=p.get("sha256"))
            try:
                checks = [c.as_dict() for c in adapter.source_checks(tgt, ref, resolve(p["path"]), p)]
            except Exception as exc:  # noqa: BLE001
                checks = [{"name": f"{archive} source checks", "state": "inconclusive",
                           "note": f"{type(exc).__name__}: {str(exc)[:200]}"}]
        if p.get("truncated"):
            checks.append({"name": f"{archive} row cap", "state": "inconclusive", "note": p["truncated"]})
        out[pid] = checks
        by_archive.setdefault(archive, []).extend(c["state"] for c in checks)
        for c in checks:
            ctx.measure("source_check", c["state"], method=f"{archive}: {c['name']}", products=[pid], notes=c.get("note"))
    (ctx.outdir / "source_checks.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    for archive, states in sorted(by_archive.items()):
        state = _aggregate_state(states)
        n_pass = sum(1 for s in states if s == "passed")
        failing = [f"{pid}:{c['name']}" for pid, cs in out.items() for c in cs
                   if c["state"] != "passed" and (prods[pid].get("archive") or "MAST") == archive]
        ctx.check(f"Source checks ({archive})", state,
                  f"{n_pass}/{len(states)} passed"
                  + (f"; non-passing: {', '.join(failing[:4])}" if failing else ""))
    return {"products": out, "file": ctx.rel(ctx.outdir / "source_checks.json")}


# ------------------------------------------------------------------ astrometric vetting (Gaia NSS)
def step_astrometric_vetting(ctx, params: dict) -> dict:
    """Cross-match every campaign target against Gaia DR3 NSS two-body solutions.

    This is source-scientific vetting rather than an integrity check: a significant
    NSS solution means the companion is already known to Gaia, which refutes a
    new-unseen-companion hypothesis for that target (state ``failed``). No solution
    is reported ``inconclusive`` — Gaia sensitivity is incomplete, so absence is not
    proof of a single star. Writes ``nss.json``; unavailable Gaia is ``not_tested``.
    """
    from . import nss as _nss
    from .archives import base as _base

    radius = float(params.get("radius_arcsec", 5.0))
    sig_min = float(params.get("significance_min", 5.0))
    max_sol = int(params.get("max_solutions", 10))
    out: dict[str, dict] = {}
    states: list[str] = []
    for t in ctx.targets():
        target = _base.Target.from_mapping(t)
        try:
            res = _nss.nss_vetting(_base.get("gaia"), target, radius_arcsec=radius, significance_min=sig_min,
                                   max_solutions=max_sol)
        except _base.AdapterUnavailable as exc:
            res = {"state": "not_tested", "note": f"Gaia unavailable: {exc}", "solutions": [], "nss_solutions": 0}
        except Exception as exc:  # noqa: BLE001
            res = {"state": "not_tested", "note": f"{type(exc).__name__}: {str(exc)[:200]}",
                   "solutions": [], "nss_solutions": 0}
        out[t["name"]] = res
        states.append(res["state"])
        if res.get("nss_solutions"):
            ctx.measure("nss_solutions", res["nss_solutions"], unit="count",
                        method="Gaia DR3 nss_two_body_orbit cross-match", notes=res.get("note"))
        if res.get("top_mass_function_msun") is not None:
            ctx.measure("nss_spectroscopic_mass_function", res["top_mass_function_msun"], unit="Msun",
                        method="f(M) = P K1^3 (1-e^2)^1.5 / (2 pi G) from NSS period, K1 and e")
    (ctx.outdir / "nss.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    ids = []
    for name, r in out.items():
        m = r.get("target_match")
        if not m:
            ids.append(("not_tested", f"{name}: no Gaia DR3 source matched"))
            continue
        dg = m.get("min_delta_g_to_others")
        ids.append(("passed" if m.get("identification") == "unique" else "inconclusive",
                    f"{name}: Gaia DR3 {m['source_id']} at {m['sep_arcsec']:.2f}\", G {m.get('phot_g_mean_mag')}; "
                    f"{m['n_sources_in_radius']} source(s) within {radius:g}\""
                    + (f", nearest other ΔG {dg:.2f}" if dg is not None else "")))
    ctx.check("Target-to-Gaia source identification", _aggregate_state([st for st, _ in ids]),
              "; ".join(n for _, n in ids)[:900])
    state = _aggregate_state(states)
    ctx.check("Gaia NSS astrometric vetting", state,
              "; ".join(f"{name}: {r['note']}" for name, r in out.items())[:900])
    return {"targets": out, "file": ctx.rel(ctx.outdir / "nss.json")}


STEPS: dict[str, Callable[[Any, dict], dict]] = {
    "target_queue": step_target_queue,
    "fetch_products": step_fetch_products,
    "context_products": step_context_products,
    "source_checks": step_source_checks,
    "astrometric_vetting": step_astrometric_vetting,
    "calibrate_screen": step_calibrate_screen,
    "residual_screen": step_residual_screen,
    "bls_recovery": step_bls_recovery,
    "known_signal_recovery": step_known_signal_recovery,
    "period_aliases": step_period_aliases,
    "prior_art": step_prior_art,
}

from .measure_steps import MEASURE_STEPS  # noqa: E402 - the measure steps import helpers defined above

STEPS.update(MEASURE_STEPS)
