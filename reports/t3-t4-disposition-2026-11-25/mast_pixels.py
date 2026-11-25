"""Acquire public MAST catalog and calibration products for the gate audit."""

import errno
import hashlib
import io
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

import astroquery
import numpy as np
import requests
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astroquery.mast import Catalogs

MAST = "https://mast.stsci.edu/api/v0/invoke"
DOWNLOAD = "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:TESS/product/"
ARCHIVE = "https://archive.stsci.edu/missions/tess/models/prf_fitsfiles/"


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, indent=2, allow_nan=False) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(raw, encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def scalar(value):
    if np.ma.is_masked(value):
        return None
    if isinstance(value, np.generic):
        value = value.item()
    return value if not isinstance(value, float) or math.isfinite(value) else None


def catalog_query(job):
    slug, position, catalog, path = job
    ra, dec = position["ra_deg"], position["dec_deg"]
    entry = {
        "target": slug, "catalog": catalog, "utc": now(), "endpoint": MAST,
        "astroquery": astroquery.__version__, "ra_deg": ra, "dec_deg": dec,
        "frame": "ICRS", "radius_arcsec": 60, "call": "Catalogs.query_region",
    }
    client = type(Catalogs)()
    client._portal_api_connection.TIMEOUT = 18
    transfers = []
    original = client._portal_api_connection._session.send

    def capture(request, **kwargs):
        response = original(request, **kwargs)
        if response.url.rstrip("/").endswith("/invoke"):
            body = request.body.decode() if isinstance(request.body, bytes) else request.body
            transfers.append({"endpoint": response.url, "status_code": response.status_code,
                              "request": json.loads(unquote(body.removeprefix("request="))),
                              "response_sha256": sha(response.content)})
        return response

    client._portal_api_connection._session.send = capture
    entry["transfers"] = transfers
    try:
        table = client.query_region(SkyCoord(ra, dec, unit="deg", frame="icrs"),
                                    radius=60 * u.arcsec, catalog=catalog)
        keys = ("source_id", "designation", "ra", "dec", "ref_epoch", "pmra", "pmdec", "phot_g_mean_mag",
                "ID", "GAIA", "GAIAflag", "Tmag", "GAIAmag", "POSflag", "disposition", "version", "dstArcSec")
        rows = [{key: scalar(row[key]) for key in keys if key in table.colnames} for row in table]
        entry.update(state="done", row_count=len(rows), rows=rows)
    except (OSError, ValueError, RuntimeError, AttributeError) as exc:
        entry.update(state="not_tested", error_type=type(exc).__name__)
    save(path, entry)


def census(out, jobs, refresh):
    index = {}
    work = []
    for slug, position in jobs.items():
        index[slug] = {}
        for catalog in ("Gaia", "Tic"):
            path = out / "receipts" / f"{slug}-mast-{catalog.lower()}.json"
            if refresh:
                work.append((slug, position, catalog, path))
            index[slug][catalog] = path
    if work:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(catalog_query, work))
    return {slug: {cat: read(path) for cat, path in paths.items() if path.exists()}
            for slug, paths in index.items()}


def download(url, maximum):
    with requests.get(url, timeout=(8, 18), stream=True) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_content(65536):
            data.extend(block)
            if len(data) > maximum:
                raise ValueError("Archive response exceeded its size limit.")
        return bytes(data)


def calibration(detector, scratch, refresh):
    cam, ccd = detector["camera"], detector["ccd"]
    base = f"{ARCHIVE}start_s0004/cam{cam}_ccd{ccd}/"
    index = scratch / f"cam{cam}_ccd{ccd}-index.html"
    bounds = 1024**2

    def acquire(path, url):
        if path.is_file():
            if path.stat().st_size > bounds:
                raise ValueError("Calibration cache exceeded its size limit.")
            return path.read_bytes(), "local cache"
        if not refresh:
            raise FileNotFoundError(path.name)
        return download(url, bounds), "archive download"

    listing, mode = acquire(index, base)
    points = {(int(row), int(col)): name for name, row, col in re.findall(
        rf"(tess\d+-prf-{cam}-{ccd}-row(\d+)-col(\d+)\.fits)", listing.decode())}
    brackets = []
    for axis, coordinate in enumerate((detector["row"], detector["column"])):
        values = {point[axis] for point in points}
        lower = max(v for v in values if v <= coordinate)
        upper = min(v for v in values if v >= coordinate)
        frac = (coordinate - lower) / (upper - lower) if upper > lower else 0
        brackets.append([(lower, 1-frac), (upper, frac)] if upper > lower else [(lower, 1.)])
    files = []
    combined = np.zeros((117, 117))
    for (row, wy), (col, wx) in product(*brackets):
        name = points[row, col]
        url = base + name
        path = scratch / name
        raw, method = acquire(path, url)
        image, hdr = fits.getdata(io.BytesIO(raw), ext=0, header=True)
        expected = {"VERSION": "UPDATED_2.0", "TELESCOP": "TESS", "DATATYPE": "PRF",
                    "NSAMP": 9, "CAM": cam, "CCD": ccd, "CCD_RREF": row, "CCD_CREF": col}
        if (image.shape != combined.shape or not np.isfinite(image).all()
                or np.any(image < 0) or not image.any() or any(hdr.get(k) != v for k, v in expected.items())):
            raise ValueError("Calibration header or image does not match the requested detector grid.")
        files.append({"id": name, "url": url, "sha256": sha(raw), "weight": wx*wy, "utc": now(),
                      "bytes": len(raw), "version": hdr["VERSION"], "access": method})
        combined += wx * wy * image
        cache(path, raw, refresh)
    cache(index, listing, refresh)
    return combined, files, {"endpoint": base, "sha256": sha(listing), "access": mode, "utc": now()}


def cache(path, raw, refresh):
    if refresh and not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(raw)
                    stream.close()
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
                raise


def default_scratch():
    return Path.home() / ".cache" / "cygnus" / "scratch"


def get_tpf(event, scratch, refresh):
    name = event["product"].replace("_lc.fits", "_tp.fits")
    prior = scratch / "t2_t3_triage_2026_11_25" / name
    destination = scratch / "t3_t4_disposition_2026_11_25" / name
    url = DOWNLOAD + name
    for path in (prior, destination):
        if path.is_file():
            raw = path.read_bytes()
            sidecar = path.with_suffix(".receipt.json")
            meta = read(sidecar) if sidecar.exists() else {}
            if meta.get("sha256", sha(raw)) != sha(raw):
                raise ValueError("TPF bytes differ from their saved SHA-256.")
            return raw, {"id": name, "url": url, "sha256": sha(raw), "bytes": len(raw),
                         "retrieved_utc": meta.get("retrieved_utc"), "verified_utc": now(), "access": "local cache"}
    if not refresh:
        raise FileNotFoundError(name)
    raw = download(url, 75 * 1024**2)
    meta = {"id": name, "url": url, "sha256": sha(raw), "bytes": len(raw),
            "retrieved_utc": now(), "access": "archive download"}
    cache(destination, raw, refresh)
    if destination.is_file():
        save(destination.with_suffix(".receipt.json"), meta)
    return raw, meta


def wcs_positions(catalogs, tic, wcs, event_year):
    gaia = catalogs["Gaia"]["rows"]
    tics = catalogs["Tic"]["rows"]
    tic_row = next((r for r in tics if str(r["ID"]) == str(tic)), {})
    if not tic_row.get("GAIA"):
        raise ValueError("The target TIC lacks a Gaia cross-identification.")
    sources = {}
    for row in gaia:
        source = str(row["source_id"])
        key = "target" if source == str(tic_row["GAIA"]) else row["designation"]
        coord = SkyCoord(row["ra"], row["dec"], unit="deg", frame="icrs")
        pm = [row.get(key) for key in ("pmra", "pmdec")]
        propagated = all(value is not None for value in pm) and row.get("ref_epoch") is not None
        if propagated:
            motion = np.asarray(pm) * (event_year - row["ref_epoch"]) * u.mas
            coord = coord.spherical_offsets_by(*motion)
        sources[key] = {"xy": list(map(float, wcs.world_to_pixel(coord))), "gaia": source,
                        "gmag": row.get("phot_g_mean_mag"), "proper_motion_applied": propagated}
    gaia_match = {src["gaia"]: src for src in sources.values()}
    for row in tics:
        if str(row.get("GAIA")) in gaia_match:
            src = gaia_match[str(row["GAIA"])]
        else:
            coord = SkyCoord(row["ra"], row["dec"], unit="deg", frame="icrs")
            src = {"xy": list(map(float, wcs.world_to_pixel(coord))), "proper_motion_applied": False}
            sources[f"TIC {row['ID']}"] = src
        src.update(tic=str(row["ID"]), tmag=row.get("Tmag"))
    if "target" not in sources:
        raise ValueError("The target Gaia identification is absent from the cone.")
    return sources


def pixel_difference(time, flux, inside, flank):
    design = np.column_stack((np.ones(flank.sum()), time[flank]))
    coeff = np.linalg.lstsq(design, flux[flank], rcond=None)[0]
    prediction = coeff[0] + time[inside].mean() * coeff[1]
    detrended = flux - coeff[0] - time[:, None] * coeff[1]
    return prediction - flux[inside].mean(axis=0), detrended


def source_fits(diff, sigma, sky, prf, sources):
    from cygnus.analysis.prf import fit_deficit, profile_source_preference, source_model

    yy, xx = np.indices(diff.shape, dtype=float)
    grid = [float(x) for x in np.linspace(-0.2, 0.2, 11)]
    shifts = list(product(grid, repeat=2))
    positions = {key: src["xy"] for key, src in sources.items()}
    floors = (0.01, 0.03, 0.05)
    profile = profile_source_preference(diff, sigma, prf, positions, shifts=shifts, floors=floors)
    plane = [np.ones_like(diff), xx-xx.mean(), yy-yy.mean()]
    backgrounds = {"planar": plane, "measured_background": [sky]}
    chosen = {}
    for floor in floors:
        source_profiles = {}
        for label, templates in backgrounds.items():
            base = fit_deficit(diff, sigma, templates, floor=floor)
            scores = {}
            for name, (x, y) in positions.items():
                fits_at_shifts = []
                for dx, dy in shifts:
                    model = source_model(prf, diff.shape, x + dx, y + dy)
                    if model.any():
                        fit = fit_deficit(diff, sigma, [*templates, model], floor=floor)
                        if fit["amplitudes"][-1] > 0:
                            fits_at_shifts.append((fit["chi2"], fit["amplitudes"][-1], dx, dy))
                scores[name] = min(fits_at_shifts, default=(base["chi2"], 0., 0., 0.))
            source_profiles[label] = {"background_only": base, "positive_deficits": scores,
                                      "best_source": min(scores, key=scores.get)}
        chosen[str(floor)] = source_profiles
    return {"single_source": profile, "joint_models": chosen, "registration_pixel": grid,
            "joint_columns": ["chi2", "positive_deficit_electrons_per_s", "dx_pixel", "dy_pixel"],
            "floor_fraction_of_peak_difference": floors}


def pixel_audit(tic, event, catalogs, scratch, refresh):
    from astropy.time import Time
    from astropy.wcs import WCS

    from cygnus.campaign.vet import difference_image

    raw, receipt = get_tpf(event, scratch, refresh)
    mid, duration = event["mid_bjd"], event["duration_h"] / 24
    with fits.open(io.BytesIO(raw), memmap=False) as file:
        primary, header, aperture = (h.header for h in file[:3])
        if (int(primary["TICID"]) != int(tic) or primary["SECTOR"] != event["sector"]
                or header["TIMESYS"] != "TDB" or header["TIMEUNIT"] != "d"
                or header["TIMEREF"] != "SOLARSYSTEM" or file[1].columns["FLUX"].unit != "e-/s"):
            raise ValueError("TPF identity, time system or flux unit differs from the event input.")
        wcs = WCS(aperture).celestial
        data = file[1].data
        t = data["TIME"] + header["BJDREFI"] + header.get("BJDREFF", 0) + header.get("TIMEZERO", 0) - mid
        select = (data["QUALITY"] == 0) & (np.abs(t) <= duration / 2 + max(duration, 0.25))
        select &= np.isfinite(data["FLUX"]).all(axis=(1, 2)) & np.isfinite(data["FLUX_BKG"]).all(axis=(1, 2))
        time = t[select]
        inside = np.abs(time) <= 0.4 * duration
        flank = np.abs(time) > duration / 2 + 1 / 48
        if inside.sum() < 4 or min((flank & (time < 0)).sum(), (flank & (time > 0)).sum()) < 5:
            raise ValueError("TPF lacks a valid two-flank event window.")
        shape = data["FLUX"].shape[1:]
        phot = np.asarray(data["FLUX"][select], float).reshape(len(time), -1)
        bkg = np.asarray(data["FLUX_BKG"][select], float).reshape(len(time), -1)
        delta, residual = pixel_difference(time, phot, inside, flank)
        sky_delta, _ = pixel_difference(time, bkg, inside, flank)
        err = np.asarray(data["FLUX_ERR"][select][inside], float).reshape(inside.sum(), -1)
        sigma = np.sqrt(np.square(err).sum(axis=0)) / inside.sum()
        # Ten-cadence bins retain short-timescale covariance in the empirical noise floor.
        blocks = np.asarray([chunk.mean(axis=0) for side in (-1, 1)
                             for chunk in np.array_split(residual[flank & (side * time > 0)],
                                                         max(1, (flank & (side * time > 0)).sum() // 10))])
        sigma = np.hypot(sigma, blocks.std(axis=0, ddof=1) * np.sqrt(10/inside.sum() + 10/flank.sum()))
        if not np.isfinite(sigma).all() or np.any(sigma <= 0):
            raise ValueError("TPF difference errors are invalid.")
        optimal = (file[2].data & 2).ravel() > 0
        pos = {}
        for column in ("POS_CORR1", "POS_CORR2"):
            x = np.asarray(data[column][select], float)
            controls = x[flank]
            shift = np.median(x[inside]) - np.median(controls)
            pos[column] = {"shift_pixel": scalar(shift), "flank_std_pixel": scalar(controls.std(ddof=1))}
    sources = wcs_positions(catalogs, tic, wcs, Time(mid, format="jd", scale="tdb").jyear)
    x, y = sources["target"]["xy"]
    detector = {"sector": primary["SECTOR"], "camera": primary["CAMERA"], "ccd": primary["CCD"],
                "column": aperture["CRVAL1P"] + (x + 1 - aperture["CRPIX1P"]) * aperture.get("CDELT1P", 1),
                "row": aperture["CRVAL2P"] + (y + 1 - aperture["CRPIX2P"]) * aperture.get("CDELT2P", 1),
                "data_release": primary["DATA_REL"], "time_standard": "BJD_TDB"}
    flank_stats = {}
    for label, mask in (("before", flank & (time < 0)), ("event", inside), ("after", flank & (time > 0))):
        ap_flux, ap_bkg = phot[mask][:, optimal].sum(axis=1), bkg[mask][:, optimal].sum(axis=1)
        flank_stats[label] = {"n": int(mask.sum()), "median_flux_electrons_per_s": float(np.median(ap_flux)),
                              "median_background_electrons_per_s": float(np.median(ap_bkg))}
    for source in sources.values():
        if source.get("tmag") is not None:
            source["flux_ratio_from_tmag"] = 10 ** (-0.4 * (source["tmag"] - sources["target"]["tmag"]))
    # Astropy accepts a binary file object for the native centroid calculation.
    centroids = difference_image(io.BytesIO(raw), primary["RA_OBJ"], primary["DEC_OBJ"],
                                 [(event["label"], mid, duration)], seed=20261125)["events"][event["label"]]
    result = {"state": "done", "tpf": receipt, "detector": detector, "sources": sources, "event": event,
              "centroid": centroids, "position_correction": pos, "quality_mask": "QUALITY == 0",
              "aperture_window_statistics": flank_stats,
              "in_cadences": int(inside.sum()), "flank_cadences": int(flank.sum()),
              "aperture_flux_deficit_electrons_per_s": float(delta[optimal].sum()),
              "aperture_background_rise_electrons_per_s": float(-sky_delta[optimal].sum()),
              "full_stamp_flux_deficit_electrons_per_s": float(delta.sum()),
              "full_stamp_background_rise_electrons_per_s": float(-sky_delta.sum()),
              "difference_electrons_per_s": delta.reshape(shape).tolist(),
              "sigma_electrons_per_s": sigma.reshape(shape).tolist(),
              "background_difference_electrons_per_s": sky_delta.reshape(shape).tolist()}
    try:
        prf, products, index = calibration(detector, scratch / "t3_t4_disposition_2026_11_25", refresh)
        result.update(prf_products=products, calibration_index=index,
                      fit=source_fits(delta.reshape(shape), sigma.reshape(shape), sky_delta.reshape(shape), prf, sources))
    except (OSError, ValueError, KeyError) as exc:
        result.update(state="inconclusive", calibration_error=type(exc).__name__)
    return result
