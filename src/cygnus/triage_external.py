"""External ground-based archives & published transit-time / TTV checks."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
import urllib.error
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np

from . import throttle
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc

EXOFOP_URL = "https://exofop.ipac.caltech.edu/tess/target.php"
EXOCLOCK_URL = "https://www.exoclock.space/database/planets_json"
ZTF_URL = "https://irsa.ipac.caltech.edu/cgi-bin/ZTF/nph_light_curves"

_EXOCLOCK_LOCK = threading.Lock()
_ZTF_LOCK = threading.Lock()
_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


def _finite(val):
    if isinstance(val, bool):
        return None
    try:
        v = float(val)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _epoch(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (AttributeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _read_verified_cache(cache_file: Path, receipt_file: Path, *, max_age_hours: float, expected_url: str | None = None):
    """Return (receipt, raw_bytes) only when receipt, age, and file SHA-256 all verify."""
    if not (max_age_hours > 0 and cache_file.is_file() and receipt_file.is_file()):
        return None, None
    try:
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict):
            return None, None
        if expected_url is not None and receipt.get("endpoint") != expected_url:
            return None, None
        age_s = (datetime.now(timezone.utc) - _epoch(receipt.get("retrieved_utc"))).total_seconds()
        if not (0 <= age_s <= max_age_hours * 3600):
            return None, None
        actual_sha = sha256_file(cache_file)
        expected_sha = receipt.get("sha256")
        if not isinstance(expected_sha, str) or len(expected_sha) != 64 or actual_sha != expected_sha:
            return None, None
        return receipt, cache_file.read_bytes()
    except (OSError, ValueError):
        return None, None


_CONTRAST = re.compile(r"delta\s*([0-9]+(?:\.[0-9]+)?)\s*mag\s*@\s*([0-9]+(?:\.[0-9]+)?)\s*(?:\"|arcsec)", re.IGNORECASE)


def parse_contrast(text):
    """Read an ExoFOP contrast note such as 'delta 5.07 mag @ 0.5\"' as (delta_mag, sep_arcsec)."""
    match = _CONTRAST.search(str(text or ""))
    return (float(match[1]), float(match[2])) if match else (None, None)


def _imaging_rows(rows):
    """Keep high-resolution imaging rows with their stated contrast at a separation."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        dmag, sep = parse_contrast(row.get("icont"))
        out.append({"telescope": row.get("itel"), "instrument": row.get("iinst"), "type": row.get("itype"),
                    "filter": row.get("ifilt"), "date": row.get("idate"), "contrast_note": row.get("icont"),
                    "delta_mag": dmag, "contrast_sep_arcsec": sep, "group": row.get("igroup")})
    return out


def _time_series_rows(rows):
    """Keep ground-based time-series observation metadata; the photometry itself is not fetched here."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        out.append({"toi": row.get("tstoi"), "telescope": row.get("tstel"), "filter": row.get("tsfilt"),
                    "date": row.get("tsdate"), "coverage": row.get("tstcov"), "duration_min": _finite(row.get("tsdur")),
                    "aperture_arcsec": _finite(row.get("tspar")), "group": row.get("tsgroup"),
                    "notes": row.get("tsnotes")})
    return out


def _file_rows(rows):
    """Keep ExoFOP file metadata so SG1 measurement tables can be fetched by id."""
    keep = ("ftype", "fname", "fdesc", "fdate", "fuser", "fgroup", "ftag", "fid", "fext", "ftoi", "fplname")
    return [{key: row.get(key) for key in keep} for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def imaging_companion_limit(imaging_rows, depth_ppm, *, sep_arcsec=0.5):
    """Report whether any imaging row excludes companions able to mimic the depth beyond ``sep_arcsec``.

    A companion ``dm`` magnitudes fainter can produce at most ``10**(-0.4 dm)``
    of fractional depth. A contrast of at least ``-2.5 log10(depth)`` at or
    inside ``sep_arcsec`` excludes such companions outside that separation in
    the imaging band. TESS-band contrast and smaller separations stay open.
    """
    depth = _finite(depth_ppm)
    if depth is None or depth <= 0:
        return {"state": "not_tested", "note": "Nonpositive or missing depth."}
    needed = -2.5 * math.log10(depth * 1e-6)
    usable = [row for row in imaging_rows or [] if row.get("delta_mag") is not None
              and row.get("contrast_sep_arcsec") is not None and row["contrast_sep_arcsec"] <= sep_arcsec]
    if not usable:
        return {"state": "not_tested", "needed_delta_mag": round(needed, 3),
                "note": f"No imaging contrast stated at or inside {sep_arcsec} arcsec."}
    best = max(usable, key=lambda row: row["delta_mag"])
    state = "passed" if best["delta_mag"] >= needed else "inconclusive"
    return {"state": state, "needed_delta_mag": round(needed, 3), "best": best,
            "note": (f"{best['instrument']} {best['type']} reaches delta {best['delta_mag']} mag at "
                     f"{best['contrast_sep_arcsec']} arcsec; {needed:.2f} mag excludes companions able to mimic "
                     f"{depth:,.0f} ppm beyond that separation in the imaging band. Closer or unresolved "
                     "companions remain possible.")}


def query_exofop_target(tic, cache_dir, *, max_age_hours=24, opener=None):
    """Query and parse ExoFOP TESS target JSON data with atomic SHA-256 caching."""
    try:
        tic_int = int(tic)
    except (TypeError, ValueError):
        return {"state": "inconclusive", "error": "Invalid TIC identifier"}

    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache_file = cdir / f"exofop_tic{tic_int}.json"
    receipt_file = cdir / f"exofop_tic{tic_int}.receipt.json"
    url = f"{EXOFOP_URL}?id={tic_int}&json"

    cached_receipt, cached_bytes = _read_verified_cache(
        cache_file, receipt_file, max_age_hours=max_age_hours, expected_url=url,
    )
    if cached_receipt is not None and cached_bytes is not None:
        try:
            data = json.loads(cached_bytes.decode("utf-8"))
            if "files" not in data:
                raise ValueError("cached ExoFOP record predates the file listing")
            cached_receipt["cached"] = True
            cached_receipt["data"] = data
            return cached_receipt
        except (ValueError, UnicodeDecodeError):
            pass

    receipt = {
        "state": "inconclusive",
        "archive": "ExoFOP-TESS",
        "endpoint": url,
        "retrieved_utc": now_utc(),
    }
    try:
        if opener is None:
            throttle.wait(EXOFOP_URL)
            fetch_fn = lambda u: urlopen(u, timeout=30)
        else:
            fetch_fn = opener

        raw = None
        payload = None
        for attempt in range(2):
            try:
                with fetch_fn(url) as r:
                    raw = r.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024:
                    raise ValueError("ExoFOP response exceeds 4 MiB byte cap")
                payload = json.loads(raw.decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code in _TRANSIENT_HTTP_STATUSES and attempt == 0:
                    time.sleep(2.0)
                else:
                    raise
            except (TimeoutError, urllib.error.URLError, json.JSONDecodeError):
                if attempt == 0:
                    time.sleep(2.0)
                else:
                    raise

        raw_sha256 = hashlib.sha256(raw).hexdigest()

        # Parse planet_parameters alternating provider header dicts with parameter dicts
        raw_params = payload.get("planet_parameters", [])
        planet_parameters = []
        current_provider = "toi"
        current_title = "TOIs (TESS Project)"

        for item in raw_params:
            if isinstance(item, dict) and "prov" in item:
                current_provider = str(item.get("prov", "toi"))
                current_title = str(item.get("prov_title", ""))
            elif isinstance(item, dict) and ("epoch" in item or "per" in item or "toi" in item):
                prov = (
                    "user_uploaded"
                    if current_provider.lower() != "toi"
                    or "user" in current_provider.lower()
                    or "jroth" in current_title.lower()
                    else "toi"
                )
                row = {
                    "provider": prov,
                    "source_label": current_title or current_provider,
                    "toi": item.get("toi"),
                    "name": item.get("name"),
                    "t0_bjd": _finite(item.get("epoch")),
                    "epoch_err_days": _finite(item.get("epoch_e")),
                    "period_days": _finite(item.get("per")),
                    "period_err_days": _finite(item.get("per_e")),
                    "duration_h": _finite(item.get("dur")),
                    "depth_ppm": _finite(item.get("dep_p")),
                    "puser": item.get("puser"),
                    "pdate": item.get("pdate"),
                    "pnotes": item.get("pnotes"),
                }
                planet_parameters.append(row)

        parsed_data = {
            "basic_info": payload.get("basic_info", {}),
            "coordinates": payload.get("coordinates", {}),
            "tois": payload.get("tois", []),
            "planet_parameters": planet_parameters,
            "time_series_count": len(payload.get("time_series", [])),
            "files_count": len(payload.get("files", [])),
            "imaging": _imaging_rows(payload.get("imaging")),
            "time_series": _time_series_rows(payload.get("time_series")),
            "files": _file_rows(payload.get("files")),
        }

        atomic_write_text(cache_file, json.dumps(parsed_data, indent=2, allow_nan=False))
        receipt.update(
            state="passed",
            sha256=sha256_file(cache_file),
            raw_sha256=raw_sha256,
            data=parsed_data,
            cached=False,
        )
        atomic_write_json(receipt_file, {k: v for k, v in receipt.items() if k != "data"})
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
    return receipt


def query_exoclock(target, cache_dir, *, max_age_hours=24, opener=None):
    """Query and match target in ExoClock database with atomic SHA-256 caching."""
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache_file = cdir / "exoclock_planets.json"
    receipt_file = cdir / "exoclock.receipt.json"

    receipt = {
        "state": "inconclusive",
        "archive": "ExoClock",
        "endpoint": EXOCLOCK_URL,
        "retrieved_utc": now_utc(),
        "matched": False,
    }

    payload = None
    try:
        with _EXOCLOCK_LOCK, throttle.file_lock(cdir / "exoclock.lock"):
            cached_receipt, cached_bytes = _read_verified_cache(
                cache_file, receipt_file, max_age_hours=max_age_hours, expected_url=EXOCLOCK_URL,
            )
            if cached_receipt is not None and cached_bytes is not None:
                try:
                    payload = json.loads(cached_bytes.decode("utf-8"))
                    receipt["sha256"] = cached_receipt["sha256"]
                    receipt["retrieved_utc"] = cached_receipt["retrieved_utc"]
                    receipt["cached"] = True
                except (ValueError, UnicodeDecodeError):
                    payload = None

            if payload is None:
                if opener is None:
                    throttle.wait(EXOCLOCK_URL)
                    fetch_fn = lambda u: urlopen(u, timeout=45)
                else:
                    fetch_fn = opener

                raw = None
                for attempt in range(2):
                    try:
                        with fetch_fn(EXOCLOCK_URL) as r:
                            raw = r.read(16 * 1024 * 1024 + 1)
                        break
                    except urllib.error.HTTPError as exc:
                        if exc.code in _TRANSIENT_HTTP_STATUSES and attempt == 0:
                            time.sleep(2.0)
                        else:
                            raise
                    except (TimeoutError, urllib.error.URLError):
                        if attempt == 0:
                            time.sleep(2.0)
                        else:
                            raise
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError("ExoClock response exceeds 16 MiB byte cap")

                text = raw.decode("utf-8")
                payload = json.loads(text)
                atomic_write_text(cache_file, text)
                file_sha = sha256_file(cache_file)
                receipt["sha256"] = file_sha
                receipt["cached"] = False
                atomic_write_json(receipt_file, {
                    "state": "passed",
                    "archive": "ExoClock",
                    "endpoint": EXOCLOCK_URL,
                    "retrieved_utc": receipt["retrieved_utc"],
                    "sha256": file_sha,
                })

        target_str = str(target).strip().upper()
        clean_target = target_str.replace("-", "").replace(" ", "").replace("TOI", "")

        matched_entry = None
        matched_key = None
        for key, pinfo in payload.items():
            if not isinstance(pinfo, dict):
                continue
            k_upper = str(key).upper()
            p_name = str(pinfo.get("name", "")).upper()
            p_star = str(pinfo.get("star", "")).upper()

            if target_str in k_upper or target_str in p_name or target_str in p_star:
                matched_entry = pinfo
                matched_key = key
                break
            if clean_target and clean_target in k_upper.replace("-", "").replace(" ", ""):
                matched_entry = pinfo
                matched_key = key
                break

        if matched_entry:
            ephem = {
                "t0_bjd": _finite(matched_entry.get("t0_bjd_tdb") or matched_entry.get("ephem_mid_time")),
                "epoch_err_days": _finite(matched_entry.get("t0_unc") or matched_entry.get("ephem_mid_time_e1")),
                "period_days": _finite(matched_entry.get("period_days") or matched_entry.get("ephem_period")),
                "period_err_days": _finite(matched_entry.get("period_unc") or matched_entry.get("ephem_period_e1")),
                "total_observations": int(matched_entry.get("total_observations", 0)),
                "ttv_flag": bool(matched_entry.get("ttv_flag", False)),
            }
            receipt.update(
                state="passed",
                matched=True,
                planet_key=matched_key,
                ephemeris=ephem,
            )
        else:
            receipt.update(state="passed", matched=False, note="Target not found in ExoClock database")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
    return receipt


def query_ztf_lightcurve(ra_deg, dec_deg, event, cache_dir, *, radius_arcsec=3.0, max_age_hours=24, tmag=None, opener=None):
    """Query ZTF light curve from IRSA if within northern footprint (dec >= -30)."""
    ra = _finite(ra_deg)
    dec = _finite(dec_deg)
    if ra is None or dec is None:
        return {"state": "inconclusive", "archive": "IRSA-ZTF", "error": "Invalid coordinates"}

    if dec < -30.0:
        return {
            "state": "not_tested",
            "archive": "IRSA-ZTF",
            "coverage": "outside_footprint",
            "meaningful_precision": False,
            "note": "Target declination is south of ZTF coverage (-30 deg).",
        }

    tm = _finite(tmag)
    if tm is not None and tm < 12.5:
        return {
            "state": "not_tested",
            "archive": "IRSA-ZTF",
            "coverage": "bright_saturation_limit",
            "meaningful_precision": False,
            "note": "Target brighter than ZTF saturation limit (Tmag < 12.5).",
        }

    depth_ppm = _finite((event or {}).get("depth_ppm"))
    if depth_ppm is not None and 0 < depth_ppm < 3000.0:
        return {
            "state": "not_tested",
            "archive": "IRSA-ZTF",
            "coverage": "below_precision_floor",
            "meaningful_precision": False,
            "note": "Event depth (< 3,000 ppm) is below ZTF single-epoch photometric sensitivity floor (~10–15 mmag).",
        }

    r_deg = float(radius_arcsec) / 3600.0
    params = {
        "POS": f"CIRCLE {ra} {dec} {r_deg}",
        "FORMAT": "CSV",
        "BAD_CATFLAGS_MASK": "32768",
    }
    url = ZTF_URL + "?" + urlencode(params)
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache_file = cdir / f"ztf_ra{round(ra, 4)}_dec{round(dec, 4)}.csv"
    receipt_file = cdir / f"ztf_ra{round(ra, 4)}_dec{round(dec, 4)}.receipt.json"

    receipt = {
        "state": "inconclusive",
        "archive": "IRSA-ZTF",
        "endpoint": url,
        "retrieved_utc": now_utc(),
        "time_standard": "HJD_UTC",
    }

    try:
        cached_receipt, cached_bytes = _read_verified_cache(
            cache_file, receipt_file, max_age_hours=max_age_hours, expected_url=url,
        )
        if cached_receipt is not None and cached_bytes is not None:
            raw_csv = cached_bytes
            receipt["sha256"] = cached_receipt["sha256"]
            receipt["retrieved_utc"] = cached_receipt["retrieved_utc"]
            receipt["cached"] = True
        else:
            with _ZTF_LOCK:
                if opener is None:
                    throttle.wait(ZTF_URL)
                    fetch_fn = lambda u: urlopen(u, timeout=60)
                else:
                    fetch_fn = opener

                raw_csv = None
                for attempt in range(2):
                    try:
                        with fetch_fn(url) as r:
                            raw_csv = r.read(8 * 1024 * 1024 + 1)
                        break
                    except urllib.error.HTTPError as exc:
                        if exc.code in _TRANSIENT_HTTP_STATUSES and attempt == 0:
                            time.sleep(3.0)
                        else:
                            raise
                    except (TimeoutError, urllib.error.URLError):
                        if attempt == 0:
                            time.sleep(3.0)
                        else:
                            raise

            if len(raw_csv) > 8 * 1024 * 1024:
                raise ValueError("ZTF response exceeds 8 MiB byte cap")

            text = raw_csv.decode("utf-8")
            atomic_write_text(cache_file, text)
            file_sha = sha256_file(cache_file)
            receipt["sha256"] = file_sha
            receipt["cached"] = False
            atomic_write_json(receipt_file, {
                "state": "passed",
                "archive": "IRSA-ZTF",
                "endpoint": url,
                "retrieved_utc": receipt["retrieved_utc"],
                "sha256": file_sha,
            })
            raw_csv = text.encode("utf-8")

        reader = csv.DictReader(io.StringIO(raw_csv.decode("utf-8")))
        rows = list(reader)

        n_obs = 0
        magerrs = []
        mags = []
        by_band = {}
        hjd_times = []

        for row in rows:
            catflags = _finite(row.get("catflags", 0))
            mag = _finite(row.get("mag"))
            magerr = _finite(row.get("magerr"))
            hjd = _finite(row.get("hjd") or row.get("mjd"))

            if catflags == 0 and mag is not None and magerr is not None and hjd is not None:
                n_obs += 1
                mags.append(mag)
                magerrs.append(magerr)
                hjd_times.append(hjd)
                band = (row.get("filtercode") or "").strip()
                by_band.setdefault(band, []).append(mag)

        if n_obs > 0:
            median_magerr = float(np.median(magerrs))
            mag_arr = np.array(mags)
            band_stds = [float(np.std(vals)) for vals in by_band.values() if len(vals) >= 2]
            rms_mag = float(np.median(band_stds)) if band_stds else float(np.std(mag_arr))
            scatter_ppm = float(1e6 * (1.0 - 10.0 ** (-0.4 * rms_mag)))
        else:
            median_magerr = 0.0
            scatter_ppm = 0.0

        event_depth_ppm = _finite((event or {}).get("depth_ppm")) or 0.0
        meaningful_precision = bool(n_obs >= 20 and event_depth_ppm >= 3 * scatter_ppm)

        receipt.update(
            state="passed",
            coverage="inside_footprint",
            n_obs=n_obs,
            baseline_days=float(max(hjd_times) - min(hjd_times)) if hjd_times else 0.0,
            median_magerr=median_magerr,
            scatter_ppm=scatter_ppm,
            meaningful_precision=meaningful_precision,
            note="Times in HJD_UTC (distinct from BJD_TDB).",
        )
    except (OSError, ValueError, csv.Error, UnicodeDecodeError) as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
    return receipt


def _query_asassn_asu_mirrors(ra: float, dec: float, radius_arcsec: float = 10.0) -> list[dict]:
    """Fallback VizieR ASU TSV cone lookup for ASAS-SN II/366/catv2021 when VizieR TAP fails."""
    import requests

    from .catalogue import VIZIER_ASU, _endpoints

    endpoints = _endpoints("CYGNUS_VIZIER_ASU_URLS", VIZIER_ASU, tap=False)
    params = {
        "-source": "II/366/catv2021",
        "-c": f"{ra:.7f}{dec:+.7f}",
        "-c.rs": f"{radius_arcsec:.6f}",
        "-out.max": "10",
    }
    errors = []
    for endpoint in endpoints:
        try:
            throttle.wait(endpoint)
            resp = requests.get(endpoint, params=params, timeout=(3.0, 10.0))
            if not 200 <= resp.status_code < 300:
                errors.append(f"{endpoint}: HTTP {resp.status_code}")
                continue
            text = resp.text
            if any(flag in text.lower() for flag in ("query_status=error", "query_status=overflow", "#error", "#info\terror=")):
                errors.append(f"{endpoint}: VizieR ASU error")
                continue
            lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
            if not lines:
                if "#Table\tII_366_catv2021" in text or "#Name: II/366/catv2021" in text:
                    return []
                errors.append(f"{endpoint}: unrecognized empty ASU response")
                continue
            fields = [part.strip() for part in lines[0].split("\t")]
            separators = {
                i for i, line in enumerate(lines[1:3])
                if all(set(part.strip()) == {"-"} for part in line.split("\t"))
            }
            if len(lines) < 3 or not separators:
                errors.append(f"{endpoint}: incomplete ASU table")
                continue
            rows = []
            for i, line in enumerate(lines[1:]):
                if i in separators:
                    continue
                parts = [part.strip() for part in line.split("\t")]
                if i < 2 and all(p in ("", "d", "deg", "mag", "mas/yr") for p in parts):
                    continue
                if len(parts) == len(fields):
                    rows.append(dict(zip(fields, parts)))
            return rows
        except (requests.RequestException, OSError, ValueError) as exc:
            errors.append(f"{endpoint}: {type(exc).__name__}")
    raise OSError("VizieR ASU mirrors unavailable: " + "; ".join(errors))


def query_asassn_check(ra_deg, dec_deg, tmag, event, *, vizier_querier=None):
    """Check ASAS-SN photometric precision and variable star catalog matches."""
    ra = _finite(ra_deg)
    dec = _finite(dec_deg)
    tm = _finite(tmag)
    depth_ppm = _finite((event or {}).get("depth_ppm")) or 0.0

    eligible = bool(tm is not None and tm <= 15.5 and depth_ppm >= 10000.0)
    if not eligible:
        return {
            "state": "passed",
            "archive": "ASAS-SN",
            "meaningful_precision": False,
            "variable_matches": [],
            "note": "Target fails ASAS-SN eligibility (mag > 15.5 or depth < 10 ppt).",
        }

    variable_matches = []
    try:
        if vizier_querier is not None:
            results = vizier_querier(ra, dec, radius_arcsec=10.0, catalog="II/366/catv2021")
            for r in results:
                variable_matches.append(dict(r))
        else:
            from .catalogue import CatalogueUnavailable, request_catalogue

            adql = (
                f'SELECT TOP 10 * '
                f'FROM "II/366/catv2021" WHERE 1=CONTAINS(POINT(\'ICRS\',raj2000,dej2000),'
                f'CIRCLE(\'ICRS\',{ra:.7f},{dec:.7f},{10.0 / 3600.0:.7f}))'
            )
            try:
                rows, _receipt = request_catalogue("vizier", adql)
                for row in rows:
                    variable_matches.append(dict(row))
            except (CatalogueUnavailable, OSError):
                variable_matches.extend(_query_asassn_asu_mirrors(ra, dec, 10.0))
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "state": "inconclusive",
            "archive": "ASAS-SN",
            "meaningful_precision": eligible,
            "variable_matches": [],
            "error": f"{type(exc).__name__}: {exc}",
        }

    return {
        "state": "passed",
        "archive": "ASAS-SN",
        "meaningful_precision": eligible,
        "variable_matches": variable_matches,
        "note": "Queried ASAS-SN catalog II/366/catv2021.",
    }


def run_external_archive_checks(target, event, cache_dir, *, opener=None, vizier_querier=None,
                                shared_cache_dir=None):
    """Run all external archive checks cleanly."""
    ra = target.get("ra_deg")
    dec = target.get("dec_deg")
    tic = target.get("tic")
    tmag = target.get("tmag")

    exofop = {}
    exoclock = {}
    ztf = {}
    asassn = {}
    archive_errors = []
    searched = []

    try:
        if tic is not None:
            exofop = query_exofop_target(tic, cache_dir, opener=opener)
            searched.append("ExoFOP-TESS")
            if exofop.get("error"):
                archive_errors.append(f"ExoFOP: {exofop['error']}")
    except Exception as exc:
        archive_errors.append(f"ExoFOP: {exc}")

    try:
        name = target.get("name") or f"TOI-{tic}"
        exoclock = query_exoclock(name, shared_cache_dir or cache_dir, opener=opener)
        searched.append("ExoClock")
        if exoclock.get("error"):
            archive_errors.append(f"ExoClock: {exoclock['error']}")
    except Exception as exc:
        archive_errors.append(f"ExoClock: {exc}")

    try:
        if ra is not None and dec is not None:
            ztf = query_ztf_lightcurve(ra, dec, event, cache_dir, tmag=tmag, opener=opener)
            searched.append("IRSA-ZTF")
            if ztf.get("error"):
                archive_errors.append(f"ZTF: {ztf['error']}")
    except Exception as exc:
        archive_errors.append(f"ZTF: {exc}")

    try:
        if ra is not None and dec is not None:
            asassn = query_asassn_check(ra, dec, tmag, event, vizier_querier=vizier_querier)
            searched.append("ASAS-SN")
            if asassn.get("error"):
                archive_errors.append(f"ASAS-SN: {asassn['error']}")
    except Exception as exc:
        archive_errors.append(f"ASAS-SN: {exc}")

    meaningful_ground_coverage = bool(
        (ztf.get("state") == "passed" and ztf.get("meaningful_precision"))
        or (asassn.get("state") == "passed" and asassn.get("meaningful_precision"))
    )

    return {
        "exofop_target": exofop,
        "exoclock": exoclock,
        "ztf": ztf,
        "asassn": asassn,
        "searched_archives": searched,
        "meaningful_ground_coverage": meaningful_ground_coverage,
        "archive_errors": archive_errors,
    }
