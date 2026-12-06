"""Gaia DR4 context and sparse epoch-photometry alias tests for T2 triage.

Gaia DR4 (released 2026-12-02) publishes per-FOV-transit G photometry for all
sources over 2014-07-25 to 2020-01-20. The span overlaps TESS sectors 1-20 and
precedes later TESS data, so it can test period aliases of a TESS event at
predicted epochs that no TESS sector covers.

The alias test works on sparse points. Two field-of-view transits 106.5 min
apart sample the same visit, so evidence counts distinct visits, not points.
The DR4 known-issues page says epoch photometry errors need renormalisation;
the test therefore uses the robust out-of-window scatter instead of the quoted
errors. Timing uncertainty from the alias period is propagated to every
predicted epoch and points near a window edge are excluded.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .ledger import now_utc
from .throttle import wait as throttle

TAP_ENDPOINTS = ("https://gea.esac.esa.int/tap-server/tap/sync",
                 "https://gaia.ari.uni-heidelberg.de/tap/sync")
DR4_START_JD_TCB = 2456863.5   # 2014-07-25, start of the DR4 data span
DR4_END_JD_TCB = 2458868.5     # 2020-01-20, end of the DR4 data span
GAIA_TIME_ZERO = 2455197.5     # Gaia epoch times are BJD(TCB) - 2455197.5
# IAU 2006 Resolution B3: TDB = TCB - L_B (JD_TCB - T0) 86400 s + TDB0.
_L_B = 1.550519768e-8
_T0 = 2443144.5003725
_TDB0_S = -6.55e-5
VISIT_GAP_DAYS = 0.5           # FOV pairs (106.5 min) and CCD rows collapse into one visit
BYTE_CAP = 512 * 1024


def tcb_to_tdb_jd(jd_tcb: float) -> float:
    """Convert a barycentric JD in TCB to TDB (about 20 s across the DR4 span)."""
    return jd_tcb - (_L_B * (jd_tcb - _T0) * 86400.0 - _TDB0_S) / 86400.0


def gaia_time_to_bjd_tdb(gaia_time: float) -> float:
    return tcb_to_tdb_jd(gaia_time + GAIA_TIME_ZERO)


def _tap_csv(query: str, *, opener=urlopen, endpoints=TAP_ENDPOINTS, timeout=60):
    """Run one bounded ADQL query, trying each mirror; return rows and the receipt."""
    attempts = []
    for endpoint in endpoints:
        url = endpoint + "?" + urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": query})
        attempt = {"endpoint": endpoint, "query": query, "retrieved_utc": now_utc()}
        attempts.append(attempt)
        try:
            throttle(endpoint)
            with opener(url, timeout=timeout) as response:
                body = response.read(BYTE_CAP + 1)
            if len(body) > BYTE_CAP:
                raise ValueError("response exceeds the byte cap")
            text = body.decode("utf-8-sig")
            if text.lstrip().startswith("<"):
                raise ValueError("non-CSV response (VOTable error or HTML page)")
            rows = list(csv.DictReader(io.StringIO(text)))
            attempt.update(status="ok", rows=len(rows), sha256=hashlib.sha256(body).hexdigest())
            return rows, attempts
        except (OSError, ValueError, UnicodeError, csv.Error) as exc:
            attempt.update(status="error", error=f"{type(exc).__name__}: {exc}")
    return None, attempts


def dr4_identity(dr3_source_id, *, opener=urlopen) -> dict:
    """Map a Gaia DR3 source to exactly one DR4 source through the published neighbourhood table."""
    sid = str(dr3_source_id or "").strip()
    if not sid.isdigit():
        return {"state": "not_tested", "note": "No exact Gaia DR3 identifier."}
    rows, attempts = _tap_csv(
        "SELECT source_id, dr3_source_id, angular_distance, magnitude_difference, probable_match "
        f"FROM gaiadr4.dr3_neighbourhood WHERE dr3_source_id = {sid}", opener=opener)
    receipt = {"dr3_source_id": sid, "attempts": attempts}
    if rows is None:
        return {**receipt, "state": "inconclusive", "retryable": True, "note": "Gaia DR4 TAP unavailable."}
    probable = [row for row in rows if str(row.get("probable_match")).lower() == "true"]
    if len(probable) != 1:
        return {**receipt, "state": "inconclusive", "candidates": rows,
                "note": f"{len(probable)} probable DR4 matches; identity needs review."}
    row = probable[0]
    return {**receipt, "state": "passed", "dr4_source_id": row["source_id"],
            "angular_distance_mas": _finite(row.get("angular_distance")),
            "magnitude_difference": _finite(row.get("magnitude_difference"))}


_CONTEXT_QUERIES = {
    "gaia_source": "SELECT source_id, phot_g_mean_mag, ruwe, ipd_frac_multi_peak, blended, phot_g_n_obs "
                   "FROM gaiadr4.gaia_source WHERE source_id = {sid}",
    "vari_classifier_result": "SELECT classifier_name, classifier_best_class_name, classifier_best_class_prob, "
                              "prob_ea_eb, prob_ecl, prob_ew, prob_ell FROM gaiadr4.vari_classifier_result "
                              "WHERE source_id = {sid}",
    "vari_eclipsing_binary": "SELECT reference_time, frequency, frequency_error, derived_primary_ecl_depth, "
                             "derived_primary_ecl_duration, derived_secondary_ecl_phase, derived_secondary_ecl_depth, "
                             "model_type FROM gaiadr4.vari_eclipsing_binary WHERE source_id = {sid}",
    "vari_planetary_transit": "SELECT transit_reference_time, transit_period, transit_depth, transit_duration, "
                              "num_in_transit FROM gaiadr4.vari_planetary_transit WHERE source_id = {sid}",
    "nss_two_body_orbit": "SELECT solution_type, period, period_error, significance FROM gaiadr4.nss_two_body_orbit "
                          "WHERE source_id = {sid}",
    "gaia_exoplanet_candidates": "SELECT gaia_candidate_id, gaia_confirmed_id, known_system, origin, solution_type "
                                 "FROM gaiadr4.gaia_exoplanet_candidates WHERE source_id = {sid}",
}


def dr4_context(dr4_source_id, *, opener=urlopen) -> dict:
    """Collect DR4 catalogue context: astrometric quality, variability class, EB, transit and NSS rows.

    These rows are context for event identity and blending. An empty table is
    a valid result only when the query answered.
    """
    sid = str(dr4_source_id or "").strip()
    if not sid.isdigit():
        return {"state": "not_tested", "note": "No DR4 source identifier."}
    tables, errors = {}, []
    for name, template in _CONTEXT_QUERIES.items():
        rows, attempts = _tap_csv(template.format(sid=sid), opener=opener)
        tables[name] = {"rows": rows, "attempts": attempts}
        if rows is None:
            errors.append(name)
    flags = []
    if (tables["vari_eclipsing_binary"]["rows"] or []):
        flags.append("Gaia DR4 eclipsing-binary solution")
    if (tables["nss_two_body_orbit"]["rows"] or []):
        flags.append("Gaia DR4 two-body orbit")
    if (tables["vari_planetary_transit"]["rows"] or []):
        flags.append("Gaia DR4 planetary-transit solution")
    source = (tables["gaia_source"]["rows"] or [{}])[0] if tables["gaia_source"]["rows"] else {}
    ruwe = _finite(source.get("ruwe"))
    if ruwe is not None and ruwe > 1.4:
        flags.append(f"RUWE {ruwe:.2f} > 1.4")
    return {"state": "inconclusive" if errors else "passed", "dr4_source_id": sid, "tables": tables,
            "context_flags": flags, "errors": errors,
            "note": "Catalogue context for identity and blending; not a detection or a nondetection of the event."}


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    if not n:
        return None
    mid = n // 2
    return ordered[mid] if n % 2 else 0.5 * (ordered[mid - 1] + ordered[mid])


def _visits(times):
    """Count distinct visits: points closer than VISIT_GAP_DAYS share one visit."""
    count, last = 0, None
    for t in sorted(times):
        if last is None or t - last > VISIT_GAP_DAYS:
            count += 1
        last = t
    return count


def _visit_means(samples):
    """Average in-window depths per visit; returns (time, depth) per distinct visit."""
    visits, current = [], []
    for t, d in sorted(samples):
        if current and t - current[-1][0] > VISIT_GAP_DAYS:
            visits.append(current)
            current = []
        current.append((t, d))
    if current:
        visits.append(current)
    return [(group[0][0], sum(d for _, d in group) / len(group)) for group in visits]


def _depth_state(samples, depth, point_sigma_ppm, *, veto_sigma, detect_sigma, min_visits):
    """Judge one set of in-window samples (time, depth_ppm) against the expected depth."""
    visits = _visit_means(samples)
    if len(visits) < min_visits:
        return {"state": "uncovered", "in_window_visits": len(visits)}
    mean = sum(d for _, d in visits) / len(visits)
    # Points within one visit are correlated; the error of the mean uses visits.
    error = point_sigma_ppm / math.sqrt(len(visits))
    out = {"in_window_visits": len(visits), "mean_depth_ppm": mean, "mean_depth_err_ppm": error,
           "visit_depths_ppm": [round(d, 1) for _, d in visits]}
    if (depth - mean) / error >= veto_sigma:
        return {**out, "state": "vetoed"}
    # A repeat needs every visit on the dip side, not one outlier carrying the mean.
    if (mean / error >= detect_sigma and abs(mean - depth) <= 3 * error
            and all(d > 0 for _, d in visits)):
        return {**out, "state": "supported"}
    return {**out, "state": "inconclusive"}


def alias_window_test(times_bjd_tdb, flux, *, event_bjd, duration_days, depth_ppm, aliases,
                      t0_sigma_days=0.005, veto_sigma=5.0, detect_sigma=5.0, min_visits=2,
                      harmonic_tolerance=0.002) -> dict:
    """Test each period alias against sparse photometry at its predicted transit windows.

    ``aliases`` is a list of ``{"period_days": P, "n": n}`` rows, where ``n``
    divides the event separation that defined the alias; the period error is
    ``sqrt(2) * t0_sigma_days / n``. For each alias, points inside the central
    part of a predicted transit (the half duration minus three propagated
    timing sigma) are "in window". The baseline and per-point scatter come from
    points more than one full duration from every predicted transit.

    An alias is ``vetoed`` when in-window points from at least ``min_visits``
    visits sit ``veto_sigma`` below the expected depth, ``supported`` when every
    visit is on the dip side and the mean reaches ``detect_sigma`` while agreeing
    with the depth within three sigma, and ``uncovered``, ``insensitive`` or
    ``inconclusive`` otherwise.

    Windows of an integer multiple ``m P`` are a subset of the windows of ``P``,
    so flat windows cannot refute the multiple. When the shortest supported
    alias also shows the dip at windows the multiple does not predict, the
    multiple is marked ``superseded`` (a parsimony step, recorded as such).
    """
    points = [(t, f) for t, f in zip(times_bjd_tdb, flux) if _finite(t) is not None and _finite(f) is not None
              and f > 0]
    depth = _finite(depth_ppm)
    duration = _finite(duration_days)
    if not points or depth is None or depth <= 0 or duration is None or duration <= 0:
        return {"state": "not_tested", "aliases": [], "note": "No usable photometry, depth or duration."}
    half = duration / 2
    kwargs = {"veto_sigma": veto_sigma, "detect_sigma": detect_sigma, "min_visits": min_visits}
    results, windows = [], {}
    for alias in aliases:
        period = _finite(alias.get("period_days"))
        n = alias.get("n")
        if period is None or period <= duration or type(n) is not int or n < 1:
            results.append({"period_days": period, "state": "not_tested", "reason": "invalid alias"})
            continue
        period_sigma = math.sqrt(2) * t0_sigma_days / n
        inside, outside, edge = [], [], 0
        for t, f in points:
            k = round((t - event_bjd) / period)
            dt = abs(t - (event_bjd + k * period))
            timing = math.hypot(t0_sigma_days, abs(k) * period_sigma)
            if dt <= half - 3 * timing:
                inside.append((t, f, k))
            elif dt > duration + 3 * timing:
                outside.append(f)
            else:
                edge += 1
        row = {"period_days": period, "n": n, "in_window_points": len(inside), "edge_points": edge,
               "baseline_points": len(outside)}
        if len(outside) < 10:
            results.append({**row, "state": "insensitive", "reason": "fewer than 10 baseline points"})
            continue
        base = _median(outside)
        scatter = 1.4826 * _median([abs(f - base) for f in outside])
        if not base or not scatter:
            results.append({**row, "state": "insensitive", "reason": "zero baseline scatter"})
            continue
        point_sigma_ppm = scatter / base * 1e6
        row["point_sigma_ppm"] = point_sigma_ppm
        if depth < veto_sigma * point_sigma_ppm / math.sqrt(max(1, min_visits)):
            results.append({**row, "state": "insensitive", "reason": "expected depth below the point precision"})
            continue
        samples = [(t, (1 - f / base) * 1e6, k) for t, f, k in inside]
        windows[period] = (samples, point_sigma_ppm)
        results.append({**row, **_depth_state([(t, d) for t, d, _ in samples], depth, point_sigma_ppm, **kwargs)})

    survivors = [row for row in results if row["state"] not in ("vetoed",)]
    supported = sorted((row for row in results if row["state"] == "supported"), key=lambda row: row["period_days"])
    if supported:
        short = supported[0]
        samples, sigma = windows[short["period_days"]]
        for row in survivors:
            if row is short or row["state"] in ("not_tested",):
                continue
            ratio = row["period_days"] / short["period_days"]
            m = round(ratio)
            if m < 2 or abs(ratio - m) > harmonic_tolerance * m:
                continue
            extra = [(t, d) for t, d, k in samples if k % m]
            check = _depth_state(extra, depth, sigma, **kwargs)
            if check["state"] == "supported":
                row.update(state="superseded", superseded_by_period_days=short["period_days"],
                           reason=(f"dip present at {check['in_window_visits']} visits of the {short['period_days']:.6g} d "
                                   f"windows that this {m}x multiple does not predict (parsimony)"))
    states = [row["state"] for row in results]
    survivors = [row["period_days"] for row in results if row["state"] not in ("vetoed", "superseded")]
    out = {"aliases": results, "surviving_periods": survivors,
           "supported_periods": [row["period_days"] for row in results if row["state"] == "supported"],
           "vetoed": states.count("vetoed"), "superseded": states.count("superseded"), "tested": len(results)}
    if not results:
        out.update(state="not_tested", note="No aliases to test.")
    elif len(survivors) == 1 and states.count("vetoed") + states.count("superseded") == len(results) - 1:
        selected = next(row for row in results if row["period_days"] == survivors[0])
        out.update(state="passed", selected_period_days=survivors[0], selected_state=selected["state"],
                   note="Every other alias is refuted or superseded at its predicted windows; one alias survives.")
    elif not survivors:
        out.update(state="failed", note="Every alias is refuted at its predicted windows.")
    else:
        out.update(state="inconclusive", note=f"{len(survivors)} aliases survive the sparse windows.")
    return out


# Column names differ between Gaia releases and DataLink data models. Read only
# names that carry the documented meaning and fail closed otherwise.
_TIME_COLUMNS = ("g_transit_time", "g_obs_time")
_FLUX_COLUMNS = ("g_transit_flux", "g_flux")
_REJECT_COLUMNS = ("rejected_by_photometry", "rejected_by_variability", "variability_flag_g_reject")


def epoch_series_from_table(table) -> dict:
    """Extract BJD_TDB times and G fluxes from a DataLink epoch-photometry table."""
    names = set(getattr(table, "colnames", None) or getattr(table, "keys", lambda: [])())
    time_col = next((c for c in _TIME_COLUMNS if c in names), None)
    flux_col = next((c for c in _FLUX_COLUMNS if c in names), None)
    if time_col is None or flux_col is None:
        raise ValueError(f"Unrecognised Gaia epoch photometry columns: {sorted(names)}")
    reject_cols = [c for c in _REJECT_COLUMNS if c in names]
    times, fluxes, rejected = [], [], 0
    for i in range(len(table[time_col])):
        if any(str(table[c][i]).strip().lower() in {"true", "1"} for c in reject_cols):
            rejected += 1
            continue
        t, f = _finite(table[time_col][i]), _finite(table[flux_col][i])
        if t is None or f is None or f <= 0:
            continue
        times.append(gaia_time_to_bjd_tdb(t))
        fluxes.append(f)
    return {"time_bjd_tdb": times, "flux": fluxes, "time_column": time_col, "flux_column": flux_col,
            "reject_columns": reject_cols, "rejected": rejected, "time_standard": "BJD_TDB (converted from Gaia TCB)"}


EPOCH_TIMEOUT_S = 60.0
# After one DataLink failure, later targets in the same run skip the call for
# this long instead of each waiting out the timeout. They stay retryable.
BREAKER_S = 1800.0
DATALINK_URL = "https://gea.esac.esa.int/data-server/data"
DATALINK_BYTE_CAP = 16 * 1024 * 1024

_BREAKER = {"open_until": 0.0, "reason": None, "opened_utc": None}
_BREAKER_LOCK = threading.Lock()


def reset_breaker() -> None:
    with _BREAKER_LOCK:
        _BREAKER.update(open_until=0.0, reason=None, opened_utc=None)


def breaker_state() -> dict:
    with _BREAKER_LOCK:
        return {"open": time.monotonic() < _BREAKER["open_until"], "reason": _BREAKER["reason"],
                "opened_utc": _BREAKER["opened_utc"]}


def _trip(reason: str) -> None:
    with _BREAKER_LOCK:
        _BREAKER.update(open_until=time.monotonic() + BREAKER_S, reason=reason, opened_utc=now_utc())


def _http_loader(source):
    """Direct DataLink request for environments without astroquery.

    Mirrors astroquery's ``Gaia.load_data`` parameters. The response is a
    VOTable or a zip of VOTables. On 2026-12-06 a live DR4 response parsed to
    the same series as the bulk files. The server rejects the older
    ``INDIVIDUAL`` data structure with HTTP 500, so the request names
    ``DATAMODEL_STANDARD``.
    """
    import io
    import zipfile
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen as _urlopen

    from astropy.io.votable import parse

    body = urlencode({"RETRIEVAL_TYPE": "EPOCH_PHOTOMETRY", "DATA_STRUCTURE": "DATAMODEL_STANDARD", "ID": str(source),
                      "RELEASE": "Gaia DR4", "FORMAT": "votable", "USE_ZIP_ALWAYS": "true"}).encode()
    with _urlopen(Request(DATALINK_URL, data=body, method="POST"), timeout=EPOCH_TIMEOUT_S) as response:
        raw = response.read(DATALINK_BYTE_CAP + 1)
    if len(raw) > DATALINK_BYTE_CAP:
        raise ValueError("DataLink response exceeds the byte cap")
    if not raw:
        raise OSError("DataLink returned an empty response")
    blobs = ([zipfile.ZipFile(io.BytesIO(raw)).read(name) for name in zipfile.ZipFile(io.BytesIO(raw)).namelist()]
             if raw[:2] == b"PK" else [raw])
    return {"http": [parse(io.BytesIO(blob)).get_first_table() for blob in blobs]}


# Bulk VOParquet route: ESA's CDN serves the full DR4 epoch_photometry product (7.2 TB, one row per
# transit, sorted by source_id) while DataLink is down. Files sit in region=<base pixel hex><base-4
# digits> folders, a nested-HEALPix prefix of the source's level-12 pixel (source_id // 2**35).
BULK_ROOT = "https://gaia-dr4.eu-1.cdn77-storage.com/Gaia/gdr4/Photometry/EpochPhotometry/"
BULK_INDEX = "_data_file_sizes.txt"
BULK_COLUMNS = ("source_id", "transit_id", "g_obs_time", "g_flux", "g_flux_error", "transit_proc_flags")
BULK_BYTE_CAP = 64 * 1024 * 1024
_BULK_INDEX_CACHE = {}


class _RangeFile(io.RawIOBase):
    """Seekable read-only view of a remote file through HTTP range requests (for Parquet footers and row groups)."""

    def __init__(self, url, size, *, opener=urlopen, cap=BULK_BYTE_CAP):
        super().__init__()
        self.url, self.size, self.pos, self.opener, self.cap, self.fetched = url, int(size), 0, opener, cap, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def readinto(self, buffer):
        want = min(len(buffer), self.size - self.pos)
        if want <= 0:
            return 0
        self.fetched += want
        if self.fetched > self.cap:
            raise ValueError(f"bulk read exceeds the {self.cap // (1024 * 1024)} MiB cap")
        request = Request(self.url, headers={"Range": f"bytes={self.pos}-{self.pos + want - 1}"})
        with self.opener(request, timeout=EPOCH_TIMEOUT_S) as response:
            data = response.read(want + 1)
        if len(data) != want:
            raise OSError(f"range read returned {len(data)} of {want} bytes")
        buffer[:want] = data
        self.pos += want
        return want


def _region_range(region):
    """Level-12 nested HEALPix pixel range [lo, hi) of a bulk region folder name."""
    pixel = int(region[0], 16)
    for digit in region[1:]:
        pixel = pixel * 4 + int(digit)
    span = 4 ** (12 - (len(region) - 1))
    return pixel * span, (pixel + 1) * span


def _bulk_index(opener=urlopen):
    """Bulk file list (relative path -> bytes), read once per process."""
    if "files" not in _BULK_INDEX_CACHE:
        with opener(BULK_ROOT + BULK_INDEX, timeout=EPOCH_TIMEOUT_S) as response:
            text = response.read(16 * 1024 * 1024).decode("utf-8")
        files = {}
        for line in text.splitlines():
            rel, _, size = line.strip().partition("\t")
            if rel.startswith("./data/region=") and size.strip().isdigit():
                files[rel[2:]] = int(size)
        if not files:
            raise ValueError("bulk index lists no epoch photometry files")
        _BULK_INDEX_CACHE["files"] = files
    return _BULK_INDEX_CACHE["files"]


def _bulk_loader(source, *, opener=urlopen):
    """Read one source's DR4 epoch photometry from the bulk VOParquet files with range requests."""
    import pyarrow.parquet as pq

    sid = int(source)
    pixel = sid // 2 ** 35
    files = _bulk_index(opener)
    regions = {rel.split("/")[1].split("=", 1)[1] for rel in files}
    region = next((r for r in regions if _region_range(r)[0] <= pixel < _region_range(r)[1]), None)
    if region is None:
        raise ValueError(f"no bulk region holds HEALPix-12 pixel {pixel}")
    candidates = sorted(rel for rel in files if rel.split("/")[1] == f"region={region}")

    def handle(rel):
        return _RangeFile(BULK_ROOT + rel, files[rel], opener=opener)

    lo, hi = 0, len(candidates) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        meta = pq.ParquetFile(handle(candidates[mid])).metadata
        column = meta.schema.to_arrow_schema().get_field_index("source_id")
        first = meta.row_group(0).column(column).statistics.min
        last = meta.row_group(meta.num_row_groups - 1).column(column).statistics.max
        if sid < first:
            hi = mid - 1
        elif sid > last:
            lo = mid + 1
        else:
            # Threaded or pre-buffered reads on a Python file object left the interpreter hanging at exit.
            table = pq.read_table(handle(candidates[mid]), columns=list(BULK_COLUMNS),
                                  filters=[("source_id", "=", sid)], use_threads=False, pre_buffer=False)
            return {"bulk": [table.to_pydict()]}, candidates[mid]
    raise ValueError(f"source {sid} lies in no bulk file of region {region}")


def _call_with_timeout(function, argument, timeout):
    """Run a blocking archive call in a daemon thread; astroquery's DataLink call has no timeout."""
    import threading

    box = {}

    def run():
        try:
            box["value"] = function(argument)
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
            box["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"DataLink request exceeded {timeout:.0f} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _series_receipt(receipt, series):
    digest = hashlib.sha256(repr((series["time_bjd_tdb"], series["flux"])).encode()).hexdigest()
    return {**receipt, "state": "passed", "series_sha256": digest, "n_points": len(series["flux"]),
            "n_visits": _visits(series["time_bjd_tdb"]), **series}


def _bulk_fallback(sid, failed, bulk):
    """Try the bulk VOParquet files after a DataLink failure; keep the DataLink receipt either way."""
    if bulk is None:
        return failed
    datalink = {k: failed[k] for k in ("service", "error", "note") if k in failed}
    receipt = {"dr4_source_id": sid, "retrieved_utc": now_utc(), "datalink": datalink,
               "service": "Gaia DR4 bulk epoch_photometry VOParquet (HTTP range reads)"}
    try:
        products, rel = bulk(sid)
        receipt["bulk_file"] = BULK_ROOT + rel
        tables = products["bulk"]
        if len(tables) != 1 or not tables[0].get("source_id"):
            raise ValueError("bulk file holds no rows for the source")
        series = epoch_series_from_table(tables[0])
    except ImportError as exc:
        return {**failed, "bulk": {"state": "not_tested", "note": f"{type(exc).__name__}: {exc}"}}
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        return {**failed, "bulk": {"state": "inconclusive", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}}
    return _series_receipt(receipt, series)


def fetch_epoch_photometry(dr4_source_id, *, loader=None, timeout=EPOCH_TIMEOUT_S, bulk="auto") -> dict:
    """Retrieve DR4 epoch photometry through DataLink, falling back to the bulk VOParquet files."""
    if bulk == "auto":
        bulk = _bulk_loader
    sid = str(dr4_source_id or "").strip()
    if not sid.isdigit():
        return {"state": "not_tested", "note": "No DR4 source identifier."}
    receipt = {"dr4_source_id": sid, "service": "Gaia archive DataLink (EPOCH_PHOTOMETRY, Gaia DR4)",
               "retrieved_utc": now_utc()}
    breaker = breaker_state()
    if breaker["open"]:
        return _bulk_fallback(sid, {**receipt, "state": "inconclusive", "retryable": True,
                                    "note": f"DataLink skipped: it failed at {breaker['opened_utc']} "
                                            f"({breaker['reason']}); the call is retried on a later run."}, bulk)
    try:
        if loader is None:
            try:
                from astroquery.gaia import Gaia
            except ImportError:
                loader = _http_loader
                receipt["route"] = "direct DataLink POST (astroquery unavailable)"
            else:
                def loader(source):
                    return Gaia.load_data(ids=[int(source)], data_release="Gaia DR4",
                                          retrieval_type="EPOCH_PHOTOMETRY", data_structure="DATAMODEL_STANDARD",
                                          format="votable", dump_to_file=False, verbose=False)
        products = _call_with_timeout(loader, sid, timeout)
        tables = [t.to_table() if hasattr(t, "to_table") else t for value in (products or {}).values() for t in value]
        if len(tables) != 1:
            raise ValueError(f"expected one epoch photometry table, got {len(tables)}")
        series = epoch_series_from_table(tables[0])
    except ImportError as exc:
        return {**receipt, "state": "not_tested", "note": f"{type(exc).__name__}: {exc}"}
    except (OSError, RuntimeError) as exc:
        # Service and network failures open the breaker; a malformed table below does not.
        _trip(f"{type(exc).__name__}: {str(exc)[:120]}")
        return _bulk_fallback(sid, {**receipt, "state": "inconclusive", "retryable": True,
                                    "error": f"{type(exc).__name__}: {str(exc)[:300]}"}, bulk)
    except (ValueError, KeyError) as exc:
        return {**receipt, "state": "inconclusive", "retryable": True, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return _series_receipt(receipt, series)


def alias_rows_for_event(aliases_doc, product, event_bjd, duration_days):
    """Collect allowed alias rows (period and divisor n) attached to one defining event."""
    rows = []
    for candidate in (aliases_doc or {}).get("candidates", []):
        epoch = _finite(candidate.get("event_bjd"))
        if candidate.get("product") != product or epoch is None or abs(epoch - event_bjd) > duration_days / 2:
            continue
        for alias in candidate.get("aliases", []):
            if alias.get("verdict", "allowed") in ("allowed", "surviving") and type(alias.get("n")) is int:
                rows.append({"period_days": alias.get("period_days"), "n": alias["n"]})
    return rows
