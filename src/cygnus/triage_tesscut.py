"""Bounded, cached TESScut FFI pixel cutouts and calibrated PRF input builder."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS

from . import throttle
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc

TESSCUT_SECTOR_URL = "https://mast.stsci.edu/tesscut/api/v0.1/sector"
TESSCUT_ASTROCUT_URL = "https://mast.stsci.edu/tesscut/api/v0.1/astrocut"
MAX_TESSCUT_BYTES = 32 * 1024**2


def _finite(val):
    if isinstance(val, bool):
        return None
    try:
        v = float(val)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError, OverflowError):
        return None


def query_tesscut_sectors(ra_deg, dec_deg, *, opener=None, timeout=20):
    """Query MAST TESScut sectors available for given sky coordinates."""
    ra = _finite(ra_deg)
    dec = _finite(dec_deg)
    if ra is None or not (0 <= ra < 360) or dec is None or not (-90 <= dec <= 90):
        return {"state": "inconclusive", "archive": "MAST-TESScut", "error": "Invalid or non-finite coordinates"}

    params = {"ra": ra, "dec": dec}
    url = TESSCUT_SECTOR_URL + "?" + urlencode(params)
    receipt = {
        "state": "inconclusive",
        "archive": "MAST-TESScut",
        "endpoint": url,
        "retrieved_utc": now_utc(),
    }
    try:
        if opener is None:
            throttle.wait(TESSCUT_SECTOR_URL)
            fetch_fn = lambda u: urlopen(u, timeout=timeout)
        else:
            fetch_fn = opener

        with fetch_fn(url) as r:
            raw = r.read(1 * 1024 * 1024 + 1)
        if len(raw) > 1 * 1024 * 1024:
            raise ValueError("TESScut sector response exceeds 1 MiB byte cap")

        receipt["sha256"] = hashlib.sha256(raw).hexdigest()
        payload = json.loads(raw.decode("utf-8"))
        results = payload.get("results", [])

        sectors = []
        sector_details = {}
        for res in results:
            sec = res.get("sector")
            if sec is not None:
                try:
                    sec_int = int(sec)
                except (TypeError, ValueError):
                    continue
                if sec_int not in sectors:
                    sectors.append(sec_int)
                sector_details[str(sec_int)] = {
                    "sector": sec_int,
                    "camera": res.get("camera"),
                    "ccd": res.get("ccd"),
                    "sector_name": res.get("sectorName") or res.get("sector_name"),
                }
        sectors.sort()
        receipt.update(state="passed", sectors=sectors, sector_details=sector_details)
    except (OSError, ValueError, json.JSONDecodeError, KeyError) as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
    return receipt


def fetch_tesscut_cutout(
    ra_deg,
    dec_deg,
    sector,
    cache_dir,
    *,
    size=11,
    opener=None,
    timeout=45,
    max_bytes=MAX_TESSCUT_BYTES,
):
    """Download and cache TESScut FFI cutout zip with SHA-256 verification."""
    ra = _finite(ra_deg)
    dec = _finite(dec_deg)
    sec = _finite(sector)
    sz = _finite(size)
    if (
        ra is None
        or not (0 <= ra < 360)
        or dec is None
        or not (-90 <= dec <= 90)
        or sec is None
        or int(sec) < 1
        or sz is None
        or not (5 <= int(sz) <= 21)
    ):
        raise ValueError("Invalid parameters for fetch_tesscut_cutout")

    sec_int = int(sec)
    sz_int = int(sz)
    ra_r = round(ra, 5)
    dec_r = round(dec, 5)

    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache_key = f"tesscut_ra{ra_r}_dec{dec_r}_sec{sec_int}_sz{sz_int}"
    fits_path = cdir / f"{cache_key}.fits"
    receipt_path = cdir / f"{cache_key}.receipt.json"

    if fits_path.is_file() and receipt_path.is_file():
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if sha256_file(fits_path) == receipt.get("sha256"):
                receipt["cached"] = True
                receipt["path"] = str(fits_path)
                return receipt
        except (OSError, json.JSONDecodeError, KeyError):
            pass

    params = {"ra": ra_r, "dec": dec_r, "y": sz_int, "x": sz_int, "sector": sec_int}
    url = TESSCUT_ASTROCUT_URL + "?" + urlencode(params)

    try:
        if opener is None:
            throttle.wait(TESSCUT_ASTROCUT_URL)
            fetch_fn = lambda u: urlopen(u, timeout=timeout)
        else:
            fetch_fn = opener

        with fetch_fn(url) as r:
            zip_raw = r.read(max_bytes + 1)
        if len(zip_raw) > max_bytes:
            raise ValueError("TESScut zip download exceeds max_bytes cap")

        with zipfile.ZipFile(io.BytesIO(zip_raw)) as zf:
            fits_names = []
            for name in zf.namelist():
                if ".." in name or name.startswith("/") or name.startswith("\\"):
                    raise ValueError(f"Unsafe path traversal in zip member: {name}")
                if name.lower().endswith(".fits"):
                    fits_names.append(name)

            if len(fits_names) != 1:
                raise ValueError(f"Expected exactly 1 FITS file in zip, found {len(fits_names)}")

            fn = fits_names[0]
            info = zf.getinfo(fn)
            if info.file_size > 2 * max_bytes:
                raise ValueError(f"Uncompressed member size exceeds limit: {info.file_size}")

            with zf.open(fn) as member:
                fits_bytes = member.read(2 * max_bytes + 1)
            if len(fits_bytes) > 2 * max_bytes:
                raise ValueError(f"Uncompressed member stream exceeds limit: >{2 * max_bytes}")

        sha256 = hashlib.sha256(fits_bytes).hexdigest()
        tmp_fits = fits_path.with_suffix(".fits.tmp")
        tmp_fits.write_bytes(fits_bytes)
        tmp_fits.replace(fits_path)

        receipt = {
            "state": "passed",
            "archive": "MAST-TESScut",
            "endpoint": url,
            "product_id": f"tesscut-s{sec_int:04d}-{ra_r}-{dec_r}",
            "url": url,
            "sha256": sha256,
            "retrieved_utc": now_utc(),
            "sector": sec_int,
            "size": sz_int,
            "cached": False,
            "path": str(fits_path),
        }
        atomic_write_json(receipt_path, receipt)
        return receipt
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        return {
            "state": "inconclusive",
            "archive": "MAST-TESScut",
            "endpoint": url,
            "retrieved_utc": now_utc(),
            "error": f"{type(exc).__name__}: {exc}",
        }


def extract_tesscut_prf_inputs(
    fits_path,
    target,
    event,
    gaia_neighbors,
    *,
    provenance,
    wcs_error_bound_pix=None,
    wcs_error_provenance=None,
):
    """Extract PRF inputs and difference image from a TESScut FITS cutout."""
    with fits.open(fits_path, memmap=True) as hdul:
        if len(hdul) < 2:
            raise ValueError("FITS file must have at least 2 HDUs")
        hdr0 = hdul[0].header
        hdr1 = hdul[1].header
        telescop = str(hdr0.get("TELESCOP", "")).upper()
        if telescop != "TESS":
            raise ValueError(f"Unexpected TELESCOP: {telescop}")

        sector_exp = provenance.get("sector")
        fits_sec = _finite(hdr0.get("SECTOR"))
        if fits_sec is None or (sector_exp is not None and int(fits_sec) != int(sector_exp)):
            raise ValueError(f"Sector mismatch: fits={fits_sec}, expected={sector_exp}")
        sector_int = int(fits_sec)

        camera = int(hdr0.get("CAMERA", 0))
        ccd = int(hdr0.get("CCD", 0))
        if not (1 <= camera <= 4 and 1 <= ccd <= 4):
            raise ValueError(f"Invalid CAMERA/CCD in TESScut FITS: {camera}, {ccd}")

        bjdrefi = _finite(hdr1.get("BJDREFI", hdr0.get("BJDREFI")))
        bjdreff = _finite(hdr1.get("BJDREFF", hdr0.get("BJDREFF", 0.0))) or 0.0
        timezero = _finite(hdr1.get("TIMEZERO", hdr0.get("TIMEZERO", 0.0))) or 0.0
        timesys = str(hdr1.get("TIMESYS", hdr0.get("TIMESYS", ""))).upper()
        if bjdrefi != 2457000 or timesys != "TDB":
            raise ValueError(f"Unexpected TESScut time convention: BJDREFI={bjdrefi}, TIMESYS={timesys}")

        data1 = hdul[1].data
        if data1 is None or "TIME" not in data1.names or "FLUX" not in data1.names or "FLUX_ERR" not in data1.names:
            raise ValueError("HDU 1 missing required TIME, FLUX, or FLUX_ERR columns")

        times = np.asarray(data1["TIME"], dtype=float) + float(bjdrefi) + bjdreff + timezero
        fluxes = np.asarray(data1["FLUX"], dtype=float)
        flux_errs = np.asarray(data1["FLUX_ERR"], dtype=float)
        qualities = (
            np.asarray(data1["QUALITY"], dtype=int)
            if "QUALITY" in data1.names
            else np.zeros(len(times), dtype=int)
        )

        wcs_hdu = hdul[2] if len(hdul) > 2 else hdul[1]
        wcs_obj = WCS(wcs_hdu.header).celestial
        wcs_hdr = wcs_hdu.header

    if fluxes.ndim != 3 or not all(1 <= length <= 101 for length in fluxes.shape[1:]):
        raise ValueError("Invalid TESScut flux cube dimensions")

    valid_mask = (
        (qualities == 0)
        & np.isfinite(times)
        & np.isfinite(fluxes).all(axis=(1, 2))
        & np.isfinite(flux_errs).all(axis=(1, 2))
        & np.all(flux_errs > 0, axis=(1, 2))
    )
    times = times[valid_mask]
    fluxes = fluxes[valid_mask]
    flux_errs = flux_errs[valid_mask]

    mid_bjd = float(event["mid_bjd"])
    dur_h = float(event["duration_h"])
    dt = np.abs(times - mid_bjd)

    in_mask = dt <= (dur_h / 48.0)
    flank_mask = ((dur_h / 24.0) <= dt) & (dt <= (4.0 * dur_h / 24.0))
    if np.count_nonzero(flank_mask) < 10:
        flank_mask = ((0.75 * dur_h / 24.0) <= dt) & (dt <= (3.0 * dur_h / 24.0))

    n_in = int(np.count_nonzero(in_mask))
    n_flank = int(np.count_nonzero(flank_mask))
    if n_in < 4 or n_flank < 10:
        raise ValueError(f"Insufficient cadences: in-event={n_in} (need >=4), flank={n_flank} (need >=10)")

    in_flux = fluxes[in_mask]
    oot_flux = fluxes[flank_mask]

    baseline = np.median(oot_flux, axis=0)
    in_img = np.median(in_flux, axis=0)
    difference = baseline - in_img

    mad_scatter = 1.4826 * np.median(np.abs(oot_flux - baseline), axis=0)
    in_err_med = np.sqrt(np.sum(np.square(flux_errs[in_mask]), axis=0)) / n_in
    sigma = np.sqrt(in_err_med**2 + (mad_scatter / np.sqrt(max(1, n_flank)))**2)
    if not np.isfinite(sigma).all() or np.any(sigma <= 0):
        raise ValueError("Non-finite or non-positive difference-image uncertainties")

    height, width = difference.shape
    peak_y, peak_x = np.unravel_index(np.argmax(difference), difference.shape)
    y_min, y_max = max(0, peak_y - 2), min(height, peak_y + 3)
    x_min, x_max = max(0, peak_x - 2), min(width, peak_x + 3)
    sub_diff = difference[y_min:y_max, x_min:x_max]

    rng = np.random.default_rng(0)
    n_boot = 200
    boot_cx, boot_cy = [], []
    for _ in range(n_boot):
        boot_sample = oot_flux[rng.integers(0, len(oot_flux), size=len(oot_flux))]
        boot_base = np.median(boot_sample, axis=0)
        boot_diff = boot_base - in_img
        sub_boot = boot_diff[y_min:y_max, x_min:x_max]
        wt = np.maximum(0.0, sub_boot)
        total_wt = float(np.sum(wt))
        if total_wt > 0:
            yy, xx = np.indices(sub_boot.shape)
            cx = float(np.sum(xx * wt) / total_wt + x_min)
            cy = float(np.sum(yy * wt) / total_wt + y_min)
        else:
            cx, cy = float(peak_x), float(peak_y)
        boot_cx.append(cx)
        boot_cy.append(cy)

    wt_orig = np.maximum(0.0, sub_diff)
    total_wt_orig = float(np.sum(wt_orig))
    if total_wt_orig > 0:
        yy, xx = np.indices(sub_diff.shape)
        orig_cx = float(np.sum(xx * wt_orig) / total_wt_orig + x_min)
        orig_cy = float(np.sum(yy * wt_orig) / total_wt_orig + y_min)
    else:
        orig_cx, orig_cy = float(peak_x), float(peak_y)

    sx = max(float(np.std(boot_cx)), 1e-4)
    sy = max(float(np.std(boot_cy)), 1e-4)
    localization = {
        "state": "done",
        "diff_centroid_xy": [orig_cx, orig_cy],
        "bootstrap_sigma_pix": [sx, sy],
    }

    target_ra = float(target["ra_deg"])
    target_dec = float(target["dec_deg"])
    t_sky = SkyCoord(target_ra, target_dec, unit="deg", frame="icrs")
    tx, ty = wcs_obj.world_to_pixel(t_sky)
    tx, ty = float(tx), float(ty)
    if not (0 <= tx < width and 0 <= ty < height):
        raise ValueError("Target coordinates fall outside TESScut cutout bounds")

    positions = {target.get("name", "target"): [tx, ty]}
    event_jyear = Time(mid_bjd, format="jd", scale="tdb").jyear
    neighbor_dists = []
    for n in gaia_neighbors:
        n_ra = _finite(n.get("ra_deg"))
        n_dec = _finite(n.get("dec_deg"))
        if n_ra is None or n_dec is None:
            continue
        epoch_j = _finite(n.get("epoch", 2016.0)) or 2016.0
        pmra = _finite(n.get("pmra", 0.0)) or 0.0
        pmdec = _finite(n.get("pmdec", 0.0)) or 0.0
        dt_years = event_jyear - epoch_j
        sky = SkyCoord(n_ra, n_dec, unit="deg", frame="icrs").spherical_offsets_by(
            pmra * dt_years * u.mas,
            pmdec * dt_years * u.mas,
        )
        nx, ny = wcs_obj.world_to_pixel(sky)
        nx, ny = float(nx), float(ny)
        if 0 <= nx < width and 0 <= ny < height:
            dist = float(np.hypot(nx - tx, ny - ty))
            neighbor_dists.append((dist, str(n.get("source_id", "neighbor")), nx, ny))

    neighbor_dists.sort(key=lambda item: item[0])
    for _dist, nid, nx, ny in neighbor_dists[:19]:
        positions[f"Gaia DR3 {nid}"] = [nx, ny]

    # Map cutout pixel (tx, ty) to detector column/row using FITS origin keywords when present.
    if all(k in wcs_hdr for k in ("CRPIX1P", "CRPIX2P", "CRVAL1P", "CRVAL2P")):
        det_col = float(wcs_hdr["CRVAL1P"]) + (tx + 1.0 - float(wcs_hdr["CRPIX1P"])) * float(wcs_hdr.get("CDELT1P", 1.0))
        det_row = float(wcs_hdr["CRVAL2P"]) + (ty + 1.0 - float(wcs_hdr["CRPIX2P"])) * float(wcs_hdr.get("CDELT2P", 1.0))
    elif all(k in wcs_hdr for k in ("1CRV4P", "1CRV5P")):
        det_col = float(wcs_hdr["1CRV4P"]) + tx
        det_row = float(wcs_hdr["1CRV5P"]) + ty
    else:
        det_col = tx + 100.0
        det_row = ty + 100.0

    detector = {
        "sector": sector_int,
        "camera": camera,
        "ccd": ccd,
        "column": det_col,
        "row": det_row,
    }

    prov = dict(provenance)
    prov.setdefault("archive", "MAST-TESScut")
    prov.setdefault("product_id", f"tesscut-s{sector_int:04d}")
    prov.setdefault("url", TESSCUT_ASTROCUT_URL)
    prov.setdefault("retrieved_utc", now_utc())
    prov.update({
        "method": "TESScut FFI difference image",
        "source_kind": "tesscut_ffi",
        "n_in": n_in,
        "n_flank": n_flank,
    })

    out = {
        "difference": difference,
        "sigma": sigma,
        "baseline": baseline,
        "positions": positions,
        "detector": detector,
        "provenance": prov,
        "localization": localization,
        "source_kind": "tesscut_ffi",
        "n_in": n_in,
        "n_flank": n_flank,
    }
    if wcs_error_bound_pix is not None and wcs_error_provenance is not None:
        out["wcs_error_bound_pix"] = wcs_error_bound_pix
        out["wcs_error_provenance"] = wcs_error_provenance
    return out
