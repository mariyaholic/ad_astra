"""Prepare event-bound T3 inputs and measure repetition in independent photometry."""
from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Mapping
from datetime import datetime
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc

RV_COLUMNS = ("time_bjd_tdb", "rv_kms", "sigma_kms")
RV_CONVENTIONS = {"time_standard": "BJD_TDB", "velocity_unit": "km/s", "rv_frame": "barycentric"}
PROVENANCE_KEYS = ("archive", "product_id", "url", "retrieved_utc", "method")
MAX_PRF_BYTES = 64 * 1024**2
_PACKET_ERRORS = (TypeError, ValueError, KeyError, OverflowError)


def _unbuilt(reason, checks=()):
    return {"built": False, "reason": str(reason), "checks": list(checks)}


def _provenance(source):
    if not isinstance(source, Mapping) or any(
            not isinstance(source.get(key), str) or not source[key].strip() for key in PROVENANCE_KEYS):
        raise ValueError("Supply an archive, product ID, HTTPS URL, retrieval time and method.")
    url = urlsplit(source["url"])
    stamp = datetime.fromisoformat(source["retrieved_utc"].replace("Z", "+00:00"))
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or any(c.isspace() or ord(c) < 32 for c in source["url"]) or stamp.utcoffset() is None):
        raise ValueError("Source provenance needs an HTTPS URL and a timezone-aware retrieval time.")
    if url.port == 0:
        raise ValueError("Source provenance needs a usable HTTPS port.")
    json.dumps(dict(source), allow_nan=False)
    return dict(source)


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Expected a finite number.")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("Expected a finite number.")
    return value


def _grid(values, minimum, maximum, *, zero_allowed=False):
    values = [_number(value) for value in islice(iter(values), maximum + 1)]
    if not minimum <= len(values) <= maximum or min(values) < 0 or (not zero_allowed and min(values) == 0):
        raise ValueError("The trial grid has an invalid count or value.")
    return values


def _relative_path(root, path):
    """Resolve aliases of a storage root and validate the path beneath it."""
    from .cloud import inside
    from .config import scratch_dir

    path = Path(path).absolute()
    for prefix, base in (("", Path(root).resolve()), ("scratch:", None)):
        base = base if base is not None else scratch_dir().resolve()
        for ancestor in reversed(path.parents):
            if ancestor.resolve() == base:
                rel = path.relative_to(ancestor).as_posix()
                inside(base, rel)
                return prefix + rel
    raise ValueError("Write T3 packets beneath the repository or configured scratch directory.")


def _packet_entry(target, event_label, event_bjd, provenance):
    if (not isinstance(target, Mapping) or not isinstance(target.get("name"), str)
            or not target["name"].strip()):
        raise ValueError("Supply the refreshed target name.")
    if not isinstance(event_label, str) or not event_label.strip():
        raise ValueError("Supply the defining event label.")
    event_bjd = _number(event_bjd)
    events = target.get("defining_events")
    if events is not None and (event_label not in events or not math.isclose(
            _number(events[event_label]), event_bjd, rel_tol=0, abs_tol=1e-8)):
        raise ValueError("The packet epoch differs from the measured defining event.")
    return {"target": target["name"], "tic": target.get("tic"), "event_label": event_label,
            "event_bjd": event_bjd, "provenance": _provenance(provenance)}


def _packet_paths(root, out_dir, entry, prefix, suffix):
    out_dir = Path(out_dir)
    if not out_dir.is_absolute():
        out_dir = Path(root) / out_dir
    label = entry["event_label"]
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", label).strip("_-")[:64]
    if not safe or safe != label:
        import hashlib
        safe = f"{safe or 'event'}_{hashlib.sha256(label.encode()).hexdigest()[:12]}"
    stem = out_dir / "t3_packets" / f"{prefix}_{safe}"
    data = stem.with_suffix(suffix)
    receipt = stem.with_suffix(".validation.json")
    entry["path"] = _relative_path(root, data)
    entry["validation"] = {"path": _relative_path(root, receipt)}
    return data, receipt


def _check(checks, name, source):
    checks.append({"name": name, "state": "passed", "source": source})


def _finish_packet(data, receipt, entry, checks):
    entry["sha256"] = sha256_file(data)
    atomic_write_json(receipt, {"schema": "cygnus.t3_validation/1", "target": entry["target"],
                               "input_sha256": entry["sha256"], "state": "passed", "checks": checks})
    entry["validation"]["sha256"] = sha256_file(receipt)
    return {"built": True, "packet": entry}


def build_prf_packet(root, out_dir, *, target, event_label, event_bjd, difference, sigma, prf,
                     positions, provenance, shifts=None, floors=(0.01, 0.03, 0.05)):
    """Validate the supplied TESS calibration and difference image before writing a packet."""
    import numpy as np

    checks = []
    try:
        entry = _packet_entry(target, event_label, event_bjd, provenance)
        source = entry["provenance"]["product_id"]
        _check(checks, "Target, defining epoch and source provenance", source)
        arrays = [np.asarray(value) for value in (difference, sigma, prf)]
        diff, err, model = arrays
        if (diff.ndim != 2 or not all(1 <= length <= 101 for length in diff.shape)
                or err.shape != diff.shape or model.shape != (117, 117)
                or any(a.dtype.kind not in "iuf" for a in arrays)):
            raise ValueError("Supply matching numeric 2D difference and error arrays and a 117×117 TESS PRF.")
        diff, err, model = (np.asarray(a, dtype=float) for a in arrays)
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            prf_sum = float(model.sum())
            peak = float(np.max(np.abs(diff) / err))
        if (not all(np.isfinite(a).all() for a in (diff, err, model)) or np.any(err <= 0)
                or np.any(model < 0) or not math.isfinite(prf_sum) or prf_sum <= 0):
            raise ValueError("The images must be finite, with positive errors and a nonnegative, nonzero PRF.")
        if not math.isfinite(peak) or peak < 3.0:
            raise ValueError("The difference-image peak S/N must be finite and at least 3.")
        _check(checks, "Difference image, uncertainty and PRF arrays", f"{source}, absolute peak S/N {peak:.3g}")
        if not isinstance(positions, Mapping) or not 2 <= len(positions) <= 20 or target["name"] not in positions:
            raise ValueError("Supply cutout positions for the target and at least one competing source.")
        coordinates = {}
        for name, pair in positions.items():
            x, y = map(_number, pair)
            if not isinstance(name, str) or not name.strip() or not (0 <= x < diff.shape[1] and 0 <= y < diff.shape[0]):
                raise ValueError("Each named source must lie within the cutout.")
            coordinates[name] = [x, y]
        if shifts is None:
            shifts = [(x, y) for x in (-0.1, 0.0, 0.1) for y in (-0.1, 0.0, 0.1)]
        shifts = [list(map(_number, (x, y))) for x, y in islice(iter(shifts), 101)]
        if not 1 <= len(shifts) <= 100:
            raise ValueError("Supply 1 to 100 finite registration shifts.")
        floors = _grid(floors, 2, 10)
        if len(set(floors)) < 2:
            raise ValueError("Supply at least two distinct model floors.")
        entry.update(instrument="TESS", pixel_unit="cutout_pixel", flux_unit="electron/s",
                     positions=coordinates, shifts=shifts, floors=floors)
        _check(checks, "Source positions and model sensitivity grids", source)
        data, receipt = _packet_paths(root, out_dir, entry, "prf", ".npz")
    except _PACKET_ERRORS as exc:
        return _unbuilt(exc, checks)

    import os
    from tempfile import NamedTemporaryFile

    data.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=data.parent, suffix=".npz", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        # Float arrays keep every member readable with allow_pickle=False, including on older NumPy.
        np.savez_compressed(temporary, difference=diff, sigma=err, prf=model)
        if temporary.stat().st_size > MAX_PRF_BYTES:
            return _unbuilt("The compressed PRF packet exceeds 64 MiB.", checks)
        os.replace(temporary, data)
        return _finish_packet(data, receipt, entry, checks)
    finally:
        temporary.unlink(missing_ok=True)


def _rv_rows(rows):
    rows = list(islice(iter(rows), 10001))
    if not 6 <= len(rows) <= 10000:
        raise ValueError("An RV packet needs 6 to 10,000 rows.")
    clean = [tuple(map(_number, (row[key] for key in RV_COLUMNS) if isinstance(row, Mapping) else row))
             for row in rows]
    if any(len(row) != 3 or row[2] <= 0 for row in clean) or len({row[0] for row in clean}) < 6:
        raise ValueError("An RV packet needs six distinct finite epochs and positive uncertainties.")
    return clean


def build_rv_packet(root, out_dir, *, target, event_label, event_bjd, rows, periods_days, provenance,
                    jitters_kms=(0.0,), time_standard="BJD_TDB", velocity_unit="km/s", rv_frame="barycentric"):
    """Write a single documented velocity series for the native transit-tied fit."""
    checks = []
    try:
        conventions = {"time_standard": time_standard, "velocity_unit": velocity_unit, "rv_frame": rv_frame}
        if conventions != RV_CONVENTIONS:
            raise ValueError("RV inputs require BJD_TDB times and barycentric velocities in km/s.")
        entry = _packet_entry(target, event_label, event_bjd, provenance)
        source = entry["provenance"]["product_id"]
        _check(checks, "Target, defining epoch and documented RV conventions", source)
        clean = _rv_rows(rows)
        periods = _grid(periods_days, 1, 32)
        jitters = _grid(jitters_kms, 1, 10, zero_allowed=True)
        entry.update(conventions, periods_days=periods, jitters_kms=jitters)
        _check(checks, "Finite velocities, distinct epochs and positive uncertainties",
               f"{source}, {len({row[0] for row in clean})} distinct epochs")
        _check(checks, "Period and jitter trial grids", source)
        data, receipt = _packet_paths(root, out_dir, entry, "rv", ".csv")
    except _PACKET_ERRORS as exc:
        return _unbuilt(exc, checks)
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(RV_COLUMNS)
    writer.writerows(clean)
    atomic_write_text(data, stream.getvalue())
    return _finish_packet(data, receipt, entry, checks)


def _stage_events(root, stage_dir, target):
    from .cloud import notebook_helpers

    out = Path(root) / stage_dir
    aliases = json.loads((out / "period_aliases.json").read_text())
    vet = json.loads((out / "vetting/vetting.json").read_text())
    record_path = out / "sky_record.json"
    record = json.loads(record_path.read_text()) if record_path.is_file() else {}
    events = notebook_helpers()["fitted_defining_events"](record, vet, aliases)
    expected = target.get("defining_events")
    if expected is not None:
        events = [e for e in events if e["label"] in expected and math.isclose(
            expected[e["label"]], e["fit"]["mid_bjd"], rel_tol=0, abs_tol=1e-8)]
    return events, aliases


def _alias_periods(aliases):
    if isinstance(aliases, Mapping):
        if "candidates" in aliases:
            aliases = [p for row in aliases["candidates"] for p in _alias_periods(row)]
        elif "aliases" in aliases:
            aliases = aliases["aliases"]
        elif "allowed_periods_days" in aliases:
            aliases = aliases["allowed_periods_days"]
        else:
            aliases = [aliases]
    periods = set()
    for row in aliases:
        if isinstance(row, Mapping):
            if row.get("verdict", row.get("state", "allowed")) not in ("allowed", "surviving"):
                continue
            row = row.get("period_days")
        try:
            period = _number(row)
        except (TypeError, ValueError, OverflowError):
            continue
        if period > 0:
            periods.add(period)
    return sorted(periods)


def _periods_for_event(aliases, product, mid, duration):
    if isinstance(aliases, Mapping) and "candidates" in aliases and product:
        candidates = [row for row in aliases["candidates"] if row.get("product") == product
                      and (row.get("event_bjd") is None or abs(row["event_bjd"] - mid) <= duration / 2)]
        return _alias_periods({"candidates": candidates})
    return _alias_periods(aliases)


def _conventions(dataset):
    return all(dataset.get(key) == value for key, value in RV_CONVENTIONS.items())


def _exoarchive_rvs(target):
    from .multi.archives.astronomy import EXO_TAP
    from .multi.archives.base import get

    tic = target.get("tic")
    if tic is None:
        return []
    tic = int(tic)
    archive = get("exoarchive")
    # The composite table supplies exact host identity. Use epoch rows only if the
    # service exposes an RV table with explicit conventions and a series identifier.
    hosts = archive.tap_csv(EXO_TAP, f"SELECT DISTINCT TOP 8 hostname FROM pscomppars WHERE tic_id = 'TIC {tic}'",
                            timeout=15)
    if not hosts:
        return []
    columns = archive.tap_csv(EXO_TAP, "SELECT column_name FROM TAP_SCHEMA.columns WHERE table_name = 'rv'", timeout=15)
    required = {*RV_COLUMNS, *RV_CONVENTIONS, "hostname", "series_id"}
    if not required <= {column["column_name"].lower() for column in columns}:
        return []
    datasets = []
    for row in hosts:
        host = row["hostname"].replace("'", "''")
        fields = ", ".join((*RV_COLUMNS, *RV_CONVENTIONS, "series_id"))
        query = f"SELECT TOP 10001 {fields} FROM rv WHERE hostname = '{host}'"
        rows = archive.tap_csv(EXO_TAP, query, timeout=15)
        if len(rows) > 10000 or any(not r.get("series_id") for r in rows):
            continue
        for series in sorted({r["series_id"] for r in rows}):
            group = [r for r in rows if r["series_id"] == series]
            if all(_conventions(r) for r in group):
                datasets.append({**RV_CONVENTIONS, "rows": group, "provenance": {
                    "archive": "NASA Exoplanet Archive", "product_id": series, "url": EXO_TAP,
                    "retrieved_utc": now_utc(), "method": query}})
    return datasets


def _vizier_rvs(target):
    from .multi.archives.base import get

    tic = target.get("tic")
    if tic is None:
        return []
    tic = int(tic)
    archive = get("vizier")
    selection = ("SELECT TOP 16 table_name FROM TAP_SCHEMA.columns WHERE LOWER(column_name) = 'rv' "
                 "AND LOWER(description) LIKE '%barycentric%' AND unit IN ('km/s', 'km.s-1', 'km s-1')")
    datasets = []
    tables, selection_receipt = archive.query_catalogue(selection, columns=("table_name",))
    for row in tables:
        name = row["table_name"].strip("'").strip('"')
        if not re.fullmatch(r"[\w./+-]+", name):
            continue
        schema = f"SELECT column_name, unit FROM TAP_SCHEMA.columns WHERE table_name = '{name}'"
        metadata, schema_receipt = archive.query_catalogue(schema, columns=("column_name", "unit"))
        cols = {c["column_name"].strip('"').lower(): c.get("unit", "") for c in metadata}
        if ("tic" not in cols or cols.get("bjd_tdb") != "d" or cols.get("e_rv") != cols.get("rv")):
            continue
        instrument = ', "Inst" AS instrument' if "inst" in cols else (
            ', "Instrument" AS instrument' if "instrument" in cols else "")
        query = (f'SELECT TOP 10001 "BJD_TDB" AS time_bjd_tdb, "RV" AS rv_kms, '
                 f'"e_RV" AS sigma_kms{instrument} FROM "{name}" WHERE "TIC" = {tic}')
        columns = ("time_bjd_tdb", "rv_kms", "sigma_kms") + (("instrument",) if instrument else ())
        rows, receipt = archive.query_catalogue(query, columns=columns)
        if len(rows) > 10000:
            continue
        instruments = {r.get("instrument") for r in rows}
        if instrument and None in instruments:
            continue
        for inst in instruments:
            dataset = [r for r in rows if r.get("instrument") == inst]
            datasets.append({**RV_CONVENTIONS, "rows": dataset, "provenance": {
                "archive": "VizieR", "product_id": f"{name}/{inst}" if inst else name,
                "url": receipt["endpoint"], "retrieved_utc": receipt["retrieved_utc"], "method": query,
                "metadata_queries": [selection, schema],
                "catalogue_queries": [selection_receipt, schema_receipt, receipt]}})
    return datasets


def _public_rvs(target):
    from .multi.archives.base import AdapterError

    for query in (_exoarchive_rvs, _vizier_rvs):
        try:
            yield from query(target)
        except (AdapterError, OSError, KeyError, TypeError, ValueError):
            continue


def discover_archival_rvs(target, *, fetcher=None):
    """Return qualifying single-source datasets from a fetcher or the public archive."""
    from .multi.archives.base import AdapterError

    try:
        candidates = (fetcher or _public_rvs)(target)
        if isinstance(candidates, Mapping):
            candidates = [candidates]
        accepted = []
        for dataset in islice(iter(candidates), 32):
            if not isinstance(dataset, Mapping) or not _conventions(dataset):
                continue
            try:
                rows = _rv_rows(dataset["rows"])
                provenance = _provenance(dataset["provenance"])
            except _PACKET_ERRORS:
                continue
            accepted.append({**RV_CONVENTIONS, "rows": rows, "provenance": provenance})
        return accepted
    except (AdapterError, OSError, KeyError, TypeError, ValueError, RuntimeError):
        return []


def build_rv_packet_from_stage(root, t2_dir, out_dir, *, target, fetcher=None):
    """Use a measured T2 event and surviving periods to prepare an archival RV packet."""
    try:
        events, aliases = _stage_events(root, t2_dir, target)
        for event in events:
            fit = event["fit"]
            periods = _periods_for_event(aliases, event["product"], fit["mid_bjd"], fit["duration_h"] / 24)
            if 1 <= len(periods) <= 32:
                break
        else:
            return _unbuilt("RV fitting needs a measured defining event and 1 to 32 surviving periods.")
    except (OSError, TypeError, ValueError, KeyError):
        return _unbuilt("The T2 defining event or period aliases are unavailable.")
    datasets = discover_archival_rvs(target, fetcher=fetcher)
    if not datasets:
        return _unbuilt("No archival RV series had six distinct epochs with documented BJD_TDB and barycentric km/s.")
    dataset = max(datasets, key=lambda item: len({row[0] for row in item["rows"]}))
    return build_rv_packet(root, out_dir, target=target, event_label=event["label"],
                           event_bjd=event["fit"]["mid_bjd"], periods_days=periods, **dataset)


def _cached_tpf(root, t2_dir, target, event):
    from .cloud import inside
    from .config import scratch_dir

    product = event["product"]
    if not re.fullmatch(r"tess\d+-s\d+-\d+-\d+-[sxab]_lc\.fits", product):
        return None
    product = product.replace("_lc.fits", "_tp.fits")
    rec = json.loads((Path(root) / t2_dir / "sky_record.json").read_text())
    source = next((p for p in rec.get("products", []) if p["id"] == product and p.get("sha256")), None)
    if source is None:
        return None
    path = inside(scratch_dir(f"campaign_{rec['id']}"), f"tpf/{product}")
    if not path.is_file() or path.stat().st_size > MAX_PRF_BYTES or sha256_file(path) != source["sha256"]:
        return None
    return _tpf_inputs(root, path, target, event, source)


def _matches_sky_position(header, ra_deg, dec_deg):
    from astropy.coordinates import SkyCoord

    actual = SkyCoord(_number(header["RA_OBJ"]), _number(header["DEC_OBJ"]), unit="deg")
    expected = SkyCoord(_number(ra_deg), _number(dec_deg), unit="deg")
    return actual.separation(expected).arcsec <= 3


def _tpf_inputs(root, path, target, event, source):
    import numpy as np
    from astropy import units as u
    from astropy.coordinates import SkyCoord
    from astropy.io import fits
    from astropy.time import Time
    from astropy.wcs import WCS
    from .cloud import inside

    fit = event["fit"]
    mid, duration = fit["mid_bjd"], fit["duration_h"] / 24
    tic = target.get("tic")
    with fits.open(path, memmap=True) as hdus:
        header, table = hdus[1].header, hdus[1].data
        primary, aperture = hdus[0].header, hdus[2].header
        flux_col = hdus[1].columns["FLUX"]
        same_target = (int(primary.get("TICID", -1)) == int(tic) if tic is not None
                       else _matches_sky_position(primary, target["ra_deg"], target["dec_deg"]))
        if (not same_target
                or _sectors(primary.get("SECTOR")) != _sectors(source["id"])
                or header.get("TIMESYS") != "TDB" or header.get("TIMEUNIT") != "d"
                or header.get("TIMEREF") != "SOLARSYSTEM" or not header.get("BJDREFI")
                or flux_col.unit not in ("e-/s", "electron/s")
                or hdus[1].columns["FLUX_ERR"].unit != flux_col.unit):
            return None
        time = (np.asarray(table["TIME"], dtype=float) + header["BJDREFI"]
                + header.get("BJDREFF", 0) + header.get("TIMEZERO", 0))
        delta = time - mid
        flux = table["FLUX"]
        if flux.ndim != 3 or not all(1 <= length <= 101 for length in flux.shape[1:]):
            return None
        near = (table["QUALITY"] == 0) & (np.abs(delta) <= 2 * duration)
        flat = flux[near].reshape(int(near.sum()), math.prod(flux.shape[1:]))
        dt = delta[near]
        good = np.isfinite(flat).all(axis=1)
        inside_box = good & (np.abs(dt) <= 0.4 * duration)
        outside_box = good & (np.abs(dt) >= 0.75 * duration)
        if inside_box.sum() < 4 or min((outside_box & (dt < 0)).sum(), (outside_box & (dt > 0)).sum()) < 5:
            return None
        design = np.column_stack((np.ones(outside_box.sum()), dt[outside_box]))
        model, *_ = np.linalg.lstsq(design, flat[outside_box], rcond=None)
        center = np.array([1.0, dt[inside_box].mean()])
        residual = flat[outside_box] - design @ model
        in_err = table["FLUX_ERR"][near][inside_box].reshape(int(inside_box.sum()), -1)
        if not np.isfinite(in_err).all() or np.any(in_err <= 0):
            return None
        pred_var = float(center @ np.linalg.inv(design.T @ design) @ center)
        sigma = np.sqrt(residual.var(axis=0, ddof=2) * pred_var
                        + np.sum(np.square(in_err), axis=0) / inside_box.sum()**2)
        baseline = (center @ model).reshape(flux.shape[1:])
        difference = baseline - flat[inside_box].mean(axis=0).reshape(flux.shape[1:])
        wcs = WCS(aperture).celestial

    gaia = event.get("gaia_neighbours", {})
    if gaia.get("state") != "done" or not gaia.get("target_gaia") or not gaia.get("source_file"):
        return None
    field = inside(root, gaia["source_file"])
    identifiers = {str(row["source_id"]) for row in gaia.get("neighbours", ())}
    target_id = str(gaia["target_gaia"])
    identifiers.add(target_id)
    years = Time(mid, format="jd", scale="tdb").jyear - 2016.0
    positions = {}
    height, width = difference.shape
    with field.open() as stream:
        for row in csv.DictReader(stream):
            if row["source_id"] not in identifiers:
                continue
            try:
                ra, dec, pmra, pmdec = (_number(row[key]) for key in ("ra", "dec", "pmra", "pmdec"))
            except (TypeError, ValueError, KeyError):
                continue
            sky = SkyCoord(ra, dec, unit="deg", frame="icrs").spherical_offsets_by(pmra * years * u.mas, pmdec * years * u.mas)
            x, y = wcs.world_to_pixel(sky)
            if 0 <= x < width and 0 <= y < height:
                name = target["name"] if row["source_id"] == target_id else f"Gaia DR3 {row['source_id']}"
                positions[name] = (float(x), float(y))
    if target["name"] not in positions or not 2 <= len(positions) <= 20:
        return None

    detector = None
    if all(key in aperture for key in ("CRPIX1P", "CRPIX2P", "CRVAL1P", "CRVAL2P")):
        x, y = positions[target["name"]]
        column = aperture["CRVAL1P"] + (x + 1 - aperture["CRPIX1P"]) * aperture.get("CDELT1P", 1)
        row = aperture["CRVAL2P"] + (y + 1 - aperture["CRPIX2P"]) * aperture.get("CDELT2P", 1)
        detector = {"sector": int(primary["SECTOR"]), "camera": int(primary["CAMERA"]),
                    "ccd": int(primary["CCD"]), "row": row, "column": column}
    return {"baseline": baseline, "difference": difference, "sigma": sigma.reshape(difference.shape), "positions": positions,
            "detector": detector,
            "provenance": {"archive": "MAST", "product_id": source["id"],
                           "url": "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:TESS/product/" + source["id"],
                           "retrieved_utc": source.get("retrieved_utc") or now_utc(), "sha256": source["sha256"],
                           "timestamp_method": ("recorded archive retrieval" if source.get("retrieved_utc")
                                                else "checksum verification of the public archive product in the T2 cache"),
                           "method": "Linear flanks minus in-event mean with propagated pixel errors. "
                                     "Gaia DR3 proper motions projected through the target-pixel WCS.",
                           "gaia": {"product_id": gaia["source_file"], "sha256": sha256_file(field),
                                    "reference_epoch": "J2016.0"}}}


def _mast_prf(detector):
    from .ingest.netio import fetch_to_file

    sector, camera, ccd = (int(detector[key]) for key in ("sector", "camera", "ccd"))
    if sector < 1 or not (1 <= camera <= 4 and 1 <= ccd <= 4):
        return None
    row, col = _number(detector["row"]), _number(detector["column"])
    group = 1 if sector <= 3 else 4
    base = (f"https://archive.stsci.edu/missions/tess/models/prf_fitsfiles/"
            f"start_s{group:04d}/cam{camera}_ccd{ccd}/")
    pattern = re.compile(rf"(tess\d+-prf-{camera}-{ccd}-row(\d+)-col(\d+)\.fits)")
    with TemporaryDirectory(prefix="cygnus-t3-prf-") as directory:
        def download(url, name):
            path = Path(directory) / name
            response = fetch_to_file(url, path, timeout_s=20, max_bytes=1024**2)
            if not response or response.get("truncated"):
                raise OSError("A TESS calibration response exceeded its size limit.")
            return path

        listing = download(base, "index.html").read_text(encoding="utf-8", errors="replace")
        links = re.findall(r"""<a\b[^>]*?\shref\s*=\s*["']([^"']+)["']""", listing, re.IGNORECASE)
        entries = [link.rsplit("/", 1)[-1] for link in links]
        files = {}
        for entry in entries + listing.splitlines():
            match = pattern.fullmatch(entry.strip())
            if match is None:
                continue
            filename, r, c = match.groups()
            key = int(r), int(c)
            if key in files and files[key] != filename:
                return None
            files[key] = filename
        if not files:
            raise OSError("The TESS PRF directory response did not list calibration FITS files.")
        weights = []
        for axis, coordinate in enumerate((row, col)):
            values = {point[axis] for point in files}
            low = max((v for v in values if v <= coordinate), default=None)
            high = min((v for v in values if v >= coordinate), default=None)
            if low is None or high is None:
                return None
            fraction = (coordinate - low) / (high - low) if high != low else 0.
            weights.append([(low, 1 - fraction), (high, fraction)] if low != high else [(low, 1.)])

        import numpy as np
        from astropy.io import fits

        calibration = np.zeros((117, 117))
        sources = []
        for r, r_weight in weights[0]:
            for c, c_weight in weights[1]:
                filename = files[(r, c)]
                url = base + filename
                path = download(url, filename)
                image, header = fits.getdata(path, ext=0, header=True)
                if (image.shape != calibration.shape or header.get("TELESCOP") != "TESS"
                        or header.get("DATATYPE") != "PRF" or header.get("NSAMP") != 9
                        or any(header.get(key) != value for key, value in
                               (("CAM", camera), ("CCD", ccd), ("CCD_RREF", r), ("CCD_CREF", c)))
                        or not np.isfinite(image).all() or np.any(image < 0) or not image.any()):
                    return None
                weight = r_weight * c_weight
                calibration += weight * image
                sources.append({"product_id": filename, "url": url, "sha256": sha256_file(path),
                                "retrieved_utc": now_utc(), "weight": weight, "version": header.get("VERSION")})
    if len({source["version"] for source in sources}) != 1:
        return None
    return {"prf": calibration, "provenance": {
        "archive": "MAST", "product_id": ", ".join(source["product_id"] for source in sources),
        "url": base, "retrieved_utc": now_utc(), "sources": sources, "detector": detector,
        "method": "Interpolate the public TESS camera and CCD PRF grid at the target detector coordinates."}}


def _prf_source(root, event, prf_array, prf_loader, target, pixels):
    calibration = prf_loader(target, event, pixels) if prf_loader else event.get("prf_calibration")
    if calibration is None and prf_array is None and prf_loader is None and pixels.get("detector"):
        calibration = _mast_prf(pixels["detector"])
    if calibration is None:
        calibration = {}
    if not isinstance(calibration, Mapping):
        return calibration, event.get("prf_provenance")
    source = calibration.get("provenance", event.get("prf_provenance", pixels.get("prf_provenance")))
    array = prf_array if prf_array is not None else calibration.get("prf")
    if array is None and calibration.get("path"):
        from astropy.io import fits
        from .cloud_diagnostics import _file

        path = _file(root, calibration, (".fits",))
        array = fits.getdata(path)
    return array, source


def build_prf_packet_from_stage(root, t2_dir, out_dir, *, target, prf_array=None, prf_loader=None, tpf_loader=None):
    """Build from T2 photometry and a supplied or pinned TESS calibration.

    A TPF loader takes the target and vetted event and supplies difference, sigma, positions and
    provenance. A PRF loader also receives that TPF payload and supplies a PRF array and provenance.
    """
    try:
        events, _ = _stage_events(root, t2_dir, target)
    except (OSError, TypeError, ValueError, KeyError):
        return _unbuilt("The T2 defining event or its source product is unavailable.")
    reason = "No measured defining event is available from T2."
    for event in events:
        try:
            pixels = tpf_loader(target, event) if tpf_loader else _cached_tpf(root, t2_dir, target, event)
            if not pixels:
                reason = ("A TESS target-pixel difference image, uncertainty and Gaia position census are required "
                          "to pair the event with a real 117×117 TESS PRF calibration.")
                continue
            calibration, prf_source = _prf_source(root, event, prf_array, prf_loader, target, pixels)
            if calibration is None:
                reason = "No real 117×117 TESS PRF calibration is available for this event."
                continue
            provenance = {**_provenance(pixels["provenance"]), "prf_calibration": _provenance(prf_source)}
            result = build_prf_packet(root, out_dir, target=target, event_label=event["label"],
                                      event_bjd=event["fit"]["mid_bjd"], difference=pixels["difference"],
                                      sigma=pixels["sigma"], prf=calibration, positions=pixels["positions"],
                                      provenance=provenance, shifts=pixels.get("shifts"))
            if result["built"]:
                return result
            reason = result["reason"]
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, ImportError) as exc:
            reason = f"PRF inputs are unavailable or unusable. {exc}"
    return _unbuilt(reason)


def _product_key(value):
    return str(value).strip().rsplit("/", 1)[-1].lower().removesuffix(".gz")


def _sectors(value):
    raw = str(value).strip()
    if raw.isdecimal():
        return {int(raw)}
    return {int(sector) for sector in re.findall(r"(?<![a-z0-9])(?:sector[\s_-]*|s)(\d+)(?![a-z0-9])", raw, re.I)}


def _mission(item):
    return " ".join(str(item.get(key) or "").lower() for key in ("instrument", "mission", "collection")).strip()


def _is_tess(item):
    description = f"{_mission(item)} {item.get('product_id', '')} {item.get('url', '')}".lower()
    return item.get("sector") is not None or any(
        marker in description for marker in ("tess", "hlsp", "qlp", "eleanor", "tglc"))


def _same_pixels(item, products, sectors):
    identifiers = [item.get("product_id"), item.get("url"), item.get("parent_product_id"), item.get("source_product_id")]
    identifiers.extend(item.get("source_products") or ())
    if any(value and _product_key(value) in products for value in identifiers):
        return True
    product = item.get("product_id")
    candidate_sectors = {sector for key in ("sector", "product_id", "url", "instrument", "mission", "collection")
                         for sector in _sectors(item.get(key))}
    if candidate_sectors & sectors:
        return True
    if _is_tess(item):
        return bool(sectors) and not candidate_sectors
    mission = _mission(item)
    if "kepler" in mission and not ("k2" in mission or _product_key(product).startswith("ktwo")):
        return any(discovery.startswith("kplr") for discovery in products)
    if "k2" in mission:
        return any(discovery.startswith("ktwo") for discovery in products)
    return False


def _mast_lightcurves(target, products, sectors, max_products, errors):
    from .multi.archives.base import AdapterError, Target, get

    archive = get("mast")
    query_target = Target.from_mapping(target)
    tess_options = {"radius_arcsec": 3} if query_target.tic is None else {}
    with TemporaryDirectory(prefix="cygnus-t3-sky-") as directory:
        dest = Path(directory) / "lightcurve.fits"
        missions = ("TESS", "Kepler", "K2") if sectors else ("Kepler", "K2")
        for mission in missions:
            options = tess_options if mission == "TESS" else {"radius_arcsec": 3, "provenance": "", "subgroup": "LLC"}
            try:
                refs = archive.discover(query_target, limit=80, collection=mission, **options)
            except (AdapterError, OSError, ValueError, RuntimeError) as exc:
                errors.append(f"{mission} discovery: {type(exc).__name__}")
                continue
            for ref in refs:
                item = {"product_id": ref.product_id, "instrument": mission,
                        "sector": ref.extra.get("sector"), "archive": ref.archive, "url": ref.url}
                if _same_pixels(item, products, sectors):
                    yield item
                    continue
                if ref.format not in ("spoc_lc", "kepler_lc") or (ref.size_bytes or 0) > MAX_PRF_BYTES:
                    continue
                if max_products == 0:
                    return
                max_products -= 1
                try:
                    path = archive.fetch(ref, dest, timeout_s=25, max_bytes=MAX_PRF_BYTES)
                    lc = archive.read(path, ref)
                    if mission == "TESS" and _sectors(lc.primary["SECTOR"]) != _sectors(item["sector"]):
                        continue
                    same_target = (int(lc.primary["TICID"]) == query_target.tic
                                   if mission == "TESS" and query_target.tic is not None
                                   else _matches_sky_position(lc.primary, query_target.ra_deg, query_target.dec_deg))
                    if not same_target:
                        continue
                    if (lc.time_scale != "TDB" or lc.time_unit != "d" or not lc.bjdref
                            or "PDCSAP" not in lc.fluxes):
                        continue
                    yield {**item, "time_bjd_tdb": lc.time_bjd + (lc.table_header.get("TIMEZERO") or 0),
                           "flux": lc.fluxes["PDCSAP"], "flux_err": lc.flux_errs.get("PDCSAP"),
                           "quality": lc.quality, "sha256": sha256_file(path), "retrieved_utc": now_utc()}
                except (AdapterError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                    errors.append(f"{ref.product_id}: {type(exc).__name__}")
                finally:
                    dest.unlink(missing_ok=True)


def _event_values(target, defining_events):
    if isinstance(defining_events, Mapping):
        events = [dict(value, label=label) if isinstance(value, Mapping) else {"label": label, "event_bjd": value}
                  for label, value in defining_events.items()]
    else:
        events = defining_events
    for index, event in enumerate(events):
        try:
            fit = event.get("fit", event)
            mid = _number(fit.get("mid_bjd", fit.get("event_bjd", fit.get("t0_bjd"))))
            duration = _number(fit.get("duration_h", target.get("duration_h"))) / 24
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        try:
            depth = _number(fit.get("depth_ppm", target.get("depth_ppm")))
        except (TypeError, ValueError, OverflowError):
            depth = None
        if duration > 0:
            yield (event.get("label", str(index + 1)), mid, duration, depth if depth and depth > 0 else None,
                   event.get("product"))


def _photometry(item):
    import numpy as np

    if "time_bjd_tdb" in item:
        epoch = item["time_bjd_tdb"]
    elif item.get("time_standard") == "BJD_TDB":
        epoch = item["time"]
    else:
        raise ValueError("Independent observations need BJD_TDB times.")
    time, flux = (np.asarray(values, dtype=float) for values in (epoch, item["flux"]))
    if time.ndim != 1 or not 2 <= time.size <= 1_000_000 or flux.shape != time.shape:
        raise ValueError("Expected matching 1D times and fluxes.")
    err = item.get("flux_err")
    err = np.asarray(err, dtype=float) if err is not None else np.full_like(time, np.nan)
    quality = np.asarray(item.get("quality", np.zeros_like(time)))
    if err.shape != time.shape or quality.shape != time.shape:
        raise ValueError("The uncertainty and quality arrays must match the cadence array.")
    finite = np.isfinite(time)
    indexes = np.flatnonzero(finite)[np.argsort(time[finite], kind="stable")]
    unique, index = np.unique(time[indexes], return_index=True)
    indexes = indexes[index]
    if unique.size < 2:
        raise ValueError("Expected distinct observation epochs.")
    good = (quality[indexes] == 0) & np.isfinite(flux[indexes]) & (flux[indexes] > 0)
    return unique, flux[indexes], err[indexes], good


def _measure_window(series, predicted, duration, expected):
    import numpy as np

    time = series[0]
    left, right = time.searchsorted((predicted - 2 * duration, predicted + 2 * duration))
    t, f, e, usable = (a[left:right] for a in series)
    delta = t - predicted
    box = usable & (np.abs(delta) <= duration / 2)
    before = usable & (delta < -0.75 * duration)
    after = usable & (delta > 0.75 * duration)
    n_in = int(box.sum())
    measured = {"state": "uncovered", "n_in": n_in, "n_out": int((before | after).sum())}
    if n_in < 3 or min(before.sum(), after.sum()) < 3:
        return measured
    box_times = delta[box]
    gaps = np.diff(np.r_[-duration / 2, box_times, duration / 2])
    if np.max(gaps) > 0.4 * duration:
        return measured
    baseline = np.interp(delta, [np.median(delta[before]), np.median(delta[after])],
                         [np.median(f[before]), np.median(f[after])])
    residual = (f / baseline - 1) * 1e6
    controls = residual[before | after]
    depth = -float(np.mean(residual[box]))
    scatter = float(np.std(controls, ddof=1))
    # Retain the full flank scatter in the uncertainty to allow cadence correlations within a transit.
    formal = 0.
    for mask in (box, before, after):
        if np.isfinite(e[mask]).all() and np.all(e[mask] > 0):
            formal += float(np.sum(np.square(e[mask] / baseline[mask] * 1e6))) / int(mask.sum())**2
    noise = max(scatter, math.sqrt(formal))
    if not all(math.isfinite(v) for v in (depth, noise)) or noise <= 0:
        measured["state"] = "inconclusive"
        return measured
    snr = depth / noise
    ratio = depth / expected if expected else None
    state = "inconclusive"
    if depth > 0 and snr >= 5 and (ratio is None or 0.3 <= ratio <= 3.0):
        state = "detected"
    elif snr >= 5:
        state = "inconsistent_dip"
    elif expected and snr < 5 and expected - max(0., depth) >= 5 * noise:
        state = "ruled_out"
    return {**measured, "state": state, "depth_ppm": depth, "scatter_ppm": scatter,
            "depth_error_ppm": noise, "snr": snr, "depth_ratio": ratio}


def _archive_items(adapters, target, products, sectors, limit, errors):
    from inspect import signature

    if adapters is None:
        yield from _mast_lightcurves(target, products, sectors, limit, errors)
        return
    sources = adapters.items() if isinstance(adapters, Mapping) else (
        ("injected", adapter) for adapter in ([adapters] if callable(adapters) else adapters))
    for name, adapter in sources:
        try:
            if callable(adapter):
                kwargs = {"limit": limit + len(products) + len(sectors)}
                try:
                    signature(adapter).bind(target, **kwargs)
                except TypeError:
                    kwargs = {}
                rows = adapter(target, **kwargs)
            else:
                rows = adapter
            if isinstance(rows, Mapping):
                rows = [rows]
            for row in islice(iter(rows), 100):
                yield {"archive": name, **row}
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            errors.append(f"{name}: {type(exc).__name__}")


def check_independent_sky(target, *, defining_events, period_aliases, discovery_products=(),
                          discovery_sectors=(), adapters=None, max_products=4):
    """Test predicted transit windows in distinct observing data.

    Injected adapters take the target and a discovery limit. They return dictionaries with product
    identity, mission, sector for TESS, BJD_TDB cadence times, flux and optional errors and quality.
    A null covers every tested alias in the admitted observing spans, including their cadence gaps.
    """
    result = {"ran": False, "state": "not_tested", "tested_epochs": [], "excluded_same_pixel": [], "products": []}
    events = list(_event_values(target, defining_events))
    ephemerides = [(i, p) for i, (_, mid, duration, _, product) in enumerate(events)
                   for p in _periods_for_event(period_aliases, product, mid, duration)]
    if not ephemerides:
        return {**result, "note": "A measured event and surviving period aliases are required."}
    if type(max_products) is not int or max_products < 1:
        return {**result, "note": "The independent archive product budget is empty."}
    discovery_products = tuple(discovery_products)
    products = {_product_key(item.get("id", item.get("product_id"))) if isinstance(item, Mapping)
                else _product_key(item) for item in discovery_products}
    sectors = {sector for value in (*discovery_sectors, *products,
                                    *(item.get(key) for item in discovery_products if isinstance(item, Mapping)
                                      for key in ("sector", "url")))
               for sector in _sectors(value)}
    errors = []
    outcomes = {}
    truncated_alias_products = {}
    invalid_duration = False
    seen = set()
    usable_products = 0
    try:
        for item in _archive_items(adapters, target, products, sectors, max_products, errors):
            pid = item.get("product_id", item.get("id"))
            if not isinstance(pid, str) or not pid.strip():
                continue
            key = _product_key(pid)
            if key in seen:
                continue
            seen.add(key)
            item = {**item, "product_id": pid}
            if _same_pixels(item, products, sectors):
                result["excluded_same_pixel"].append(pid)
                continue
            if not sectors and _is_tess(item):
                # TESS independence requires a known discovery footprint.
                continue
            if usable_products >= max_products:
                break
            try:
                series = _photometry(item)
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"{pid}: {exc}")
                continue
            usable_products += 1
            start, end = (float(series[0][i]) for i in (0, -1))
            result["products"].append({k: item[k] for k in (
                "product_id", "archive", "url", "instrument", "mission", "sector", "sha256", "retrieved_utc")
                if item.get(k) is not None} | {"start_bjd_tdb": start, "end_bjd_tdb": end})
            for event_index, period in ephemerides:
                label, t0, duration, expected, _ = events[event_index]
                if period <= duration:
                    invalid_duration = True
                    continue
                first = math.ceil((start - duration / 2 - t0) / period)
                last = math.floor((end + duration / 2 - t0) / period)
                cycle_stop = min(last + 1, first + 512)
                for k in range(first, cycle_stop):
                    predicted = t0 + k * period
                    if k == 0 or any(abs(predicted - mid) <= dur / 2 for _, mid, dur, _, _ in events):
                        continue
                    if len(result["tested_epochs"]) >= 2048:
                        cycle_stop = k
                        break
                    measurement = _measure_window(series, predicted, duration, expected)
                    result["tested_epochs"].append({
                        "event_label": label, "product_id": pid, "period_days": period,
                        "cycle": k, "predicted_bjd_tdb": predicted, "expected_depth_ppm": expected,
                        "duration_days": duration, **measurement})
                    outcomes.setdefault((event_index, period, k), set()).add(measurement["state"])
                if cycle_stop <= last:
                    truncated_alias_products.setdefault((event_index, period), []).append(pid)
    except (ImportError, OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        errors.append(f"Archive photometry: {type(exc).__name__}")
    result["ran"] = bool(outcomes)
    alias_outcomes = {}
    for (event_index, period, _), states in outcomes.items():
        alias_outcomes.setdefault((event_index, period), set()).update(states)
    if any(alias not in truncated_alias_products and "detected" in states
           and not states.intersection({"ruled_out", "inconsistent_dip"})
           for alias, states in alias_outcomes.items()):
        result.update(state="passed", note="Independent photometry contains a predicted dip at S/N ≥ 5 for an alias "
                                           "that survives the other covered windows.")
    elif (not truncated_alias_products and not invalid_duration and not errors and outcomes
          and alias_outcomes.keys() == set(ephemerides)
          and all("ruled_out" in states and not states.intersection({"detected", "inconsistent_dip"})
                  for states in outcomes.values())):
        result.update(state="failed", note="Independent photometry rules out the expected depth at ≥ 5 sigma in every "
                                           "surviving alias window within the admitted observing spans.")
    elif outcomes:
        result.update(state="inconclusive", note="The surviving aliases need additional coverage, greater precision, "
                                                 "or review of conflicting measurements.")
    else:
        result["note"] = "No usable independent light curve spans a predicted repeat epoch."
    if truncated_alias_products:
        result["truncated_aliases"] = [
            {"event_index": event_index, "period_days": period, "product_ids": product_ids}
            for (event_index, period), product_ids in truncated_alias_products.items()]
        result["note"] += " Cycle evaluation reached a prediction limit for one or more aliases."
    if invalid_duration:
        result["note"] += " Some trial periods were at most the transit duration."
    if errors:
        result["archive_errors"] = errors
        result["note"] += " Archive queries or product checks left gaps."
    return result
