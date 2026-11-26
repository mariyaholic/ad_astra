"""Target queue: a ranked list drawn from a declared pool, with the ranking rule and each target's
rationale recorded (AGENTS.md: "maintain a ranked target/lead queue and explain why each lead was
prioritized").

The ranking is a transparent heuristic, not a measurement. The default for single-transit pools is

    score = depth_ppm × sqrt(duration_h) × 10^(−0.2 (Tmag − 10))

i.e. deeper, longer transits on brighter stars (photon noise ∝ flux^−½) rank higher. Sector count
would be a natural extra factor, but the archive's TOI ``sectors`` column was empty for every row
when checked (2026-09-24), so it is not used.
"""

from __future__ import annotations

import csv
import io
import math
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from . import throttle
from .ledger import now_utc

EXO_TAP = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"
EXOFOP_TOI_URL = "https://exofop.ipac.caltech.edu/tess/json/tois.csv"
EXOFOP_TOI_QUERY = urlsplit(EXOFOP_TOI_URL).query or "static CSV"
_EXOFOP_TOI_DYNAMIC = "https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv"
EXOFOP_CTOI_URL = "https://exofop.ipac.caltech.edu/tess/json/ctois.csv"
TOI_COLUMNS = ("toi", "tid", "tfopwg_disp", "ra", "dec", "st_tmag", "pl_trandep", "pl_trandurh", "pl_tranmid",
               "pl_orbper", "sectors", "toi_created", "rowupdate")
_EXOFOP_COLUMNS = ("TOI", "TIC ID", "TFOPWG Disposition", "RA", "Dec", "TESS Mag", "Depth (ppm)",
                   "Duration (hours)", "Epoch (BJD)", "Period (days)", "Sectors", "Date TOI Alerted (UTC)",
                   "Date Modified")
_EXOFOP_MAX_BYTES = 64 * 1024**2
DEFAULT_FORMULA = "depth_ppm * sqrt(duration_h) * 10**(-0.2*(tmag-10))"


class _InvalidTapResponse(RuntimeError):
    """The TOI TAP response did not contain a usable CSV table."""


def _fetch(adql: str) -> list[dict]:
    import requests

    from .ingest.netio import _RETRY_STATUS, default_session, retry_delay

    data = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
    http = default_session()
    for attempt in range(1, 4):
        throttle.wait(EXO_TAP)
        try:
            response = http.post(EXO_TAP, data=data, headers={"User-Agent": "cygnus-targets/0.1"}, timeout=120)
        except requests.RequestException as exc:
            if attempt == 3:
                raise
            retry_after = exc.response.headers.get("Retry-After") if exc.response is not None else None
        else:
            if response.status_code not in _RETRY_STATUS or attempt == 3:
                response.raise_for_status()
                body = response.text.lstrip("\ufeff").lstrip()
                if not body or body.startswith("<") or body.upper().startswith(("ERROR", "FATAL")):
                    raise _InvalidTapResponse(f"TAP error: {body[:300] or 'empty response body'}")
                reader = csv.DictReader(io.StringIO(body))
                fields = set(reader.fieldnames or ())
                required = {"toi", "tid"}
                m = re.match(r"\s*select\s+(?:top\s+\d+\s+)?(.+?)\s+from\b", adql, flags=re.IGNORECASE | re.DOTALL)
                if m and "*" not in m.group(1):
                    for col in m.group(1).split(","):
                        name = col.strip().split()[-1].strip('"').split(".")[-1]
                        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                            required.add(name)
                if not required <= fields:
                    raise _InvalidTapResponse(f"TOI TAP CSV is missing requested columns: {sorted(required - fields)}")
                return list(reader)
            retry_after = response.headers.get("Retry-After")
        time.sleep(retry_delay(attempt, retry_after))


def _is_outage_error(exc: Exception) -> bool:
    """Identify transport outages, service blocks and unusable TAP responses."""
    import requests

    if isinstance(exc, requests.HTTPError):
        status = exc.response.status_code if exc.response is not None else None
        return status in (403, 408, 429) or (status is not None and 500 <= status < 600)
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.RequestException):
        return False
    return isinstance(exc, (OSError, _InvalidTapResponse))


def _f(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _coordinate_degrees(value, *, ra: bool) -> float | None:
    """Parse colon-delimited hours or degrees, or decimal degrees."""
    value = str(value).strip()
    if ":" in value:
        match = re.fullmatch(r"([+-]?)([0-9]{1,2}):([0-9]{1,2}):([0-9]{1,2}(?:\.[0-9]+)?)", value)
        if match is None:
            return None
        sign, first, minute, second = match.groups()
        minute, second = int(minute), float(second)
        if minute >= 60 or second >= 60 or (ra and sign):
            return None
        degrees = int(first) + minute / 60 + second / 3600
        if ra:
            degrees *= 15
        elif sign == "-":
            degrees = -degrees
    else:
        degrees = _f(value)
    if degrees is None:
        return None
    valid = 0 <= degrees < 360 if ra else -90 <= degrees <= 90
    return degrees if valid else None


def exofop_toi_row(row: dict) -> dict:
    """Map the ExoFOP-TESS download columns to the TOI table schema."""
    normalized = {key: row.get(column) for key, column in zip(TOI_COLUMNS, _EXOFOP_COLUMNS, strict=True)}
    normalized["ra"] = _coordinate_degrees(normalized["ra"], ra=True)
    normalized["dec"] = _coordinate_degrees(normalized["dec"], ra=False)
    return normalized


class _ExofopRows(list):
    def __init__(self, rows, endpoint, retrieved_utc):
        super().__init__(rows)
        self.receipt = (endpoint, urlsplit(endpoint).query or "static CSV", retrieved_utc)


class _InvalidExofopCsv(RuntimeError):
    pass


def _fetch_exofop_csv(url, required, fetch):
    if fetch is None:
        from .ingest.netio import default_session

        http = default_session()
        throttle.wait(url)
        payload = bytearray()
        with http.get(url, stream=True, timeout=12) as response:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if len(payload) + len(chunk) > _EXOFOP_MAX_BYTES:
                    raise RuntimeError("ExoFOP CSV exceeds the byte cap")
                payload.extend(chunk)
    else:
        payload = fetch(url)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if len(payload) > _EXOFOP_MAX_BYTES:
            raise RuntimeError("ExoFOP CSV exceeds the byte cap")
    stamp = now_utc()
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        if not required <= set(reader.fieldnames or ()):
            raise _InvalidExofopCsv("ExoFOP CSV is missing identity or coordinate columns")
        rows = list(reader)
    except (csv.Error, UnicodeError) as exc:
        raise _InvalidExofopCsv("ExoFOP returned invalid CSV") from exc
    if any(None in row or any(row[key] is None for key in required) for row in rows):
        raise _InvalidExofopCsv("ExoFOP CSV contains an incomplete row")
    return rows, stamp


def fetch_exofop_tois(fetch=None) -> list[dict]:
    """Read the static TOI CSV, with the dynamic export available during an outage."""
    from requests import HTTPError

    required = {"TOI", "TIC ID", "RA", "Dec"}
    endpoint = EXOFOP_TOI_URL
    try:
        rows, stamp = _fetch_exofop_csv(endpoint, required, fetch)
    except (OSError, _InvalidExofopCsv) as exc:
        if not (isinstance(exc, _InvalidExofopCsv) or _is_outage_error(exc) or
                isinstance(exc, HTTPError) and exc.response is not None and exc.response.status_code == 404):
            raise
        endpoint = _EXOFOP_TOI_DYNAMIC
        rows, stamp = _fetch_exofop_csv(endpoint, required, fetch)
    return _ExofopRows(map(exofop_toi_row, rows), endpoint, stamp)


def exofop_receipt(rows, endpoint=EXOFOP_TOI_URL) -> tuple[str, str, str]:
    if isinstance(rows, _ExofopRows):
        return rows.receipt
    return endpoint, urlsplit(endpoint).query or "static CSV", now_utc()


def fetch_exofop_ctois(fetch=None, *, unpromoted_only: bool = False) -> list[dict]:
    """Read CTOIs with their source rows and UTC retrieval time. A blank promoted TOI marks an unpromoted row."""
    endpoint = EXOFOP_CTOI_URL
    rows, stamp = _fetch_exofop_csv(endpoint, {"CTOI", "TIC ID", "Promoted to TOI", "RA", "Dec"}, fetch)
    return _ExofopRows(({
        "ctoi": row["CTOI"].strip(), "tid": row["TIC ID"].strip(),
        "promoted_to_toi": row["Promoted to TOI"].strip(),
        "ra": _coordinate_degrees(row["RA"], ra=True), "dec": _coordinate_degrees(row["Dec"], ra=False),
        "source_row": row, "catalogue_endpoint": endpoint, "catalogue_query": "static CSV", "catalogue_retrieved_utc": stamp,
    } for row in rows if not unpromoted_only or not row["Promoted to TOI"].strip()), endpoint, stamp)


def score_toi(row: dict) -> tuple[float | None, str]:
    depth, dur, tmag = _f(row.get("pl_trandep")), _f(row.get("pl_trandurh")), _f(row.get("st_tmag"))
    if None in (depth, dur, tmag):
        return None, "not ranked: depth, duration or Tmag missing in the TOI table"
    s = depth * math.sqrt(dur) * 10 ** (-0.2 * (tmag - 10))
    return s, f"depth {depth:.0f} ppm, duration {dur:.2f} h, Tmag {tmag:.2f} → score {s:.0f}"


def build_queue(params: dict, fetch=_fetch) -> dict:
    """``params``: ``source`` (only ``nasa_exoplanet_archive.toi``), ``where`` (ADQL condition),
    ``top`` (queue length)."""
    if params.get("source", "nasa_exoplanet_archive.toi") != "nasa_exoplanet_archive.toi":
        raise ValueError(f"unsupported pool source {params.get('source')!r}")
    where = params.get("where", "pl_orbper IS NULL AND tfopwg_disp IN ('PC','APC')")
    adql = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE {where}"
    rows = fetch(adql)
    ranked, unranked = [], []
    for r in rows:
        s, why = score_toi(r)
        entry = {"name": f"TOI-{r['toi']}", "tic": int(float(r["tid"])), "ra_deg": _f(r["ra"]), "dec_deg": _f(r["dec"]),
                 "tmag": _f(r["st_tmag"]), "depth_ppm": _f(r["pl_trandep"]), "duration_h": _f(r["pl_trandurh"]),
                 "t0_bjd": _f(r["pl_tranmid"]), "period_days": _f(r.get("pl_orbper")),
                 "disposition": r.get("tfopwg_disp") or "",
                 "toi_rowupdate": r.get("rowupdate"), "score": s, "rationale": why}
        (ranked if s is not None else unranked).append(entry)
    ranked.sort(key=lambda e: (-e["score"], e["name"]))
    for i, e in enumerate(ranked, 1):
        e["rank"] = i
    top = int(params.get("top", 20))
    return {"query": adql, "endpoint": EXO_TAP, "pool_size": len(rows), "unranked": [(e["name"], e["rationale"]) for e in unranked],
            "ranking": {"formula": DEFAULT_FORMULA, "note": "heuristic for ordering work, not a measurement"},
            "queue": ranked[:top]}


def _tic_id(value) -> int | None:
    match = re.fullmatch(r"([0-9]+)(?:\.0+)?", str(value).strip())
    try:
        return (int(match.group(1)) or None) if match else None
    except ValueError:
        return None


def bulk_fetcher(rows: list[dict]) -> Callable[[str], list[dict]]:
    """Serve exact TIC lookups from preloaded TOI rows."""
    by_tic = {}
    for row in rows:
        tid = _tic_id(row.get("tid"))
        if tid is not None:
            by_tic.setdefault(tid, []).append(row)

    def fetch(adql: str) -> list[dict]:
        m = re.search(r"\btid\s*=\s*(\d+)", adql)
        if not m:
            raise ValueError(f"bulk fetcher only covers single-TOI tid queries, got: {adql[:120]}")
        tid = int(m.group(1))
        return list(by_tic.get(tid, ()))
    return fetch


def _mirror_fetcher(fetch, fallback_exofop, exofop_fetch):
    # Callers that inject a TAP fetch can inject a mirror fetch as well.
    if fallback_exofop:
        return exofop_fetch or (fetch_exofop_tois if fetch is None else None)
    return None


def bulk_refresh_rows(rows: list[dict], *, fetch=None, chunk_size: int = 100,
                      fallback_exofop: bool = False, exofop_fetch=None) -> Callable[[str], list[dict]]:
    """Fetch current TOI rows in bounded queries and retain each TIC's query receipt."""
    from requests import RequestException

    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    tids = list(dict.fromkeys(tid for row in rows if (tid := _tic_id(row.get("tic"))) is not None))
    all_rows = []
    provenance = {}
    endpoints = {}
    mirror_fetch = _mirror_fetcher(fetch, fallback_exofop, exofop_fetch)
    mirror_lookup = None
    for start in range(0, len(tids), chunk_size):
        chunk = tids[start:start + chunk_size]
        query = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE tid IN ({', '.join(map(str, chunk))})"
        try:
            fetched = (fetch or _fetch)(query)
        except (RequestException, OSError, RuntimeError) as exc:
            if mirror_fetch is None or not _is_outage_error(exc):
                raise
            if mirror_lookup is None:
                mirror_rows = mirror_fetch()
                mirror_lookup = bulk_fetcher(mirror_rows)
                mirror_receipt = exofop_receipt(mirror_rows)
            fetched = [r for tid in chunk for r in mirror_lookup(f"tid = {tid}")]
            endpoint, query, retrieved_utc = mirror_receipt
        else:
            endpoint, retrieved_utc = EXO_TAP, now_utc()
        # Each chunk can contribute rows only for the TICs it queried.
        chunk_tids = set(chunk)
        all_rows.extend(r for r in fetched if _tic_id(r.get("tid")) in chunk_tids)
        provenance.update({tid: (query, retrieved_utc) for tid in chunk})
        endpoints.update(dict.fromkeys(chunk, endpoint))
    lookup = bulk_fetcher(all_rows)
    lookup._provenance = provenance
    lookup._catalogue_endpoints = endpoints
    return lookup


def refresh_queue_target(row: dict, fetch=None, *, fallback_exofop: bool = True, exofop_fetch=None) -> dict:
    """Re-read the exact TOI/TIC at claim time; fail closed on missing or changed identity.

    Queue CSVs are prioritization snapshots, not current ephemerides. The live TOI
    period must reach the spec so periodic targets receive an ephemeris veto.
    The query, retrieval time and archive row-update date are carried forward.
    """
    from requests import RequestException

    name = str(row.get("name") or "")
    if not re.fullmatch(r"TOI-\d+\.\d+", name):
        raise ValueError(f"invalid queued TOI identifier: {name!r}")
    tic = _tic_id(row["tic"])
    if tic is None:
        raise ValueError(f"{name}: invalid TIC identifier")
    adql = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE tid = {tic}"
    try:
        rows = (fetch or _fetch)(adql)
    except (RequestException, OSError, RuntimeError) as exc:
        mirror_fetch = _mirror_fetcher(fetch, fallback_exofop, exofop_fetch)
        if mirror_fetch is None or not _is_outage_error(exc):
            raise
        rows = mirror_fetch()
        endpoint, catalogue_query, retrieved_utc = exofop_receipt(rows)
    else:
        endpoints = getattr(fetch, "_catalogue_endpoints", None)
        provenance = getattr(fetch, "_provenance", None)
        endpoint = endpoints.get(tic, EXO_TAP) if isinstance(endpoints, dict) else EXO_TAP
        saved_query = provenance.get(tic) if isinstance(provenance, dict) else None
        catalogue_query, retrieved_utc = saved_query or (adql, now_utc())
    matches = [r for r in rows if f"TOI-{r.get('toi')}" == name
               and _tic_id(r.get("tid")) == tic]
    if len(matches) != 1:
        raise ValueError(f"{name} / TIC {tic}: expected exactly one current TOI row, got {len(matches)}")
    r = matches[0]
    epoch = _f(r.get("pl_tranmid"))
    if epoch is None:
        raise ValueError(f"{name}: current TOI row has no transit epoch")
    refreshed = dict(row)
    refreshed.update({
        "ra_deg": _f(r.get("ra")), "dec_deg": _f(r.get("dec")),
        "tmag": _f(r.get("st_tmag")), "depth_ppm": _f(r.get("pl_trandep")),
        "duration_h": _f(r.get("pl_trandurh")), "t0_bjd": epoch,
        "period_days": _f(r.get("pl_orbper")),
        "disposition": r.get("tfopwg_disp") or "",
        "toi_rowupdate": r.get("rowupdate") or "",
        "catalogue_endpoint": endpoint, "catalogue_query": catalogue_query, "catalogue_retrieved_utc": retrieved_utc,
    })
    return refreshed
