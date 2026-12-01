"""Synchronous catalogue queries with bounded mirror failover and request receipts."""

from __future__ import annotations

import csv
import io
import math
import os
import re
import time
from urllib.parse import urlencode, urlsplit

from .ledger import now_utc

SIMBAD_TAP = (
    "https://simbad.cds.unistra.fr/simbad/sim-tap/sync",
    "https://simbad.idia.ac.za/simbad/sim-tap/sync",
    "https://simbad.cfa.harvard.edu/simbad/sim-tap/sync",
)
VIZIER_TAP = (
    "https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync",
    "https://tapvizier1.cds.unistra.fr/TAPVizieR/tap/sync",
)
VIZIER_ASU = (
    "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv",
    "https://vizier.idia.ac.za/viz-bin/asu-tsv",
)
EXOARCHIVE_TAP = ("https://exoplanetarchive.ipac.caltech.edu/TAP/sync",)
VSX_COLUMNS = ("Name", "Type", "Period", "RAJ2000", "DEJ2000")
_TAP_DEFAULTS = {"simbad": SIMBAD_TAP, "vizier": VIZIER_TAP, "exoarchive": EXOARCHIVE_TAP}
_HEADERS = {"User-Agent": "cygnus-catalogue/0.1", "Accept": "text/csv, text/tab-separated-values, */*"}
_RETRY_STATUS = {408, 500, 502, 503, 504}


class CatalogueResponseError(RuntimeError):
    """The response did not establish a complete result."""


class CatalogueUnavailable(RuntimeError):
    def __init__(self, service: str, attempts: list[dict]):
        self.attempts = attempts
        super().__init__(f"{service} catalogue unavailable: " + "; ".join(
            f"{a['method'] or 'query'} {a['endpoint']} ({a['error']})" for a in attempts))


def _endpoints(key: str, default: tuple[str, ...], *, tap: bool) -> tuple[str, ...]:
    value = os.environ.get(key, "").strip()
    if not value:
        return default
    urls = []
    for item in value.split(","):
        url = item.strip().rstrip("/")
        try:
            parts = urlsplit(url)
            if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                    or parts.query or parts.fragment or not parts.path or any(c.isspace() for c in url)
                    or (tap and parts.path.endswith(("/async", "/capabilities")))):
                raise ValueError
        except ValueError:
            raise ValueError(f"{key} requires comma-separated public HTTP(S) endpoint URLs") from None
        urls.append(f"{url}/sync" if tap and not parts.path.endswith("/sync") else url)
    return tuple(dict.fromkeys(urls))


def _routes(service: str, vsx: tuple | None) -> list[tuple[str, str]]:
    key = f"CYGNUS_{service.upper()}_TAP_URLS"
    explicit = bool(os.environ.get(key, "").strip())
    mirror_first = os.environ.get("CYGNUS_MIRROR_FIRST") == "1" and not explicit
    tap = [("POST", url) for url in _endpoints(key, _TAP_DEFAULTS[service], tap=True)]
    if mirror_first and service == "simbad":
        tap = [tap[2], tap[1], tap[0]]
    if vsx is None:
        return tap
    asu = [("GET", url) for url in _endpoints("CYGNUS_VIZIER_ASU_URLS", VIZIER_ASU, tap=False)]
    if explicit:
        return tap + asu
    return asu + tap if mirror_first else tap[:1] + asu + tap[1:]


def _tap_rows(text: str, columns: tuple[str, ...]) -> tuple[list[str], list[dict]]:
    body = text.lstrip("\ufeff").lstrip()
    if not body or body.startswith(("<", "{", "[")) or body.upper().startswith(("ERROR", "FATAL")):
        raise CatalogueResponseError("TAP did not return CSV")
    try:
        reader = csv.DictReader(io.StringIO(body, newline=""), strict=True)
        fields = reader.fieldnames or []
        if (not fields or not all(field.strip() for field in fields) or len(set(fields)) != len(fields)
                or not set(columns) <= set(fields)):
            raise CatalogueResponseError("TAP CSV is missing the requested columns")
        if not columns and not all(re.fullmatch(r'"?[A-Za-z_][A-Za-z0-9_.-]*"?', field.strip())
                                   for field in fields):
            raise CatalogueResponseError("TAP CSV contains an invalid column name")
        rows = list(reader)
    except csv.Error as exc:
        raise CatalogueResponseError("TAP returned malformed CSV") from exc
    if any(None in row or None in row.values() for row in rows):
        raise CatalogueResponseError("TAP returned an incomplete CSV row")
    return fields, rows


def _vsx_params(ra: float, dec: float, radius_arcsec: float, limit: int) -> dict:
    return {"-source": "B/vsx/vsx", "-c": f"{ra:.7f}{dec:+.7f}", "-c.rs": f"{radius_arcsec:.6f}",
            "-out": ",".join(VSX_COLUMNS), "-out.max": str(limit + 1)}


def _asu_rows(text: str, limit: int) -> tuple[list[str], list[dict], str | None]:
    lines, comments = [], []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            comments.append(line.strip())
        elif line.strip():
            lines.append(line)
    error_flags = ("query_status=error", "query_status=overflow", "#error", "#info\terror=")
    if any(flag in text.lower() for flag in error_flags):
        raise CatalogueResponseError("VizieR ASU did not return a complete VSX table")
    release = next((line.removeprefix("#Title: ").split(" (", 1)[0] for line in comments
                    if line.startswith("#Title: Variable Star indeX, Version ")), None)
    if not lines:
        has_table = any(line.startswith(("#Table\tB_vsx_vsx", "#Name: B/vsx/vsx")) for line in comments)
        declared = {parts[1].strip() for line in comments if line.startswith("#Column\t")
                    for parts in [line.split("\t", 2)] if len(parts) > 1}
        if has_table and set(VSX_COLUMNS) <= declared:
            return list(VSX_COLUMNS), [], release
        raise CatalogueResponseError("VizieR ASU did not identify an empty VSX table")
    fields = [part.strip() for part in lines[0].split("\t")]
    if not set(VSX_COLUMNS) <= set(fields):
        raise CatalogueResponseError("VizieR ASU is missing the requested VSX columns")
    separators = {i for i, line in enumerate(lines[1:3])
                  if all(set(part.strip()) == {"-"} for part in line.split("\t"))}
    if len(lines) < 3 or not separators:
        raise CatalogueResponseError("VizieR ASU did not return a complete VSX table")
    rows = []
    for i, line in enumerate(lines[1:]):
        if i in separators:
            continue
        parts = [part.strip() for part in line.split("\t")]
        if i < 2 and parts == ["", "", "d", "deg", "deg"]:
            continue
        if len(parts) != len(fields):
            raise CatalogueResponseError("VizieR ASU returned an incomplete VSX row")
        row = dict(zip(fields, parts))
        try:
            if not all(math.isfinite(float(row[c])) for c in ("RAJ2000", "DEJ2000")):
                raise ValueError
        except ValueError:
            raise CatalogueResponseError("VizieR ASU returned invalid VSX coordinates") from None
        rows.append(row)
    if len(rows) > limit:
        raise CatalogueResponseError("VizieR ASU exceeded the VSX row limit")
    return fields, rows, release


def request_catalogue(service: str, adql: str, *, columns: tuple[str, ...] = (),
                      vsx: tuple[float, float, float, int] | None = None,
                      timeout: tuple[float, float] = (3.0, 10.0), get=None, post=None,
                      fetch=None) -> tuple[list[dict], dict]:
    """Run ADQL. VSX cones can also use the equivalent ASU query on catalogue mirrors."""
    pending = _routes(service, vsx)
    if fetch is not None:
        endpoint = next(url for method, url in pending if method == "POST")
        attempt = {"endpoint": endpoint, "query": adql, "method": None, "http_status": None}
        try:
            rows = fetch(endpoint, adql)
        except Exception as exc:
            attempt.update(error=type(exc).__name__, retrieved_utc=now_utc())
            raise CatalogueUnavailable(service, [attempt]) from exc
        attempt["retrieved_utc"] = now_utc()
        return rows, {**attempt, "columns": list(columns), "attempts": [attempt]}

    import requests

    get, post = get or requests.get, post or requests.post
    tap_params = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
    asu_params = _vsx_params(*vsx) if vsx is not None else None
    attempts = []
    for round_index in range(2):
        if not pending:
            break
        retry = []
        for method, endpoint in pending:
            is_asu = method == "GET"
            query = f"{endpoint}?{urlencode(asu_params)}" if is_asu else adql
            for verb in ("GET",) if is_asu else ("POST", "GET"):
                attempt = {"endpoint": endpoint, "query": query, "method": verb, "http_status": None}
                attempts.append(attempt)
                try:
                    if verb == "POST":
                        response = post(endpoint, data=tap_params, headers=_HEADERS, timeout=timeout)
                    else:
                        response = get(endpoint, params=asu_params if is_asu else tap_params,
                                       headers=_HEADERS, timeout=timeout)
                    status = attempt["http_status"] = response.status_code
                    if getattr(response, "history", None):
                        effective = urlsplit(response.url)
                        attempt["effective_endpoint"] = f"{effective.scheme}://{effective.netloc.rsplit('@', 1)[-1]}{effective.path}"
                    if not 200 <= status < 300:
                        attempt["error"] = f"HTTP {status}"
                        if verb == "POST" and status in (405, 501):
                            continue
                        if status in _RETRY_STATUS:
                            retry.append((method, endpoint))
                        break
                    if is_asu:
                        fields, rows, release = _asu_rows(response.text, vsx[3])
                    else:
                        fields, rows = _tap_rows(response.text, columns)
                        release = None
                except (requests.RequestException, ConnectionError, TimeoutError) as exc:
                    attempt["error"] = type(exc).__name__
                    if isinstance(exc, (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)):
                        retry.append((method, endpoint))
                    break
                except CatalogueResponseError as exc:
                    attempt["error"] = str(exc)
                    break
                finally:
                    attempt["retrieved_utc"] = now_utc()
                if release:
                    attempt["release"] = release
                return rows, {**attempt, "columns": fields, "attempts": attempts}
        pending = retry
        if pending and round_index == 0:
            time.sleep(0.5)
    raise CatalogueUnavailable(service, attempts)
