"""Finite public-archive scouting and bounded acquisition before scientific T0.

Use ``python -m cygnus.cloud sources/scout/acquire``. Discovery, access, file
integrity, source identity and scientific eligibility are separate evidence.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from contextlib import contextmanager
from copy import copy, deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from .cloud import FROZEN, _scratch_size, code_identity, digest, inside, supervise
from .config import scratch_dir
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc

CATALOGUES = {"gaia", "vizier", "simbad", "ned", "irsa", "exoarchive"}
PRODUCT_SOURCES = {"mast", "skyview", "legacysurvey", "eso"}
DEFAULT_SOURCES = sorted(CATALOGUES | PRODUCT_SOURCES | {"koa", "skybot", "horizons", "sbdb", "mpc"})
BOOTSTRAP_SOURCES = ("exoarchive", "gaia", "mast")
_BOOTSTRAP_ARCHIVES = {"gaia_nss": "gaia", "exofop_ctoi": "mast", "kepler_koi": "mast"}
MAST_TRANSIT_FORMATS = ("spoc_lc", "kepler_lc", "k2_lc")
_ATTEMPTS_LOCK = threading.Lock()


def _cache():
    try:
        from cygnus import cache
        return cache
    except ImportError:
        return None


def inventory():
    """Explicit implementation coverage; historical verification tags are not health probes."""
    from .multi.archives.base import all_adapters
    result = {}
    for name, adapter in all_adapters().items():
        if name in CATALOGUES:
            mode, reason = "catalogue", "bounded catalogue rows; source IDs remain distinct across catalogues"
        elif name in PRODUCT_SOURCES:
            mode, reason = "products", "public product discovery/download; availability and integrity checked per product"
        elif name == "koa":
            mode, reason = "metadata", "HIRES metadata table; raw/calibration retrieval is a separate specialist route"
        elif name in {"horizons", "sbdb", "mpc", "skybot"}:
            mode, reason = "context", "requires a named solar-system object or an explicit UTC observation epoch"
        elif "earth_observation" in adapter.capabilities_list():
            mode, reason = "outside_scope", "Earth-observation/AOI service; not a sky-target archive; account routes are not wired here"
        else:
            mode, reason = "manual", "reachability/viewer/observing route, not automatic archived sky-product retrieval"
        result[name] = {"mode": mode, "reason": reason, "description": adapter.description}
    for name, reason in {
        "esasky": "browser/multi-mission viewer; use archive-backed downloads, never disable TLS",
        "esa_jwst": "separate mirror adapter absent; public JWST products use the canonical MAST route",
        "aladin": "viewer; catalogue data use VizieR/SIMBAD, images use their source archives",
        "aws_open_eo": "Earth-observation bucket/AOI route, outside astronomical sky-target scope",
        "space_track": "account-based satellite element service; no anonymous download adapter",
        "proposal_time": "new observing proposals/requests require specific user authorization",
    }.items():
        result[name] = {"mode": "manual", "reason": reason, "description": reason}
    return result


def normalize_config(value):
    c = deepcopy(value)
    allowed = {"schema", "sources", "bootstrap_source", "bootstrap_top", "field_limit", "target_limit", "rows_per_catalogue",
               "products_per_source", "cone_arcsec", "max_jobs", "budget", "fields", "solar_objects",
               "epoch_utc", "observer", "mast_collections"}
    if c.get("schema") != "cygnus.scout/1" or set(c) - allowed:
        raise ValueError("invalid scouting configuration schema/keys")
    defaults = {"sources": DEFAULT_SOURCES, "bootstrap_source": "auto", "bootstrap_top": 100, "field_limit": 1, "target_limit": 3,
                "rows_per_catalogue": 10, "products_per_source": 2, "cone_arcsec": 60., "max_jobs": 100,
                "fields": [], "solar_objects": [], "mast_collections": ["TESS", "Kepler", "K2", "HST", "JWST"]}
    for k, v in defaults.items():
        c.setdefault(k, v)
    for k, maximum in {"bootstrap_top": 1000, "field_limit": 10, "target_limit": 20,
                       "rows_per_catalogue": 100, "products_per_source": 10, "max_jobs": 500}.items():
        if type(c[k]) is not int or not 1 <= c[k] <= maximum:
            raise ValueError(f"{k} must be a positive bounded integer (maximum {maximum})")
    if type(c["cone_arcsec"]) not in (int, float) or not math.isfinite(c["cone_arcsec"]) or not 0 < c["cone_arcsec"] <= 3600:
        raise ValueError("cone_arcsec must be finite and within (0,3600]")
    if (not isinstance(c["sources"], list) or not c["sources"] or len(set(c["sources"])) != len(c["sources"]) or
            set(c["sources"]) - set(inventory())):
        raise ValueError("unknown/duplicate source selection")
    if not set(c["mast_collections"]) <= {"TESS", "Kepler", "K2", "HST", "JWST"}:
        raise ValueError("unsupported MAST collection")
    budget = {"scratch_mb": 512, "product_mb": 32, "job_seconds": 180, "run_seconds": 1800, "min_free_mb": 1024,
              **c.get("budget", {})}
    if set(budget) != {"scratch_mb", "product_mb", "job_seconds", "run_seconds", "min_free_mb"} or any(
            type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in budget.values()):
        raise ValueError("scout budget must have finite positive fields")
    if budget["product_mb"] > budget["scratch_mb"]:
        raise ValueError("per-product budget exceeds total scratch budget")
    c["budget"] = budget
    if not isinstance(c["fields"], list) or len(c["fields"]) > c["field_limit"]:
        raise ValueError("too many explicit sky fields")
    for f in c["fields"]:
        if not f.get("name") or not f.get("position_source") or not coordinates(f.get("ra_deg"), f.get("dec_deg")):
            raise ValueError("fields need valid degrees and declared source provenance")
    bootstrap_source = c["bootstrap_source"]
    if bootstrap_source not in ("auto", *BOOTSTRAP_SOURCES, *_BOOTSTRAP_ARCHIVES):
        raise ValueError("unsupported bootstrap_source")
    if not c["fields"]:
        if not set(BOOTSTRAP_SOURCES).intersection(c["sources"]):
            raise ValueError("empty fields require an enabled ExoArchive, Gaia or MAST bootstrap source")
        archive = _BOOTSTRAP_ARCHIVES.get(bootstrap_source, bootstrap_source)
        if archive != "auto" and archive not in c["sources"]:
            raise ValueError(f"bootstrap_source {bootstrap_source} requires {archive} in sources")
    if not isinstance(c["solar_objects"], list) or len(c["solar_objects"]) > 10 or any(
            not isinstance(s, str) or not s.strip() or len(s) > 80 for s in c["solar_objects"]):
        raise ValueError("solar_objects must be a bounded list of exact designations")
    if c.get("epoch_utc"):
        from datetime import datetime
        stamp = datetime.fromisoformat(c["epoch_utc"].replace("Z", "+00:00"))
        if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
            raise ValueError("SkyBoT epoch must explicitly be UTC")
        if not re.fullmatch(r"[A-Za-z0-9]{3}", c.get("observer", "500")):
            raise ValueError("observer must be an explicit IAU/MPC code")
    return c


def coordinates(ra, dec):
    if isinstance(ra, bool) or isinstance(dec, bool):
        return False
    try:
        return math.isfinite(float(ra)) and math.isfinite(float(dec)) and 0 <= float(ra) < 360 and -90 <= float(dec) <= 90
    except (ValueError, TypeError):
        return False


def _bootstrap_exoarchive(config, fetch):
    from requests import RequestException

    from . import targets as toi

    query = (f"SELECT TOP {config['bootstrap_top']} {', '.join(toi.TOI_COLUMNS)} FROM toi "
             "WHERE tfopwg_disp IN ('PC','APC') AND pl_tranmid IS NOT NULL AND st_tmag IS NOT NULL "
             "ORDER BY st_tmag ASC, toi ASC")
    endpoint = toi.EXO_TAP
    position_source = "NASA Exoplanet Archive TOI table"
    epoch = "J2015.5"
    queries = [{"endpoint": endpoint, "query": query, "retrieved_utc": now_utc()}]
    try:
        rows = (fetch or toi._fetch)(query)
    except (RequestException, OSError, RuntimeError) as exc:
        queries[0]["error"] = f"{type(exc).__name__}: {exc}"
        if not toi._is_outage_error(exc):
            return _bootstrap_unavailable(queries, exc)
        endpoint, query = toi.EXOFOP_TOI_URL, toi.EXOFOP_TOI_QUERY
        position_source = "ExoFOP-TESS public TOI CSV"
        epoch = "unverified"
        queries.append({"endpoint": endpoint, "query": query, "retrieved_utc": now_utc()})
        try:
            mirror_rows = toi.fetch_exofop_tois()
        except (RequestException, OSError, RuntimeError, ValueError) as mirror_exc:
            queries[-1]["error"] = f"{type(mirror_exc).__name__}: {mirror_exc}"
            return _bootstrap_unavailable(queries, mirror_exc)
        endpoint, query, stamp = toi.exofop_receipt(mirror_rows)
        queries[-1].update(endpoint=endpoint, query=query, retrieved_utc=stamp)
        rows = sorted(
            (row for row in mirror_rows if row.get("tfopwg_disp") in ("PC", "APC")
             and toi._f(row.get("pl_tranmid")) is not None and toi._f(row.get("st_tmag")) is not None),
            key=lambda row: (float(row["st_tmag"]), toi._f(row.get("toi")) or math.inf),
        )[:config["bootstrap_top"]]
    if len(queries) == 1:
        queries[-1]["retrieved_utc"] = now_utc()
    stamp = queries[-1]["retrieved_utc"]
    valid, excluded = [], []
    for row in rows:
        try:
            if (not re.fullmatch(r"\d+\.\d+", str(row.get("toi", ""))) or int(float(row["tid"])) <= 0 or
                    float(row.get("pl_trandurh") or 0) < 0 or float(row.get("pl_trandep") or 0) < 0):
                raise ValueError("invalid identity, duration or depth")
            valid.append(row)
        except (ValueError, TypeError, KeyError, OverflowError):
            excluded.append({"name": f"TOI-{row.get('toi', 'unusable row')}", "reason": "invalid catalogue identity/duration/depth"})
    # The native ranking is applied only within this declared brightness-limited sample.
    result = toi.build_queue({"top": config["bootstrap_top"]}, fetch=lambda q: valid)
    targets = []
    from .multi.scaffold import slug_for
    for row in result["queue"]:
        if slug_for(row["name"]) in FROZEN or not coordinates(row["ra_deg"], row["dec_deg"]):
            excluded.append({"name": row["name"], "reason": "frozen/retracted target or unusable coordinates"})
            continue
        targets.append({**row, "source": "exoarchive", "source_id": row["name"], "route": "transit",
                        "frame": "ICRS", "position_epoch": epoch, "position_source": position_source,
                        "catalogue_endpoint": endpoint, "catalogue_query": query, "catalogue_retrieved_utc": stamp})
    excluded += [{"name": n, "reason": why} for n, why in result["unranked"]]
    return {"state": "answered" if rows else "answered_empty", "targets": targets, "products": [],
            "excluded": excluded, "queries": queries, "raw_rows": rows,
            "selection": "Ranked the brightness-limited TOI sample by the native heuristic.",
            "note": "Selected ExoFOP CSV rows locally after the TAP request failed." if len(queries) > 1 else None}


_bootstrap = _bootstrap_exoarchive


def _bootstrap_unavailable(queries, exc):
    return {"state": "unavailable", "targets": [], "products": [], "excluded": [], "queries": queries,
            "error": f"{type(exc).__name__}: {exc}"}


def fetch_kepler_kois(top: int = 100, *, fetch=None) -> dict:
    """Read a bounded selection from the NASA Exoplanet Archive's cumulative KOI table."""
    from .targets import EXO_TAP

    if type(top) is not int or not 1 <= top <= 1000:
        raise ValueError("KOI pool size must be an integer from 1 to 1000")
    columns = ("kepid", "kepoi_name", "koi_disposition", "koi_period", "koi_time0bk", "ra", "dec")
    query = f"SELECT TOP {top} {', '.join(columns)} FROM cumulative ORDER BY kepid, kepoi_name"
    if fetch is None:
        response = _job_adapter("exoarchive").http_get(EXO_TAP, params={"query": query, "format": "csv"}, timeout=12.0)
        response.raise_for_status()
        stamp = now_utc()
        reader = csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")))
        if not set(columns) <= set(reader.fieldnames or ()):
            raise ValueError("Kepler cumulative KOI response is missing requested columns")
        rows = list(reader)
        if any(None in row or any(row[key] is None for key in columns) for row in rows):
            raise ValueError("Kepler cumulative KOI response contains an incomplete row")
    else:
        rows = fetch(query)
        stamp = now_utc()
    return {"endpoint": EXO_TAP, "query": query, "retrieved_utc": stamp, "rows": rows[:top]}


def fetch_spoc_pool(sectors, *, db_path=None, toi_tics=(), min_sectors: int = 1) -> dict:
    """Index the official SPOC sector manifests and select TICs with repeat coverage as requested."""
    from .multi.archives.base import AdapterUnavailable

    try:
        from . import spoc_index
    except ImportError as exc:
        # Missing dependencies inside an installed index should surface as their original error.
        if exc.name not in (__package__, f"{__package__}.spoc_index"):
            raise
        raise AdapterUnavailable("TESS SPOC manifest pools require cygnus.spoc_index") from exc
    if type(min_sectors) is not int or min_sectors < 1:
        raise ValueError("min_sectors must be a positive integer")
    counts = spoc_index.fetch_and_index_sectors(sectors, db_path=db_path)
    if not counts:
        raise ValueError("select at least one TESS sector manifest")
    # Existing indexes can hold other sectors. Count only holdings requested for this pool.
    import sqlite3
    from contextlib import closing

    path = Path(db_path) if db_path is not None else scratch_dir("indexes") / "spoc_lc.sqlite"
    excluded = {int(tic) for tic in toi_tics}
    placeholders = ",".join("?" for _ in counts)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30.0)) as db:
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("BEGIN DEFERRED")
        try:
            tics = [tic for (tic,) in db.execute(
                f"SELECT tic FROM products WHERE sector IN ({placeholders}) GROUP BY tic "
                "HAVING COUNT(DISTINCT sector) >= ? ORDER BY tic", (*counts, min_sectors),
            ) if tic not in excluded]
            manifests = [dict(zip(("sector", "endpoint", "retrieved_utc", "sha256"), row)) for row in db.execute(
                f"SELECT sector, url, retrieved_utc, sha256 FROM manifests WHERE sector IN ({placeholders}) ORDER BY sector",
                tuple(counts),
            )]
        finally:
            db.rollback()
    return {"tics": tics, "sector_counts": counts, "manifests": manifests}


def _bootstrap_public_pool(config, fetch):
    from .targets import (
        EXO_TAP,
        EXOFOP_CTOI_URL,
        _tic_id,
        exofop_receipt,
        fetch_exofop_ctois,
    )

    source = config["bootstrap_source"]
    ctoi = source == "exofop_ctoi"
    top = config["bootstrap_top"]
    endpoint = EXOFOP_CTOI_URL if ctoi else EXO_TAP
    try:
        if ctoi:
            rows = fetch_exofop_ctois(fetch=fetch, unpromoted_only=True)
            endpoint, query, stamp = exofop_receipt(rows, endpoint)
        else:
            receipt = fetch_kepler_kois(top, fetch=fetch)
            rows = receipt.pop("rows")
            query, stamp = receipt["query"], receipt["retrieved_utc"]
    except (OSError, RuntimeError, ValueError) as exc:
        return _bootstrap_unavailable([{"endpoint": endpoint, "retrieved_utc": now_utc()}], exc)
    query_receipt = {"endpoint": endpoint, "query": query, "retrieved_utc": stamp}
    if ctoi:
        query_receipt["selection"] = "Blank Promoted to TOI in ExoFOP CSV order"
    targets, excluded, raw_rows = [], [], []
    seen = set()
    id_key, name_key = ("tid", "ctoi") if ctoi else ("kepid", "kepoi_name")
    for row in rows:
        raw_rows.append(row)
        sid = _tic_id(row.get(id_key))
        name = row.get(name_key)
        if not sid or not name or not coordinates(row.get("ra"), row.get("dec")):
            excluded.append({"name": name, "reason": "Source row has an invalid identifier or coordinates."})
            continue
        if sid in seen:
            continue
        seen.add(sid)
        targets.append({"name": f"TIC {sid}" if ctoi else f"kplr{sid:09d}", "source": source,
                        "source_id": str(sid), "tic" if ctoi else "kic": sid,
                        "ra_deg": float(row["ra"]), "dec_deg": float(row["dec"]), "frame": "ICRS",
                        "position_epoch": "unverified", "source_row": row.get("source_row", row),
                        "position_source": "ExoFOP-TESS CTOI CSV" if ctoi else "NASA Exoplanet Archive cumulative KOI table",
                        "route": "blind_transit", "catalogue_endpoint": endpoint, "catalogue_query": query,
                        "catalogue_retrieved_utc": stamp})
        if len(targets) == top:
            break
    return {"state": "answered" if rows else "answered_empty", "targets": targets, "products": [],
            "excluded": excluded, "queries": [query_receipt], "raw_rows": raw_rows}


def _gaia_bootstrap_rows(config, fetch, query, *, source, route, required, optional):
    from requests import RequestException

    from .multi.archives.astronomy import GAIA_TAP
    from .targets import _f

    endpoint = f"{GAIA_TAP}/sync"
    try:
        if source == "gaia_nss":
            from .nss_cloud import _fetch_rows

            rows, endpoint, query, stamp = _fetch_rows(query, fetch, adapter=_job_adapter("gaia"))
        else:
            rows = fetch(query) if fetch is not None else _job_adapter("gaia").tap_csv(endpoint, query)
            stamp = now_utc()
        rows = rows[:config["bootstrap_top"]]
    except (RequestException, OSError, RuntimeError, ValueError) as exc:
        return _bootstrap_unavailable([{"endpoint": endpoint, "query": query, "retrieved_utc": now_utc()}], exc)
    queries = [{"endpoint": endpoint, "query": query, "retrieved_utc": stamp}]
    targets, excluded = [], []
    for row in rows:
        sid = str(row.get("source_id", "")).strip()
        name = f"Gaia DR3 {sid}"
        ra, dec = row.get("ra"), row.get("dec")
        values = {key: _f(row.get(key)) for key in (*required, *optional)}
        if (not re.fullmatch(r"[1-9][0-9]*", sid) or not coordinates(ra, dec)
                or any(values[key] is None for key in required)):
            excluded.append({"name": name, "reason": "Gaia row has an invalid ID, position or required measurement."})
            continue
        targets.append({"name": name, "source": source, "source_id": name, "gaia_dr3_id": sid,
                        "ra_deg": float(ra), "dec_deg": float(dec), "frame": "ICRS",
                        "position_source": "Gaia DR3 ICRS J2016.0", "epoch": "J2016.0", "position_epoch": "J2016.0",
                        "route": route, "source_row": row, **values,
                        "catalogue_endpoint": endpoint, "catalogue_query": query, "catalogue_retrieved_utc": stamp})
    return {"state": "answered" if rows else "answered_empty", "targets": targets, "products": [],
            "excluded": excluded, "queries": queries, "raw_rows": rows}


def _bootstrap_gaia(config, fetch):
    query = (f"SELECT TOP {config['bootstrap_top']} source_id, ra, dec, parallax, phot_g_mean_mag, ruwe "
             "FROM gaiadr3.gaia_source WHERE phot_g_mean_mag BETWEEN 6 AND 12 "
             "AND ra IS NOT NULL AND dec IS NOT NULL AND parallax IS NOT NULL "
             "ORDER BY phot_g_mean_mag ASC, source_id ASC")
    result = _gaia_bootstrap_rows(config, fetch, query, source="gaia", route="blind_transit",
                                  required=("parallax", "phot_g_mean_mag"), optional=("ruwe",))
    for target in result["targets"]:
        target["gmag"] = target.pop("phot_g_mean_mag")
    return result


def _bootstrap_gaia_nss(config, fetch):
    required = ("period", "semi_amplitude_primary", "eccentricity")
    errors = tuple(f"{key}_error" for key in required)
    columns = ", ".join(f"n.{col}" for col in (*required, *errors))
    finite_selection = " AND ".join(f"n.{col} IS NOT NULL" for col in required)
    query = (f"SELECT TOP {config['bootstrap_top']} n.source_id, g.ra, g.dec, n.nss_solution_type, {columns} "
             "FROM gaiadr3.nss_two_body_orbit AS n JOIN gaiadr3.gaia_source AS g ON n.source_id = g.source_id "
             "WHERE n.nss_solution_type IN ('SB1', 'AstroSpectroSB1') AND "
             f"{finite_selection} AND g.ra IS NOT NULL AND g.dec IS NOT NULL "
             "ORDER BY n.source_id ASC, n.nss_solution_type ASC")
    result = _gaia_bootstrap_rows(config, fetch, query, source="gaia_nss", route="nss_companion",
                                  required=required, optional=errors)
    for target in result["targets"]:
        target["nss_solution_type"] = target["source_row"].get("nss_solution_type")
        target.update(period_days=target["period"], period_error_days=target["period_error"],
                      rv_amplitude_kms=target["semi_amplitude_primary"],
                      rv_amplitude_error_kms=target["semi_amplitude_primary_error"])
    return result


def _bootstrap_mast(config, fetch):
    from requests import RequestException

    from .multi.archives.astronomy import MAST_API
    from .targets import _tic_id

    targets, excluded, queries, raw_rows = [], [], [], []
    names = set()
    limit = config["bootstrap_top"]
    service = "Mast.Caom.Filtered"
    mast_query = fetch or _job_adapter("mast")._mashup
    for collection in config["mast_collections"]:
        if collection not in ("TESS", "Kepler", "K2") or len(targets) >= limit:
            continue
        filters = {"obs_collection": [collection], "dataproduct_type": ["timeseries"]}
        if collection == "TESS":
            filters["provenance_name"] = ["SPOC"]
        params = {"columns": "obsid,target_name,s_ra,s_dec",
                  "filters": [{"paramName": key, "values": values} for key, values in filters.items()]}
        pagesize = limit - len(targets)
        query = {"service": service, "params": params, "format": "json", "pagesize": pagesize}
        request = {"endpoint": MAST_API, "query": query}
        queries.append(request)
        try:
            rows = mast_query(service, params, pagesize=pagesize).get("data", [])[:pagesize]
        except (RequestException, OSError, RuntimeError, ValueError) as exc:
            request["error"] = f"{type(exc).__name__}: {exc}"
            continue
        finally:
            stamp = request["retrieved_utc"] = now_utc()
        raw_rows.extend(rows)
        for row in rows:
            name = str(row.get("target_name") or "").strip()
            ra, dec = row.get("s_ra"), row.get("s_dec")
            tic = _tic_id(name) if collection == "TESS" else None
            if not name or not coordinates(ra, dec) or (collection == "TESS" and tic is None):
                excluded.append({"name": name, "reason": f"{collection} row has an invalid target name or position."})
                continue
            source_id = f"{collection}:{name}"
            if source_id in names:
                continue
            names.add(source_id)
            target = {"name": f"TIC {tic}" if tic else name, "source": "mast", "source_id": source_id,
                      "ra_deg": float(ra), "dec_deg": float(dec), "frame": "ICRS", "position_epoch": "unverified",
                      "position_source": f"MAST {collection} observation s_ra/s_dec", "route": "blind_transit",
                      "source_row": row, "catalogue_endpoint": MAST_API, "catalogue_query": query,
                      "catalogue_retrieved_utc": stamp}
            if tic is not None:
                target["tic"] = tic
            elif collection == "Kepler" and (match := re.fullmatch(r"kplr([0-9]+)", name, re.IGNORECASE)):
                target["kic"] = int(match[1])
            elif collection == "K2" and (match := re.fullmatch(r"ktwo([0-9]+)", name, re.IGNORECASE)):
                target["epic"] = int(match[1])
            targets.append(target)
    failed = sum("error" in q for q in queries)
    if failed:
        state = "unavailable" if failed == len(queries) else "partial"
    else:
        state = "answered" if raw_rows else "answered_empty"
    return {"state": state, "targets": targets, "products": [], "excluded": excluded,
            "queries": queries, "raw_rows": raw_rows}


def bootstrap(config, fetch=None):
    """Seed targets with the selected source. Test fetches accept ADQL or use the MAST Mashup signature."""
    source = config.get("bootstrap_source", "auto")
    if source == "auto":
        source = next(s for s in BOOTSTRAP_SOURCES if s in config["sources"])
    generator = {"exoarchive": _bootstrap_exoarchive, "gaia": _bootstrap_gaia,
                 "gaia_nss": _bootstrap_gaia_nss, "mast": _bootstrap_mast,
                 "exofop_ctoi": _bootstrap_public_pool, "kepler_koi": _bootstrap_public_pool}
    return generator[source](config, fetch)


def catalogue_targets(source, rows, field):
    columns = {"gaia": ("source_id", "ra", "dec"), "simbad": ("main_id", "ra", "dec"),
               "vizier": ("Name", "RAJ2000", "DEJ2000"), "ned": ("prefname", "ra", "dec"),
               "irsa": ("designation", "ra", "dec")}
    if source not in columns:
        return []
    key, racol, deccol = columns[source]
    result = []
    for row in rows:
        if not row.get(key) or not coordinates(row.get(racol), row.get(deccol)):
            continue
        result.append({"name": f"{source}:{row[key]}", "source": source, "source_id": str(row[key]),
                       "ra_deg": float(row[racol]), "dec_deg": float(row[deccol]), "frame": "ICRS",
                       "position_epoch": f"J{row['ref_epoch']}" if row.get("ref_epoch") else "unverified",
                       "position_source": f"{source} returned row; no proper-motion identity merge",
                       "field": field, "route": "catalogue_review", "source_row": row,
                       "rationale": "bounded field catalogue sample; selection is not anomaly significance"})
    return result


def merge_targets(targets):
    merged = {}
    for target in targets:
        key = (target["source"], target.get("gaia_dr3_id") or target["source_id"])
        if key not in merged:
            merged[key] = deepcopy(target)
        elif (merged[key]["ra_deg"], merged[key]["dec_deg"]) != (target["ra_deg"], target["dec_deg"]):
            merged[key]["route"] = "identity_review"
            merged[key]["identity_conflict"] = True
    return list(merged.values())


@contextmanager
def trace(adapter, records, *, max_body_bytes=None):
    """Capture public request selections without headers, session state or credentials."""
    originals = {}
    for name in ("tap_csv", "http_get", "http_post", "http_get_body"):
        if not hasattr(adapter, name):
            continue
        original = getattr(adapter, name)
        originals[name] = (original, name in vars(adapter))
        def traced(*args, _call=original, _name=name, **kwargs):
            records.append({"operation": _name, "endpoint": args[0] if args else None,
                            "query": args[1] if len(args) > 1 else kwargs.get("data") or kwargs.get("params"),
                            "retrieved_utc": now_utc()})
            answer = _call(*args, **kwargs)
            if max_body_bytes is not None and _name.startswith("http_") and len(answer.content) > max_body_bytes:
                from .ingest.netio import ByteCapReached
                raise ByteCapReached("archive response exceeds reserved product bytes")
            return answer
        setattr(adapter, name, traced)
    try:
        yield
    finally:
        for name, (method, owned) in originals.items():
            if owned:
                setattr(adapter, name, method)
            else:
                delattr(adapter, name)


def _job_adapter(archive):
    from requests import Session

    from .ingest.netio import default_session
    from .multi.archives.base import get

    adapter = copy(get(archive))
    if getattr(adapter, "_session", None) is None or isinstance(adapter._session, Session):
        adapter._session = default_session()
    return adapter


def discover(job):
    from .multi.archives.base import Target
    source, target = job["source"], job["target"]
    records, products, targets = [], [], []
    adapter = _job_adapter(source)
    try:
        with trace(adapter, records):
            position = (Target(target["name"], None, None) if source in {"horizons", "sbdb", "mpc"}
                        else Target.from_mapping(target))
            refs = adapter.discover(position, limit=job["limit"], **job["options"])
        for ref in refs:
            products.append({"target": target, "ref": ref.as_dict(), "selection": job["options"], "queries": records})
            targets += catalogue_targets(source, ref.extra.get("rows", []), target["name"])
        has_rows = any(r.extra.get("rows") for r in refs)
        empty_inline = bool(refs) and all(r.extra.get("inline") and "rows" in r.extra for r in refs) and not has_rows
        return {"state": "answered_empty" if not refs or empty_inline else "planned" if not records else "answered", "products": products,
                "targets": targets, "queries": records,
                "note": "selection-specific response; empty is not archive-wide absence; spatial association is not identity"}
    except Exception as exc:  # noqa: BLE001 - Record archive-specific failures at the job boundary.
        return {"state": "unavailable", "products": [], "targets": [], "queries": records,
                "error": f"{type(exc).__name__}: {exc}"}


def capsule(root, plan):
    return inside(root, f"reports/cloud-scout/{plan['id']}")


def state_path(root, plan):
    return inside(root, f"state/cloud_scout/{plan['id']}")


def managed_scratch(plan):
    return scratch_dir(f"cloud_scout/{plan['id']}")


def _plan(root, value):
    if isinstance(value, (str, Path)):
        path = Path(value)
        if not path.is_absolute():
            path = inside(root, path.as_posix())
        plan = json.loads(path.read_text())
        body = {k: v for k, v in plan.items() if k != "id"}
        if (plan.get("schema") != "cygnus.scout_plan/1" or plan.get("id") != "scout-" + digest(body)[:16] or
                path.resolve() != (state_path(root, plan) / "PLAN.json").resolve() or plan["code"] != code_identity()):
            raise ValueError("scout source/runtime lineage changed")
        return plan
    body = {"schema": "cygnus.scout_plan/1", "created_utc": now_utc(), "config": normalize_config(value),
            "code": code_identity()}
    plan = {"id": "scout-" + digest(body)[:16], **body}
    atomic_write_json(state_path(root, plan) / "PLAN.json", plan)
    return plan


def _budget_stopped(note="job/run budget exhausted"):
    return {"state": "budget_stopped", "products": [], "targets": [], "note": note}


def _product_files(path):
    return path, path.with_name(path.name + ".part")


class _ScratchReservations:
    """Track retained files and outstanding caps while the job lock is held."""

    def __init__(self, plan):
        self.limit = int(plan["config"]["budget"]["scratch_mb"] * 1024**2)
        self.retained = _scratch_size(managed_scratch(plan))
        self.reserved = 0

    @property
    def available(self):
        return self.limit - self.retained - self.reserved

    def reserve(self, path, cap):
        before = sum(p.stat().st_size for p in _product_files(path) if p.is_file())
        self.reserved += cap
        return path, cap, before

    def reconcile(self, path, cap, before):
        files = _product_files(path)
        added = sum(p.stat().st_size for p in files if p.is_file()) - before
        self.reserved -= cap
        if added <= cap:
            self.retained += added
            return True
        for p in files:
            p.unlink(missing_ok=True)
        self.retained -= before
        return False


class Jobs:
    """Verify checkpoints and supervise new jobs within the invocation budgets."""

    def __init__(self, root, plan, executor=None):
        self.root, self.plan, self.executor = Path(root), plan, executor or supervised_executor
        self.started, self.count = time.monotonic(), 0
        self.receipts = {}
        self._lock = threading.Lock()
        self._batches = threading.RLock()
        self._plan_sha256 = digest(plan)
        self._state = state_path(self.root, plan)
        self._output = capsule(self.root, plan) / "jobs"

    def _descriptor(self, descriptor):
        return deepcopy({**descriptor, "key": digest(descriptor)[:24], "plan_sha256": self._plan_sha256})

    def _cached(self, desc):
        key = desc["key"]
        output = self._output / f"{key}.json"
        cp = self._state / "checkpoints" / f"{key}.json"
        if not cp.exists():
            return None
        saved = json.loads(cp.read_text())
        if saved["job"] != desc or not output.exists() or saved["sha256"] != sha256_file(output):
            raise ValueError("scout checkpoint changed or hash mismatch")
        result = json.loads(output.read_text())
        if result.get("sha256"):
            _verify_file(result)
        self.receipts[key] = deepcopy(saved)
        return result

    def _remaining(self):
        return self.plan["config"]["budget"]["run_seconds"] - (time.monotonic() - self.started)

    def _execute(self, desc, remaining, reservations=None, reservation=None):
        key = desc["key"]
        output = self._output / f"{key}.json"
        job_path = self._state / "jobs" / f"{key}.json"
        job = {**desc, "reserved_cap": reservation[1]} if reservation else desc
        try:
            atomic_write_json(job_path, job)
            result = self.executor(self.root, self.plan, job, job_path, output, remaining)
        finally:
            if reservation is not None:
                with self._lock:
                    within_reservation = reservations.reconcile(*reservation)
        if not isinstance(result, dict) or "state" not in result:
            raise ValueError("invalid scout job result")
        if reservation is not None and not within_reservation:
            result = _budget_stopped("retained scratch reservation exceeded")
        with self._lock:
            atomic_write_json(output, result)
            if result["state"] not in ("budget_stopped", "failed", "unavailable"):
                saved = {"job": desc, "sha256": sha256_file(output), "verified_utc": now_utc()}
                atomic_write_json(self._state / "checkpoints" / f"{key}.json", saved)
                self.receipts[key] = deepcopy(saved)
        return result

    def run(self, descriptor):
        with self._batches:
            desc = self._descriptor(descriptor)
            with self._lock:
                cached = self._cached(desc)
                if cached is not None:
                    return cached
                self.count += 1
                remaining = self._remaining()
                if self.count > self.plan["config"]["max_jobs"] or remaining <= 0:
                    return _budget_stopped()
            return self._execute(desc, remaining)

    def run_many(self, descriptors: list[dict], *, max_workers: int = 1) -> list[dict]:
        if max_workers <= 1:
            results, batch_results = [], {}
            with self._batches:
                for descriptor in descriptors:
                    key = digest(descriptor)[:24]
                    if key not in batch_results:
                        batch_results[key] = self.run(descriptor)
                    results.append(deepcopy(batch_results[key]))
            return results
        workers = min(8, max_workers)
        with self._batches, ThreadPoolExecutor(max_workers=workers) as pool:
            descs = [self._descriptor(d) for d in descriptors]
            prior = list(self.receipts)
            batch_results = {}
            unique = {d["key"]: d for d in descs}
            with self._lock:
                for key, desc in unique.items():
                    cached = self._cached(desc)
                    if cached is not None:
                        batch_results[key] = cached
            reservations = None
            active, by_key = set(), {}

            def execute(desc, remaining, reservations, reservation):
                result = self._execute(desc, remaining, reservations, reservation)
                with self._lock:
                    batch_results[desc["key"]] = result

            try:
                for desc in descs:
                    key = desc["key"]
                    if key in by_key:
                        by_key[key].result()
                        continue
                    with self._lock:
                        if key in batch_results:
                            continue
                    acquiring = desc.get("kind") == "acquire"
                    if acquiring and reservations is None:
                        reservations = _ScratchReservations(self.plan)
                    while True:
                        completed = {future for future in active if future.done()}
                        for future in completed:
                            future.result()
                        active.difference_update(completed)
                        with self._lock:
                            remaining = self._remaining()
                            if self.count >= self.plan["config"]["max_jobs"] or remaining <= 0:
                                batch_results[key] = _budget_stopped()
                                break
                            cap = min(desc["cap"], reservations.available) if acquiring else None
                            if len(active) < workers and (not acquiring or not active or cap == desc["cap"]):
                                if acquiring and cap <= 0:
                                    batch_results[key] = _budget_stopped("retained scratch quota exhausted")
                                    break
                                reservation = (reservations.reserve(_data_path(self.plan, desc["product"]), cap)
                                               if acquiring else None)
                                self.count += 1
                                future = pool.submit(execute, desc, remaining, reservations, reservation)
                                by_key[key] = future
                                active.add(future)
                                break
                        wait(active, return_when=FIRST_COMPLETED)
                for future in as_completed(active):
                    future.result()
            finally:
                for future in active:
                    future.cancel()
            with self._lock:
                keys = dict.fromkeys([*prior, *unique])
                self.receipts = {k: self.receipts[k] for k in keys if k in self.receipts}
                return [deepcopy(batch_results[desc["key"]]) for desc in descs]


def direct_executor(root, plan, job, job_path, output, remaining):
    """In-process seam for offline tests only; CLI always supervises a child."""
    result = execute_job(root, plan, job)
    atomic_write_json(output, result)
    return result


def supervised_executor(root, plan, job, job_path, output, remaining):
    budget = plan["config"]["budget"]
    log = state_path(root, plan) / "logs" / f"{job['key']}.{time.time_ns()}.log"
    argv = [sys.executable, "-m", "cygnus.cloud_scout", "worker", str(root),
            str(state_path(root, plan) / "PLAN.json"), str(job_path), str(output)]
    result = supervise(argv, root, log, managed_scratch(plan), env={**os.environ, "MPLBACKEND": "Agg",
                       "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
                       timeout_s=min(remaining, budget["job_seconds"]),
                       max_bytes=int(budget["scratch_mb"] * 1024**2), min_free_bytes=int(budget["min_free_mb"] * 1024**2))
    with _ATTEMPTS_LOCK, (state_path(root, plan) / "ATTEMPTS.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"job": job["key"], "utc": now_utc(), **result}) + "\n")
    if result["state"] != "ok" or not output.exists():
        return {"state": result["state"] if result["state"] != "ok" else "failed", "products": [], "targets": [],
                "note": result.get("reason") or "worker failed; inspect ignored attempt log", "resource": result}
    return {**json.loads(output.read_text()), "resource": result}


def _claimable(root, target):
    from .multi.scaffold import slug_for
    cid = slug_for(target["name"])
    if cid in FROZEN or (Path(root) / "campaigns" / f"{cid}.yaml").exists() or (Path(root) / "campaigns" / cid / "REJECTION.md").exists():
        return False
    for path in (Path(root) / "state/cloud_runs").glob("*/PLAN.json"):
        if cid in json.loads(path.read_text())["targets"]:
            return False
    return True


def scout(root, value, *, executor=None, max_workers: int = 1):
    from .batch import LedgerLock
    root = Path(root).resolve()
    plan = _plan(root, value)
    lock = LedgerLock(state_path(root, plan) / "writer")
    lock.acquire()
    try:
        previous = capsule(root, plan) / "SCOUT.json"
        if previous.exists():
            saved = json.loads((state_path(root, plan) / "SCOUT_RECEIPT.json").read_text())
            if saved != {"sha256": sha256_file(previous), "plan_sha256": digest(plan)}:
                raise ValueError("scout receipt changed; refusing to overwrite")
        jobs = Jobs(root, plan, executor)
        c = plan["config"]
        sources = {name: {**row, "state": "not_requested" if name not in c["sources"] else "not_tested"}
                   for name, row in inventory().items()}
        if c["fields"]:
            order = ["exoarchive"] if "exoarchive" in c["sources"] and c["bootstrap_source"] in ("auto", "exoarchive") else []
        elif c["bootstrap_source"] == "auto":
            order = [source for source in BOOTSTRAP_SOURCES if source in c["sources"]]
        else:
            order = [c["bootstrap_source"]]
        targets, excluded, results = [], [], []
        if not order:
            results.append({"source": "exoarchive", "result": {"state": "not_requested", "targets": [], "products": []}})
        for source in order:
            found = jobs.run({"kind": "bootstrap", "source": source})
            results.append({"source": source, "kind": "bootstrap", "result": found})
            excluded.extend(found.get("excluded", []))
            for target in found.get("targets", []):
                if _claimable(root, target):
                    targets.append(deepcopy(target))
                else:
                    excluded.append({"name": target["name"], "reason": "The target already has a claim or analysis."})
            if targets:
                break
        fields = c["fields"] or targets[:c["field_limit"]]
        products = []
        catalogue_jobs = [{"kind": "discover", "source": source, "target": field, "limit": c["rows_per_catalogue"],
                           "options": {"radius_arcsec": c["cone_arcsec"]}}
                          for source in c["sources"] if source in CATALOGUES - {"exoarchive"} for field in fields]
        for job, found in zip(catalogue_jobs, jobs.run_many(catalogue_jobs, max_workers=max_workers), strict=True):
            results.append({"source": job["source"], "result": found})
            targets += deepcopy(found.get("targets", []))
            products += found.get("products", [])
        targets = merge_targets(targets)
        # Round-robin source diversity is explicit ordering, not a discovery score.
        pools = {s: [t for t in targets if t["source"] == s]
                 for s in [*order, *sorted(CATALOGUES - set(order))]}
        selected = []
        while len(selected) < c["target_limit"] and any(pools.values()):
            for pool in pools.values():
                if pool and len(selected) < c["target_limit"]:
                    selected.append(pool.pop(0))
        if not selected:
            selected = fields[:c["target_limit"]]
        product_jobs = []
        for target in selected:
            for source in c["sources"]:
                if source not in PRODUCT_SOURCES | {"koa"}:
                    continue
                options = [{"radius_arcsec": c["cone_arcsec"]}]
                if source == "mast":
                    options = [{"collection": name, "provenance": "SPOC" if name == "TESS" else "",
                                "subgroup": "LC" if name == "TESS" else "LLC" if name in ("Kepler", "K2") else "I2D" if name == "JWST" else "DRZ,DRC",
                                "dataproduct_type": "image" if name in ("HST", "JWST") else "timeseries",
                                **({} if (name == "TESS" and target.get("tic")) or
                                        (name == "Kepler" and target.get("source") == "kepler_koi")
                                    else {"radius_arcsec": c["cone_arcsec"]})}
                               for name in c["mast_collections"]]
                elif source == "skyview":
                    options = [{"size_deg": c["cone_arcsec"] / 1800, "pixels": 128, "surveys": ["DSS2 Blue"]}]
                elif source == "legacysurvey":
                    options = [{"size_arcsec": min(120, c["cone_arcsec"] * 2)}]
                elif source == "koa":
                    options = [{"box_arcsec": c["cone_arcsec"]}]
                for option in options:
                    product_jobs.append({"kind": "discover", "source": source, "target": target,
                                         "limit": c["products_per_source"], "options": option})
            if "irsa" in c["sources"]:
                product_jobs.append({"kind": "discover", "source": "irsa", "target": target, "limit": 1,
                                     "options": {"mode": "ztf", "radius_arcsec": min(5, c["cone_arcsec"])}})
        context_jobs = []
        for source in c["sources"]:
            if source in {"horizons", "sbdb", "mpc"}:
                for name in c["solar_objects"]:
                    context_jobs.append({"kind": "discover", "source": source,
                                         "target": {"name": name, "source": "solar_designation",
                                                    "position_source": "name-only context; no sky position supplied"},
                                         "limit": 1, "options": {}})
            elif source == "skybot" and c.get("epoch_utc"):
                for field in fields:
                    context_jobs.append({"kind": "discover", "source": source, "target": field,
                                         "limit": c["rows_per_catalogue"], "options": {"epoch_iso": c["epoch_utc"],
                                         "location": c.get("observer", "500"), "radius_arcsec": c["cone_arcsec"]}})
        discovery_jobs = product_jobs + context_jobs
        for job, found in zip(discovery_jobs, jobs.run_many(discovery_jobs, max_workers=max_workers), strict=True):
            results.append({"source": job["source"], "result": found})
            products += found.get("products", [])
        for name, row in sources.items():
            matching = [r["result"]["state"] for r in results
                        if r["source"] == name or (name == "gaia" and r["source"] == "gaia_nss")]
            if matching:
                row["state"] = matching[0] if len(set(matching)) == 1 else "partial" if any(
                    s in ("unavailable", "failed", "budget_stopped") for s in matching) else "answered"
                row["attempt_states"] = matching
            elif row["state"] == "not_tested":
                row["reason"] += "; no suitable field, designation/epoch, or automatic adapter for this request"
        for index, target in enumerate(targets, 1):
            target["scout_rank"] = index
        receipt = {"schema": "cygnus.scout_result/1", "id": plan["id"], "plan_sha256": digest(plan),
                   "targets": targets, "retrieval_targets": selected, "products": products, "sources": sources,
                   "attempts": results, "excluded": excluded, "fields": fields, "checkpoints": jobs.receipts}
        output = capsule(root, plan) / "SCOUT.json"
        if output.exists() and json.loads(output.read_text()) != receipt:
            # Failed jobs may gain actual results on an explicit resume; preserve history.
            from .fileio import archive_previous
            archive_previous(output, "previous_attempt")
        atomic_write_json(output, receipt)
        atomic_write_json(state_path(root, plan) / "SCOUT_RECEIPT.json",
                          {"sha256": sha256_file(output), "plan_sha256": digest(plan)})
        write_report(root, plan, receipt)
        return receipt
    finally:
        lock.release()


def _public_url(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        raise ValueError("expected a credential-free public HTTPS archive URL")
    return url


def _ref(value):
    from .multi.archives.base import ProductRef
    return ProductRef(**value)


def _data_path(plan, product):
    ref = product["ref"]
    suffix = ".fits" if "fits" in ref["format"] or ref["format"] in (*MAST_TRANSIT_FORMATS, "tess_lc", "eso_spectrum") else ".vot" if ref["format"] == "ztf_lc" else ".csv" if ref["format"] in ("csv", "table") else ".json" if ref["format"] == "json" else ".txt"
    return managed_scratch(plan) / "products" / (_product_key(ref) + suffix)


def _product_key(ref):
    if ref.get("url") and not ref.get("extra", {}).get("inline"):
        return digest({k: ref.get(k) for k in ("archive", "product_id", "url", "format", "expected_sha256")})
    return digest(ref)


def _verify_file(result):
    if not str(result.get("path", "")).startswith("scratch:"):
        raise ValueError("acquired product lacks a portable scratch path")
    path = inside(scratch_dir(), result["path"][8:])
    if not path.is_file() or path.stat().st_size != result["bytes"] or sha256_file(path) != result["sha256"]:
        raise ValueError("acquired product missing or changed; checksum verification failed")
    return path


def eligible_transit_products(acquisition):
    """Return products eligible for known or blind transit screening."""
    return [row for row in acquisition["products"]
            if row.get("eligible") and row.get("route") in ("transit", "blind_transit")]


def verified_acquisition(root, path):
    path = Path(path)
    if not path.is_absolute():
        path = inside(root, path.as_posix())
    result = json.loads(path.read_text())
    plan = _plan(root, state_path(root, result) / "PLAN.json")
    out = capsule(root, plan)
    saved = json.loads((state_path(root, plan) / "ACQUISITION_RECEIPT.json").read_text())
    if (path.resolve() != (out / "ACQUISITION.json").resolve() or result.get("schema") != "cygnus.acquisition/1" or
            saved != {"sha256": sha256_file(path), "plan_sha256": digest(plan),
                      "queue_sha256": sha256_file(out / "TRANSIT_QUEUE.csv")} or
            result["scout_sha256"] != sha256_file(out / "SCOUT.json")):
        raise ValueError("acquisition receipt/queue lineage changed")
    for key, cp in result["checkpoints"].items():
        if cp != json.loads((state_path(root, plan) / "checkpoints" / f"{key}.json").read_text()) or cp["sha256"] != sha256_file(out / "jobs" / f"{key}.json"):
            raise ValueError("acquisition checkpoint changed")
    if any(not row.get("sha256") for row in eligible_transit_products(result)):
        raise ValueError("eligible transit product lacks a checksum")
    for row in result["products"]:
        if row.get("sha256"):
            _verify_file(row)
    return result


def bridge_config(root, config, path):
    """Bind the transit controller to a verified acquisition."""
    if config.get("mode") == "nss_companion":
        raise ValueError("nss_companion mode does not accept a transit scout acquisition")
    result = verified_acquisition(root, path)
    out = capsule(root, result)
    blind = config.get("mode") == "blind_transit"
    if not any(blind or row["route"] == "transit" for row in eligible_transit_products(result)):
        raise ValueError("no acquired target passed transit input eligibility; review other queues")
    queue = None if blind else (out / "TRANSIT_QUEUE.csv").relative_to(root).as_posix()
    return {**config, "queue": queue,
            "acquisition": {"path": (out / "ACQUISITION.json").relative_to(root).as_posix(),
                            "sha256": sha256_file(out / "ACQUISITION.json")}}


def acquisition_pins(root, plan, cid):
    entry = plan["config"].get("acquisition")
    if not entry:
        return []
    path = inside(root, entry["path"])
    if sha256_file(path) != entry["sha256"]:
        raise ValueError("acquisition manifest hash changed")
    result = verified_acquisition(root, path)
    return _transit_pins(result, plan, cid)


def _transit_pins(acquisition, plan, cid):
    from .targets import _tic_id

    target = plan["targets"][cid]
    tic = _tic_id(target.get("tic"))
    blind = plan["config"].get("mode") == "blind_transit"
    matches = []
    for row in eligible_transit_products(acquisition):
        acquired = row["product"]["target"]
        if acquired["name"] != target["name"] or _tic_id(acquired.get("tic")) != tic:
            continue
        if blind:
            if (float(acquired["ra_deg"]), float(acquired["dec_deg"])) != (float(target["ra_deg"]), float(target["dec_deg"])):
                continue
        elif row["route"] != "transit":
            continue
        matches.append(row)
    return matches


def pinned_inputs(root, plan, cid):
    # Reading the manifest does not resolve source scratch in a worker, whose
    # scratch root is deliberately different. The parent already verifies bytes.
    entry = plan["config"].get("acquisition")
    if not entry:
        return []
    path = inside(root, entry["path"])
    if sha256_file(path) != entry["sha256"]:
        raise ValueError("acquisition manifest hash changed")
    target = plan["targets"][cid]
    result = json.loads(path.read_text())
    rows = _transit_pins(result, plan, cid)
    if not rows:
        raise ValueError("selected target has no acquired transit input")
    return [{"archive": "MAST", "product_id": r["product"]["ref"]["product_id"],
             "url": r.get("download_endpoint") or r["product"]["ref"]["url"],
             "format": {"k2_lc": "kepler_lc"}.get(r["product"]["ref"]["format"], r["product"]["ref"]["format"]),
             "kind": "lightcurve", "target": target["name"],
             **({"tic": int(target["tic"])} if target.get("tic") else {}),
             "expected_sha256": r["sha256"],
             "expected_bytes": r["bytes"]} for r in rows]


def seed_products(root, plan, cid, destination, *, budget_root=None, worker_max_bytes=None):
    rows = acquisition_pins(root, plan, cid)
    Path(destination).mkdir(parents=True, exist_ok=True)
    budget = plan["config"]["budget"]
    occupied = _scratch_size(Path(budget_root or destination))
    missing = sum(r["bytes"] for r in rows if not (Path(destination) / f"campaign_{cid}" / r["product"]["ref"]["product_id"]).exists())
    if worker_max_bytes is not None and _scratch_size(Path(destination)) + missing > worker_max_bytes:
        raise ValueError("acquired cache copy would exceed the worker scratch share")
    if occupied + missing > budget["scratch_mb"] * 1024**2 or shutil.disk_usage(destination).free - missing < budget["min_free_mb"] * 1024**2:
        raise ValueError("acquired cache copy would breach worker scratch/free-space budget")
    for row in rows:
        source = _verify_file(row)
        name = row["product"]["ref"]["product_id"]
        if Path(name).name != name or ":" in name or "\\" in name:
            raise ValueError("unsafe archive product filename")
        path = inside(destination, f"campaign_{cid}/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if sha256_file(path) != row["sha256"]:
                raise ValueError("worker cached acquired product changed")
        else:
            # Keep the acquired immutable source and worker cache independent.
            # A later scientific tool writing in-place must not alter acquisition.
            shutil.copyfile(source, path)
        if sha256_file(path) != row["sha256"]:
            raise ValueError("worker cache copy failed checksum verification")
    return pinned_inputs(root, plan, cid)


def _inline_bytes(extra):
    if "rows" not in extra:
        return str(extra.get("text", "")).replace("\n", os.linesep).encode("utf-8")
    rows = extra.get("rows") or []
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else extra.get("column_names", []))
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def _blind_fits_identity(header, target, cone_arcsec, *, fmt=None):
    from astropy.coordinates import angular_separation

    from .targets import _tic_id

    id_keys = ("tic", "kic", "epic") if fmt == "spoc_lc" else ("epic", "tic", "kic")
    for key in id_keys:
        if target.get(key) is not None:
            keyword = "TICID" if key == "tic" else "KEPLERID"
            expected = _tic_id(target[key])
            return expected is not None and _tic_id(header.get(keyword)) == expected, keyword
    ra, dec = header.get("RA_OBJ"), header.get("DEC_OBJ")
    note = "FITS RA_OBJ/DEC_OBJ compared with the target coordinates"
    if not coordinates(ra, dec) or not coordinates(target["ra_deg"], target["dec_deg"]):
        return False, note
    angles = [math.radians(float(v)) for v in (ra, dec, target["ra_deg"], target["dec_deg"])]
    separation = angular_separation(*angles)
    sep_arcsec = math.degrees(separation) * 3600
    return sep_arcsec <= cone_arcsec, f"{note}. Separation is {sep_arcsec:.3f} arcsec and the limit is {cone_arcsec:g} arcsec."


def fetch_product(product, path, cap):
    from .ingest.netio import ByteCapReached, fetch_to_file
    from .multi.archives.astronomy import MastIntegrityError
    from .multi.archives.base import AdapterTruncated, Target

    target, ref = product["target"], _ref(product["ref"])
    adapter = _job_adapter(ref.archive)
    records = []
    base = {"product": product, "eligible": False, "route": "input_review", "queries": records, "cache_hit": False}
    if ref.size_bytes and ref.size_bytes > cap:
        return {**base, "state": "excluded_size", "note": "metadata size exceeds remaining/per-product budget"}
    inline = ref.extra.get("inline")
    direct = ref.url and ref.archive not in ("skyview", "eso") and not inline
    cache = _cache() if direct and os.environ.get("CYGNUS_CACHE_DISABLE") != "1" else None
    body_cap = cap if not ref.url and ref.archive != "skyview" and not inline else None
    cache_url = ref.url
    try:
        with trace(adapter, records, max_body_bytes=body_cap):
            if ref.archive == "skyview":
                import astropy.units as u
                from astroquery.skyview import SkyView
                parameters = {"position": ref.extra["position"], "survey": [ref.extra["survey"]],
                              "coordinates": "J2000", "projection": "Tan", "pixels": str(ref.extra["pixels"]),
                              "width": ref.extra["size_deg"] * u.deg, "height": ref.extra["size_deg"] * u.deg,
                              "cache": False}
                records.append({"operation": "skyview_image_list", "endpoint": SkyView.URL,
                                "query": {k: str(v) for k, v in parameters.items()}, "retrieved_utc": now_utc()})
                urls = SkyView.get_image_list(**parameters)
                if not urls:
                    return {**base, "state": "not_tested", "note": "SkyView returned no cutout for this selection"}
                url = min(urls)
                records.append({"operation": "download", "endpoint": url, "retrieved_utc": now_utc()})
                download = fetch_to_file(_public_url(url), path, max_bytes=cap, max_retries=1, timeout_s=60)
                if download.get("truncated"):
                    raise ByteCapReached("SkyView cutout exceeded the byte cap")
            elif direct and ref.archive == "mast" and adapter.transport_urls(ref):
                receipt = adapter.download_product(ref, path, max_bytes=cap, timeout_s=60, cache=cache, records=records)
                cache_url = receipt["endpoint"]
                base.update(download_endpoint=cache_url, cache_hit=receipt["operation"] == "cache_materialize")
            elif direct:
                url = _public_url(ref.url)
                if cache is not None:
                    try:
                        base["cache_hit"] = cache.materialize(
                            path, ref.archive, ref.product_id, url=url, expected_sha256=ref.expected_sha256,
                            expected_bytes=ref.size_bytes, max_bytes=cap) is not None
                    except Exception:  # noqa: BLE001, S110 - Archive retrieval remains available after a cache error.
                        pass
                operation = "cache_materialize" if base["cache_hit"] else "download"
                records.append({"operation": operation, "endpoint": url, "retrieved_utc": now_utc()})
                if not base["cache_hit"]:
                    download = fetch_to_file(url, path, max_bytes=cap, max_retries=1, timeout_s=60)
                    if download.get("truncated"):
                        raise ByteCapReached("download exceeded the byte cap")
            elif ref.archive == "eso" and ref.url:
                from .ingest.tap import parse_votable_bytes
                answer = adapter.http_get(_public_url(ref.url), timeout=60)
                answer.raise_for_status()
                table = parse_votable_bytes(answer.content)
                choices = []
                if table is not None:
                    for row in table:
                        semantics = str(row["semantics"]) if "semantics" in table.colnames else ""
                        if semantics not in ("#this", "http://www.ivoa.net/rdf/datalink/core#this"):
                            continue
                        url = str(row["access_url"])
                        if url and url != "--":
                            choices.append(url)
                if not choices:
                    return {**base, "state": "not_tested", "note": "no science #this Datalink URL; metadata is not public bytes"}
                url = min(choices)
                download = fetch_to_file(_public_url(url), path, max_bytes=cap, max_retries=1, timeout_s=60)
                records.append({"operation": "download", "endpoint": url, "retrieved_utc": now_utc()})
                if download.get("truncated"):
                    raise ByteCapReached("ESO science product exceeded the byte cap")
            elif inline:
                content = _inline_bytes(ref.extra)
                if len(content) > cap:
                    raise ByteCapReached("inline product exceeds reserved product bytes")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            else:
                adapter.fetch(ref, path, timeout_s=60)
        if not path.is_file() or not 0 < path.stat().st_size <= cap:
            raise ByteCapReached("product was missing, empty or above the byte cap")
        checksum = sha256_file(path)
        if ref.size_bytes and path.stat().st_size != ref.size_bytes:
            return {**base, "state": "integrity_failed", "note": "downloaded bytes differ from archive metadata size"}
        if ref.expected_sha256 and checksum != ref.expected_sha256.lower():
            raise ValueError("archive expected checksum mismatch")
        position = Target(target["name"], None, None) if target.get("source") == "solar_designation" else Target.from_mapping(target)
        checks = [c.as_dict() for c in adapter.source_checks(position, ref, path,
                                                           {"kind": ref.kind, "format": ref.format})]
        good = bool(checks) and all(c["state"] == "passed" for c in checks)
        route = {"image": "image_review", "spectrum": "spectral_review", "lightcurve": "time_series_review",
                 "table": "catalogue_review"}.get(ref.kind, "context_review")
        eligible, state = False, "downloaded"
        known_transit = (ref.format == "spoc_lc" and target.get("tic") and target.get("t0_bjd") is not None)
        blind_transit = ref.format in MAST_TRANSIT_FORMATS and target.get("t0_bjd") is None
        if ref.archive == "mast" and (known_transit or blind_transit):
            from astropy.io import fits

            with fits.open(path, memmap=True) as hdus:
                header = hdus[0].header
                ext_header = hdus[1].header if len(hdus) > 1 else header
                if known_transit:
                    same = header.get("TICID") == int(target["tic"])
                    identity_check, identity_note = "Exact TIC header", "TICID vs exact TOI row"
                else:
                    cone_arcsec = float(product.get("selection", {}).get("radius_arcsec", target.get("cone_arcsec", 60)))
                    same, identity_note = _blind_fits_identity(header, target, cone_arcsec, fmt=ref.format)
                    identity_check = "MAST FITS target identity"
                timesys = str(ext_header.get("TIMESYS", header.get("TIMESYS", ""))).upper()
                timed = timesys == "TDB"
            eligible = same and timed and good
            state = "downloaded" if same else "identity_failed"
            checks += [{"name": identity_check, "state": "passed" if same else "failed", "note": identity_note},
                       {"name": "Declared TDB time system", "state": "passed" if timed else "inconclusive", "note": "FITS TIMESYS"}]
            if eligible:
                route = "transit" if known_transit else "blind_transit"
        if cache is not None and not base["cache_hit"] and state == "downloaded":
            try:
                cache.store(path, ref.archive, ref.product_id, url=cache_url, expected_sha256=ref.expected_sha256)
            except Exception:  # noqa: BLE001, S110 - The download already passed its integrity checks.
                pass
        return {**base, "state": state, "route": route, "eligible": eligible, "checks": checks,
                "path": "scratch:" + path.resolve().relative_to(scratch_dir().resolve()).as_posix(),
                "sha256": checksum, "bytes": path.stat().st_size, "retrieved_utc": now_utc(),
                "note": "integrity/access only; no scientific tier, source-assignment or discovery claim"}
    except (ByteCapReached, AdapterTruncated) as exc:
        for file in _product_files(path):
            file.unlink(missing_ok=True)
        return {**base, "state": "budget_stopped", "note": str(exc)}
    except MastIntegrityError as exc:
        return {**base, "state": "integrity_failed", "note": str(exc)}
    except Exception as exc:  # noqa: BLE001 - Record download and validation failures at the job boundary.
        return {**base, "state": "unavailable", "error": f"{type(exc).__name__}: {exc}"}


def execute_job(root, plan, job):
    if job["kind"] == "bootstrap":
        config = plan["config"]
        return bootstrap({**config, "bootstrap_source": job.get("source", config.get("bootstrap_source", "auto"))})
    if job["kind"] == "discover":
        return discover(job)
    if job["kind"] == "acquire":
        path = _data_path(plan, job["product"])
        if "reserved_cap" in job:
            cap = min(job["cap"], job["reserved_cap"])
        else:
            occupied = _scratch_size(managed_scratch(plan))
            existing = path.stat().st_size if path.exists() else 0
            cap = int(min(job["cap"], plan["config"]["budget"]["scratch_mb"] * 1024**2 - occupied + existing))
        if cap <= 0:
            return {"state": "budget_stopped", "product": job["product"], "eligible": False,
                    "note": "retained scratch quota exhausted"}
        return fetch_product(job["product"], path, cap)
    raise ValueError("unknown scout job")


def acquire(root, scout_path, *, executor=None, max_workers: int = 1):
    from .batch import LedgerLock
    root = Path(root).resolve()
    path = Path(scout_path)
    if not path.is_absolute():
        path = inside(root, path.as_posix())
    scout_result = json.loads(path.read_text())
    plan = _plan(root, state_path(root, scout_result) / "PLAN.json")
    saved_scout = json.loads((state_path(root, plan) / "SCOUT_RECEIPT.json").read_text())
    if (path.resolve() != (capsule(root, plan) / "SCOUT.json").resolve() or scout_result["plan_sha256"] != digest(plan) or
            saved_scout != {"sha256": sha256_file(path), "plan_sha256": digest(plan)}):
        raise ValueError("scouting receipt lineage changed")
    # Every source receipt is independently bound to a completed supervised job.
    lock = LedgerLock(state_path(root, plan) / "writer")
    lock.acquire()
    try:
        jobs = Jobs(root, plan, executor)
        for key, saved in scout_result["checkpoints"].items():
            output = capsule(root, plan) / "jobs" / f"{key}.json"
            if (saved != json.loads((state_path(root, plan) / "checkpoints" / f"{key}.json").read_text()) or
                    saved["sha256"] != sha256_file(output)):
                raise ValueError("scouting checkpoint changed")
        products, associations = {}, {}
        for product in scout_result["products"]:
            key = _product_key(product["ref"])
            products.setdefault(key, product)
            associations.setdefault(key, []).append(product["target"])
        cap = int(plan["config"]["budget"]["product_mb"] * 1024**2)
        descriptors = [{"kind": "acquire", "product": product, "cap": cap} for product in products.values()]
        found = jobs.run_many(descriptors, max_workers=max_workers)
        results = [{"product": product, "eligible": False, "cache_hit": False, **result,
                    "associations": associations[key]}
                   for (key, product), result in zip(products.items(), found, strict=True)]
        receipt = {"schema": "cygnus.acquisition/1", "id": plan["id"], "plan_sha256": digest(plan),
                   "scout_sha256": sha256_file(path), "products": results, "checkpoints": jobs.receipts}
        atomic_write_json(capsule(root, plan) / "ACQUISITION.json", receipt)
        write_report(root, plan, scout_result, receipt)
        atomic_write_json(state_path(root, plan) / "ACQUISITION_RECEIPT.json", {
            "sha256": sha256_file(capsule(root, plan) / "ACQUISITION.json"), "plan_sha256": digest(plan),
            "queue_sha256": sha256_file(capsule(root, plan) / "TRANSIT_QUEUE.csv")})
        return receipt
    finally:
        lock.release()


def _csv(path, rows):
    stream = io.StringIO(newline="")
    keys = list(dict.fromkeys(k for row in rows for k in row)) or ["name", "rank", "tic"]
    writer = csv.DictWriter(stream, fieldnames=keys)
    writer.writeheader()
    writer.writerows([{k: json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v for k, v in r.items()} for r in rows])
    atomic_write_text(path, stream.getvalue())


def write_report(root, plan, result, acquisition=None):
    from .colab import build_manifest
    out = capsule(root, plan)
    rel = out.relative_to(root).as_posix()
    lines = ["# Public archive scout and acquisition", "", "<!-- cygnus:generated-draft -->", "",
             "Finite metadata selections and input integrity only; no astronomical signal or earned tier is claimed.", "",
             "| Source | Mode | Execution state | Limitation |", "| --- | --- | --- | --- |"]
    for name, row in result["sources"].items():
        lines.append(f"| {name} | {row['mode']} | {row['state']} | {row['reason']} |")
    lines += ["", f"Catalogued targets: {len(result['targets'])}; product references: {len(result['products'])}.",
              "Rank is a sample/order heuristic. Targets with equal positions are not merged across catalogues.",
              "Frames/epochs and source rows remain explicit; unverified epochs require proper-motion review.",
              "Requests, footprints, exclusions and rows are in SCOUT.json and per-job receipts."]
    eligible = []
    if acquisition:
        lines += ["", "## Acquisition", "", "| Product | State | Route | Bytes |", "| --- | --- | --- | --- |"]
        for row in acquisition["products"]:
            product = row.get("product", {}).get("ref", {})
            lines.append(f"| {product.get('product_id', 'uncompleted job')} | {row['state']} | {row.get('route', 'unavailable')} | {row.get('bytes', '')} |")
            if row.get("eligible") and row.get("route") == "transit":
                target = row["product"]["target"]
                if target["name"] not in {t["name"] for t in eligible}:
                    eligible.append({k: v for k, v in target.items() if k not in ("source_row", "field", "scout_rank")})
        for rank, target in enumerate(eligible, 1):
            target["rank"] = rank
    _csv(out / "TARGET_QUEUE.csv", result["targets"])
    _csv(out / "TRANSIT_QUEUE.csv", eligible)
    _csv(out / "REVIEW_QUEUE.csv", [t for t in result["targets"] if t["route"] != "transit"])
    atomic_write_json(out / "LINEAGE.json", plan)
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    atomic_write_text(out / "SEARCH_LOG.md", "# Scout search log\n\n" +
                      "SCOUT.json retains exact attempts, queries, field footprints, row caps, source IDs and exclusions.\n" +
                      "Bootstrap samples follow the configured source and row limits. Scouting tests archive inputs only.\n")
    targets = result["retrieval_targets"]
    atomic_write_json(out / "sky_record.json", {"schema": "cygnus.sky_record/1", "id": plan["id"],
        "title": "Public archive acquisition audit", "kind": "workflow audit", "status": "completed",
        "outcome": "pipeline_check", "evidence": None, "date": now_utc()[:10],
        "summary": "Scouting/acquisition audit only; read source attempts and integrity states; no scientific tier earned.",
        "report": rel + "/REPORT.md", "search_log": rel + "/SEARCH_LOG.md",
        "targets": [{"name": t["name"], "ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"],
                     "frame": t.get("frame", "ICRS"), "epoch": t.get("position_epoch", "unverified"),
                     "position_source": t.get("position_source", "explicit field")} for t in targets],
        "products": [{"id": r["product"]["ref"]["product_id"], "archive": r["product"]["ref"]["archive"],
                      "sha256": r["sha256"]} for r in (acquisition or {}).get("products", []) if r.get("sha256")],
        "checks": [{"name": "Dated follow-up public archive acquisition", "state": "inconclusive",
                    "note": "operational inventory only; unavailable/manual sources and scientific review remain explicit"}]})
    entries = build_manifest(out, [p.name for p in out.iterdir() if p.name != "MANIFEST.sha256"])
    atomic_write_text(out / "MANIFEST.sha256", "".join(f"{v}  {k}\n" for k, v in entries.items()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["worker"])
    parser.add_argument("root")
    parser.add_argument("plan")
    parser.add_argument("job")
    parser.add_argument("output")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    plan = _plan(root, args.plan)
    job = json.loads(Path(args.job).read_text())
    if job["plan_sha256"] != digest(plan):
        raise ValueError("worker job lineage changed")
    atomic_write_json(Path(args.output), execute_job(root, plan, job))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
