"""ExoFOP SG1 ground-based photometry for T2 triage.

TFOP Sub Group 1 observers upload their measurement tables to ExoFOP. Triage
uses those tables two ways:

1. Individual transit times. Each SG1 observation of a catalogued TOI on the
   target's TIC is fitted for its mid-time. Those times and the TOI catalogue
   epoch refit that TOI's linear ephemeris, which is then propagated to the
   triage event. A refit that lands on the event identifies the event as that
   TOI's transit, which the catalogue period alone can miss when its period
   error is underestimated.
2. An independent repeat. For each period alias of the triage event, a
   predicted transit inside an SG1 observation is searched for across its
   propagated timing range.

Every fit here is a box on a linear baseline with optional airmass, FWHM and
sky regressors, with errors from the residual scatter inflated by a
time-averaging red-noise factor. A detection statistic is a local measurement
on one night, not a search-wide false-alarm probability. Nothing in this module
promotes evidence above Unverified lead.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.error
from pathlib import Path
from urllib.request import urlopen

import numpy as np

from . import throttle
from .fileio import atomic_write_bytes, atomic_write_json
from .ledger import now_utc

SCHEMA = "cygnus.t2_sg1_review/1"
EXOFOP_FILE_URL = "https://exofop.ipac.caltech.edu/tess/get_file.php"
FILE_BYTE_CAP = 8 * 1024 * 1024
MAX_FILES = 12
TABLE_EXTENSIONS = frozenset({"txt", "dat", "csv", "tbl", "xls"})
_EXCLUDE = re.compile(r"neb|aperture|plotcfg|fitpanel|model|comp_?star|seeing|dmag|field|sensitivity", re.IGNORECASE)
_MEASUREMENT = re.compile(r"measurement", re.IGNORECASE)

# A mid-time needs a detection at this local box statistic after red-noise inflation.
MIN_TIME_SNR = 5.0
# The airmass-detrended cross-check is a consistency test, not a second detection.
MIN_CHECK_SNR = 2.0
# A repeat detection needs the same statistic and a depth within this ratio range of the TESS event.
MIN_REPEAT_SNR = 5.0
DEPTH_RATIO_RANGE = (0.3, 3.0)
# "Absent" needs the predicted range covered and depth + 3 sigma below this fraction of the TESS depth.
ABSENT_FRACTION = 0.3
# A refit whose chi-square exceeds this tail probability is inconsistent with a linear ephemeris.
CONSISTENCY_P = 1e-3
MIN_POINTS_IN = 5
MIN_POINTS_FLANK = 5
GRID_STEP_DAYS = 0.5 / 1440
JD_RANGE = (2_450_000.0, 2_470_000.0)


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ---------------------------------------------------------------- selection and retrieval

def measurement_files(files, *, toi=None):
    """Pick SG1 measurement tables from an ExoFOP ``files`` listing.

    Keeps light-curve files whose name or description says "measurement" and
    whose extension is a text table, and drops NEB tables, aperture lists,
    plot configurations and model-fit panels. With ``toi`` (for example
    ``"TOI 2648.01"``) only that TOI's files are kept.
    """
    out = []
    for row in files if isinstance(files, list) else []:
        if not isinstance(row, dict) or str(row.get("ftype", "")).lower() != "light_curve":
            continue
        name, desc = str(row.get("fname") or ""), str(row.get("fdesc") or "")
        ext = str(row.get("fext") or name.rsplit(".", 1)[-1]).lower()
        if ext not in TABLE_EXTENSIONS or _EXCLUDE.search(name) or _EXCLUDE.search(desc):
            continue
        if not (_MEASUREMENT.search(name) or _MEASUREMENT.search(desc)):
            continue
        if toi is not None and row.get("ftoi") not in (None, "", toi):
            continue
        fid = str(row.get("fid") or "")
        if not fid.isdigit():
            continue
        out.append({"fid": fid, "fname": name, "fdesc": desc, "ftoi": row.get("ftoi"), "ftag": row.get("ftag"),
                    "fdate": row.get("fdate"), "fuser": row.get("fuser"), "fgroup": row.get("fgroup"), "fext": ext})
    out.sort(key=lambda r: (str(r.get("fdate") or ""), r["fid"]))
    return out


def fetch_file(fid, cache_dir, *, opener=None) -> dict:
    """Download one ExoFOP file by id with a byte cap and SHA-256, caching immutable bytes."""
    fid = str(fid)
    if not fid.isdigit():
        return {"state": "not_tested", "error": "Invalid ExoFOP file id"}
    url = f"{EXOFOP_FILE_URL}?id={fid}"
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    data_file, receipt_file = cdir / f"exofop_file_{fid}.bin", cdir / f"exofop_file_{fid}.receipt.json"
    if data_file.is_file() and receipt_file.is_file():
        try:
            receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
            raw = data_file.read_bytes()
            if receipt.get("endpoint") == url and receipt.get("sha256") == hashlib.sha256(raw).hexdigest():
                return {**receipt, "cached": True, "bytes": raw}
        except (OSError, ValueError):
            pass
    receipt = {"state": "inconclusive", "archive": "ExoFOP-TESS", "endpoint": url, "retrieved_utc": now_utc()}
    fetch = opener or (lambda u: urlopen(u, timeout=60))
    try:
        raw = None
        for attempt in range(2):
            try:
                if opener is None:
                    throttle.wait(EXOFOP_FILE_URL)
                with fetch(url) as response:
                    raw = response.read(FILE_BYTE_CAP + 1)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(2.0)
                    continue
                raise
            except (TimeoutError, urllib.error.URLError):
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                raise
        if raw is None or len(raw) > FILE_BYTE_CAP:
            raise ValueError("ExoFOP file exceeds the byte cap")
        receipt.update(state="passed", sha256=hashlib.sha256(raw).hexdigest(), n_bytes=len(raw))
        atomic_write_bytes(data_file, raw)
        atomic_write_json(receipt_file, receipt)
        return {**receipt, "cached": False, "bytes": raw}
    except (OSError, ValueError) as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
        return receipt


# ---------------------------------------------------------------- parsing

def _column(names, *patterns):
    for pattern in patterns:
        for i, name in enumerate(names):
            if re.fullmatch(pattern, name, flags=re.IGNORECASE):
                return i
    return None


def parse_measurements(text: str) -> dict:
    """Parse an AstroImageJ measurement table or a ``# BJD flux error ...`` table.

    Returns ``{"state": "passed", "time", "flux", "flux_err", "regressors",
    "time_column", "time_scale", "format"}`` with flux normalised by its median,
    or ``{"state": "not_tested", "note": ...}``. AIJ tables name the target
    aperture ``rel_flux_T1``; the time column must be barycentric (``BJD_TDB``
    or ``BJD``). A bare ``BJD`` column is recorded as scale unstated.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 21:
        return {"state": "not_tested", "note": "Fewer than 20 data rows."}
    head = lines[0]
    if head.lstrip().startswith("#"):
        names = [n for n in re.split(r"[\s,]+", head.lstrip("#").strip()) if n]
        split = lambda line: line.split()
        fmt = "commented whitespace table"
    else:
        sep = "\t" if "\t" in head else ","
        names = [n.strip() for n in head.split(sep)]
        split = lambda line, sep=sep: [x.strip() for x in line.split(sep)]
        fmt = "AstroImageJ measurements" if "rel_flux_T1" in names else "delimited table"
    t_i = _column(names, r"BJD_TDB", r"BJD[_-]?TDB", r"BJD")
    f_i = _column(names, r"rel_flux_T1", r"flux", r"rel_?flux", r"diff_?flux")
    e_i = _column(names, r"rel_flux_err_T1", r"err(or)?", r"flux_?err(or)?", r"e_?flux")
    if t_i is None or f_i is None:
        return {"state": "not_tested", "note": "No barycentric time or target relative-flux column."}
    reg_cols = {"airmass": _column(names, r"AIRMASS", r"airmass"),
                "fwhm": _column(names, r"FWHM_T1", r"Width_T1", r"FWHM(\(pix\))?"),
                "sky": _column(names, r"Sky/Pixel_T1", r"sky(\(el\))?")}
    rows = []
    for line in lines[1:]:
        if line.lstrip().startswith("#"):
            continue
        cells = split(line)
        if len(cells) < len(names) - 1:
            continue
        try:
            t = float(cells[t_i])
            f = float(cells[f_i])
            e = float(cells[e_i]) if e_i is not None and e_i < len(cells) else float("nan")
            regs = [float(cells[i]) if i is not None and i < len(cells) else float("nan") for i in reg_cols.values()]
        except (ValueError, IndexError):
            continue
        rows.append([t, f, e, *regs])
    if len(rows) < 20:
        return {"state": "not_tested", "note": "Fewer than 20 numeric rows."}
    a = np.asarray(rows, float)
    good = np.isfinite(a[:, 0]) & np.isfinite(a[:, 1]) & (a[:, 1] > 0)
    a = a[good]
    if len(a) < 20 or not (JD_RANGE[0] < np.median(a[:, 0]) < JD_RANGE[1]):
        return {"state": "not_tested", "note": "Times are not full Julian dates in the expected range."}
    a = a[np.argsort(a[:, 0], kind="stable")]
    scale = float(np.median(a[:, 1]))
    flux = a[:, 1] / scale
    err = a[:, 2] / scale
    regressors = {}
    for j, name in enumerate(reg_cols, start=3):
        col = a[:, j]
        if reg_cols[name] is not None and np.all(np.isfinite(col)) and np.std(col) > 0:
            regressors[name] = col
    time_name = names[t_i]
    scale_name = "BJD_TDB" if re.fullmatch(r"BJD[_-]?TDB", time_name, re.IGNORECASE) else "BJD (scale unstated)"
    return {"state": "passed", "time": a[:, 0], "flux": flux, "flux_err": err, "regressors": regressors,
            "time_column": time_name, "time_scale": scale_name, "format": fmt, "n_points": int(len(a)),
            "span_days": [float(a[0, 0]), float(a[-1, 0])]}


# ---------------------------------------------------------------- fitting

def _design(t, regressors, inside):
    cols = [np.ones_like(t), t - t.mean()]
    for value in regressors.values():
        cols.append((value - value.mean()) / value.std())
    cols.append(-inside.astype(float))
    return np.vstack(cols).T


def _beta(resid, t, cadence_days):
    """Time-averaging red-noise factor over 10-30 minute bins (Pont et al. 2006 style)."""
    sigma1 = float(np.std(resid))
    if sigma1 <= 0 or cadence_days <= 0:
        return 1.0
    betas = []
    for minutes in (10, 15, 20, 25, 30):
        m = int(round(minutes / 1440 / cadence_days))
        nbins = len(resid) // m if m >= 2 else 0
        if nbins < 4:
            continue
        binned = resid[: nbins * m].reshape(nbins, m).mean(axis=1)
        expected = sigma1 / math.sqrt(m) * math.sqrt(nbins / (nbins - 1))
        betas.append(float(np.std(binned)) / expected if expected > 0 else 1.0)
    return max(1.0, float(np.median(betas))) if betas else 1.0


def _fit_at(t, f, regressors, tc, dur):
    inside = np.abs(t - tc) <= dur / 2
    X = _design(t, regressors, inside)
    coef, *_ = np.linalg.lstsq(X, f, rcond=None)
    resid = f - X @ coef
    dof = max(1, len(t) - X.shape[1])
    s2 = float(resid @ resid) / dof
    try:
        cov = s2 * np.linalg.inv(X.T @ X)
    except np.linalg.LinAlgError:
        return None
    depth = float(coef[-1] / coef[0])
    err = float(math.sqrt(max(cov[-1, -1], 0)) / coef[0])
    return {"depth": depth, "err": err, "chi": float(resid @ resid), "resid": resid, "s2": s2,
            "n_in": int(inside.sum())}


def _coverage(t, tc, dur):
    pre = int(np.sum((t >= tc - dur) & (t < tc - dur / 2)))
    post = int(np.sum((t > tc + dur / 2) & (t <= tc + dur)))
    inside = int(np.sum(np.abs(t - tc) <= dur / 2))
    return {"pre": pre, "in": inside, "post": post,
            "full": pre >= MIN_POINTS_FLANK and post >= MIN_POINTS_FLANK and inside >= MIN_POINTS_IN}


def fit_transit(series: dict, *, tc_lo: float, tc_hi: float, duration_days: float) -> dict:
    """Search a box of fixed duration for tc in [tc_lo, tc_hi] and return the best fit.

    The mid-time error is the half-width of the chi-square valley at
    delta-chi2 = 1 after scaling chi-square to unit reduced chi-square and by
    the red-noise factor squared. The depth error is scaled by the same factor.
    Only grid positions with full coverage (ingress and egress flanks and the
    transit itself) are fitted.
    """
    t, f = series["time"], series["flux"]
    regs = series.get("regressors") or {}
    dur = float(duration_days)
    if dur <= 0 or len(t) < 20:
        return {"state": "not_tested", "note": "Invalid duration or too few points."}
    grid = np.arange(tc_lo, tc_hi + GRID_STEP_DAYS / 2, GRID_STEP_DAYS) if tc_hi > tc_lo else np.array([tc_lo])
    fits = []
    for tc in grid:
        if not _coverage(t, tc, dur)["full"]:
            continue
        fit = _fit_at(t, f, regs, float(tc), dur)
        if fit is not None:
            fits.append((float(tc), fit))
    if not fits:
        return {"state": "not_tested", "note": "No fully covered transit position in the requested range.",
                "covered_positions": 0, "requested_positions": int(len(grid))}
    best_tc, best = min(fits, key=lambda x: x[1]["chi"])
    cadence = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    beta = _beta(best["resid"], t, cadence)
    depth_err = best["err"] * beta
    chis = np.array([fit["chi"] for _, fit in fits])
    tcs = np.array([tc for tc, _ in fits])
    scaled = (chis - best["chi"]) / (best["s2"] * beta ** 2)
    within = tcs[scaled <= 1.0]
    tc_sigma = max(float(within.max() - within.min()) / 2, GRID_STEP_DAYS) if within.size else None
    edge = len(fits) > 1 and (best_tc <= tcs.min() + 1e-9 or best_tc >= tcs.max() - 1e-9)
    snr = best["depth"] / depth_err if depth_err > 0 else 0.0
    return {"state": "measured", "tc_bjd": best_tc, "tc_sigma_days": tc_sigma, "depth_ppm": best["depth"] * 1e6,
            "depth_err_ppm": depth_err * 1e6, "snr": snr, "beta": beta, "n_in": best["n_in"],
            "rms_ppm": math.sqrt(best["s2"]) * 1e6, "at_search_edge": bool(edge),
            "covered_positions": int(len(fits)), "requested_positions": int(len(grid)),
            "regressors": sorted(regs), "duration_days": dur,
            "max_depth_upper_ppm": float(max(fit["depth"] + 3 * fit["err"] * beta for _, fit in fits)) * 1e6}


def _baseline_only(series, *names):
    regs = series.get("regressors") or {}
    return {**series, "regressors": {name: regs[name] for name in names if name in regs}}


def mid_time(series: dict, *, duration_days: float) -> dict:
    """Fit one SG1 night for a transit mid-time on a linear baseline, with an airmass cross-check.

    Fitting airmass, FWHM and sky together on a few-hour night absorbs or
    inverts the transit, so the mid-time comes from the linear-baseline fit.
    A usable mid-time needs that fit's statistic at ``MIN_TIME_SNR``, a
    minimum away from the search edge, and, when the table has airmass, an
    airmass-detrended fit that still finds a positive dip (statistic >= ``MIN_CHECK_SNR``)
    within 3 combined sigma plus five minutes of the same time.
    """
    t = series["time"]
    fit = fit_transit(_baseline_only(series), tc_lo=float(t[0]), tc_hi=float(t[-1]), duration_days=duration_days)
    out = {k: v for k, v in fit.items() if k != "resid"}
    usable = (fit.get("state") == "measured" and fit["snr"] >= MIN_TIME_SNR and not fit["at_search_edge"]
              and fit["tc_sigma_days"] is not None)
    if usable and "airmass" in (series.get("regressors") or {}):
        check = fit_transit(_baseline_only(series, "airmass"), tc_lo=float(t[0]), tc_hi=float(t[-1]),
                            duration_days=duration_days)
        agree = (check.get("state") == "measured" and check["snr"] >= MIN_CHECK_SNR and check["tc_sigma_days"] is not None
                 and abs(check["tc_bjd"] - fit["tc_bjd"])
                 <= 3 * math.hypot(check["tc_sigma_days"], fit["tc_sigma_days"]) + 5 / 1440)
        out["airmass_check"] = {k: check.get(k) for k in ("state", "tc_bjd", "tc_sigma_days", "depth_ppm", "snr")}
        out["airmass_check"]["agrees"] = bool(agree)
        usable = agree
    out["usable_mid_time"] = bool(usable)
    return out


# ---------------------------------------------------------------- ephemeris refit

def refit_ephemeris(t0, t0_err, period, period_err, times) -> dict:
    """Weighted linear ephemeris through the catalogue epoch and SG1 mid-times.

    ``times`` holds ``(bjd, sigma_days)`` pairs. Cycle numbers come from the
    catalogue ephemeris; an assignment whose 3-sigma forecast spans a quarter
    period is refused as ambiguous. Needs two SG1 times so the fit keeps a
    degree of freedom; the covariance is scaled by reduced chi-square when it
    exceeds one.
    """
    if None in (t0, t0_err, period, period_err) or period <= 0 or t0_err <= 0 or period_err < 0:
        return {"state": "not_tested", "note": "Catalogue ephemeris lacks epoch, period or uncertainties."}
    points = [(0, float(t0), float(t0_err), "catalogue epoch")]
    for bjd, sigma in times:
        n = round((bjd - t0) / period)
        forecast = t0_err + abs(n) * period_err
        if 3 * forecast > 0.25 * period:
            return {"state": "inconclusive", "note": f"Cycle count for {bjd:.5f} is ambiguous "
                    f"(3-sigma forecast {3 * forecast:.3f} d > P/4)."}
        points.append((n, float(bjd), float(sigma), "SG1"))
    if sum(1 for p in points if p[3] == "SG1") < 2:
        return {"state": "not_tested", "note": "Fewer than two SG1 mid-times."}
    n = np.array([p[0] for p in points], float)
    y = np.array([p[1] for p in points])
    s = np.array([p[2] for p in points])
    X = np.vstack([np.ones_like(n), n]).T
    W = 1 / s ** 2
    A = X.T @ (X * W[:, None])
    cov = np.linalg.inv(A)
    coef = cov @ (X.T @ (W * y))
    resid = y - X @ coef
    chi2 = float(np.sum(W * resid ** 2))
    dof = len(y) - 2
    scale = max(1.0, chi2 / dof) if dof > 0 else 1.0
    cov = cov * scale
    from scipy.stats import chi2 as chi2_dist

    p_value = float(chi2_dist.sf(chi2, dof)) if dof > 0 else None
    # Times that no linear ephemeris fits (TTVs, a spurious mid-time or a wrong
    # cycle count) cannot clear or identify an event.
    state = "inconsistent" if p_value is not None and p_value < CONSISTENCY_P else "passed"
    return {"state": state, "p_value": p_value, "t0_bjd": float(coef[0]), "period_days": float(coef[1]),
            "t0_err_days": float(math.sqrt(cov[0, 0])), "period_err_days": float(math.sqrt(cov[1, 1])),
            "cov_t0_period": float(cov[0, 1]), "chi2": chi2, "dof": dof, "cov_scale": scale,
            "points": [{"cycle": int(p[0]), "bjd": p[1], "sigma_days": p[2], "source": p[3],
                        "residual_min": float(r * 1440)} for p, r in zip(points, resid)],
            "catalogue": {"t0_bjd": t0, "t0_err_days": t0_err, "period_days": period, "period_err_days": period_err}}


def assess_event(ephemeris: dict, *, event_bjd: float, event_duration_h: float, toi_duration_h: float) -> dict:
    """Propagate a refit ephemeris to the event, with the covariance, and classify the overlap.

    ``match`` needs the event mid-time inside the refit transit (half the TOI
    duration) after adding 3 forecast sigma and a 2-minute clock allowance. The
    TOI duration sets the window because the question is whether the event sits
    inside the known transit; a discovery box fit is often narrower than the
    transit (TOI-2648.01: 0.89 h box, 1.71 h transit).
    """
    if ephemeris.get("state") == "inconsistent":
        return {"state": "uncertain", "reason": f"SG1 mid-times are inconsistent with a linear ephemeris "
                f"(chi2 {ephemeris['chi2']:.1f} on {ephemeris['dof']} dof)"}
    if ephemeris.get("state") != "passed":
        return {"state": "uncertain", "reason": "no refit ephemeris"}
    t0, p = ephemeris["t0_bjd"], ephemeris["period_days"]
    n = round((event_bjd - t0) / p)
    predicted = t0 + n * p
    var = ephemeris["t0_err_days"] ** 2 + n ** 2 * ephemeris["period_err_days"] ** 2 + 2 * n * ephemeris["cov_t0_period"]
    sigma = math.sqrt(max(var, 0.0))
    residual = event_bjd - predicted
    inside = toi_duration_h / 48
    overlap = (event_duration_h + toi_duration_h) / 48
    bound = 3 * sigma + 2 / 1440   # two minutes for an unstated BJD clock in uploaded tables
    if 3 * sigma >= 0.1 * p:
        state, reason = "uncertain", "refit forecast uncertainty spans a substantial phase range"
    elif abs(residual) + bound <= inside:
        state, reason = "match", "event mid-time lies inside the refit transit"
    elif abs(residual) > overlap + bound:
        state, reason = "clear", "refit ephemeris transit does not overlap the event"
    else:
        state, reason = "uncertain", "refit forecast overlaps the event edge"
    return {"state": state, "reason": reason, "cycle": int(n), "predicted_bjd": predicted,
            "residual_days": residual, "forecast_sigma_days": sigma}


# ---------------------------------------------------------------- repeat test

def repeat_test(observations, *, event_bjd, event_depth_ppm, duration_days, aliases) -> dict:
    """Search each SG1 observation for each alias's predicted transit.

    ``aliases`` holds ``{"period_days", "period_err_days"}`` rows. The predicted
    range is the transit forecast +/- 3 sigma (period error times cycles, plus
    a quarter duration). A detection needs the box statistic and a depth within
    ``DEPTH_RATIO_RANGE`` of the TESS event. An absence needs the whole
    predicted range fully covered and every position's depth + 3 sigma below
    ``ABSENT_FRACTION`` of the TESS depth. Anything else is not covered or
    inconclusive.
    """
    rows = {}
    for alias in aliases:
        period = _finite(alias.get("period_days"))
        perr = _finite(alias.get("period_err_days"))
        if period is None or period <= 0:
            continue
        key = f"{period:.6f}"
        tests = []
        for obs in observations:
            series = obs.get("series")
            if not series:
                continue
            t = series["time"]
            lo, hi = float(t[0]), float(t[-1])
            n_lo = math.ceil((lo - event_bjd) / period - 0.5)
            n_hi = math.floor((hi - event_bjd) / period + 0.5)
            for n in range(n_lo, n_hi + 1):
                centre = event_bjd + n * period
                half = 3 * abs(n) * perr + duration_days / 4 if perr is not None else None
                row = {"fid": obs["fid"], "cycle": n, "predicted_bjd": centre}
                if half is None:
                    tests.append({**row, "state": "not_tested", "note": "alias period has no uncertainty"})
                    continue
                if half >= 0.25 * period:
                    tests.append({**row, "state": "not_tested", "forecast_half_range_days": half,
                                  "note": "forecast range spans a quarter of the alias period"})
                    continue
                if centre + half < lo or centre - half > hi:
                    continue
                fit = fit_transit(_baseline_only(series), tc_lo=centre - half, tc_hi=centre + half,
                                  duration_days=duration_days)
                row["forecast_half_range_days"] = half
                if fit.get("state") != "measured":
                    tests.append({**row, "state": "not_covered", "note": fit.get("note")})
                    continue
                ratio = fit["depth_ppm"] / event_depth_ppm if event_depth_ppm > 0 else None
                fully = fit["covered_positions"] == fit["requested_positions"]
                if (fit["snr"] >= MIN_REPEAT_SNR and ratio is not None
                        and DEPTH_RATIO_RANGE[0] <= ratio <= DEPTH_RATIO_RANGE[1] and not fit["at_search_edge"]):
                    state = "detected"
                elif fully and fit["max_depth_upper_ppm"] < ABSENT_FRACTION * event_depth_ppm:
                    state = "absent"
                else:
                    state = "inconclusive"
                tests.append({**row, "state": state, "depth_ratio": ratio,
                              **{k: fit[k] for k in ("tc_bjd", "depth_ppm", "depth_err_ppm", "snr", "beta",
                                                     "max_depth_upper_ppm", "covered_positions",
                                                     "requested_positions")}})
        detected = sum(1 for x in tests if x["state"] == "detected")
        absent = sum(1 for x in tests if x["state"] == "absent")
        state = ("refuted" if absent else "supported" if detected else
                 "not_tested" if all(x["state"] == "not_tested" for x in tests) else "inconclusive")
        rows[key] = {"period_days": period, "state": state, "detected": detected, "absent": absent, "tests": tests}
    supported = [r for r in rows.values() if r["state"] == "supported"]
    refuted = [r for r in rows.values() if r["state"] == "refuted"]
    selected = supported[0]["period_days"] if len(supported) == 1 and len(refuted) == len(rows) - 1 else None
    return {"aliases": rows, "selected_period_days": selected,
            "state": "passed" if selected is not None else ("not_tested" if not rows else "inconclusive")}


# ---------------------------------------------------------------- orchestration

def _one_per_night(times, fitted):
    """Keep one mid-time per night: uploads of the same transit through other apertures or filters are not independent."""
    kept = []
    for bjd, sigma in sorted(times, key=lambda x: x[1]):
        if all(abs(bjd - other) > 0.5 for other, _ in kept):
            kept.append((bjd, sigma))
    dropped = {round(b, 6) for b, _ in times} - {round(b, 6) for b, _ in kept}
    for row in fitted:
        if row.get("usable_mid_time") and round(row["tc_bjd"], 6) in dropped:
            row["usable_mid_time"] = False
            row["note"] = "same night as a mid-time with a smaller error"
    return sorted(kept)


def _toi_rows(exofop_data):
    rows = {}
    for row in (exofop_data or {}).get("planet_parameters") or []:
        if row.get("provider") != "toi" or not row.get("toi"):
            continue
        rows.setdefault(str(row["toi"]), row)
    return rows


def review(*, event: dict, exofop_receipt: dict | None, cache_dir: Path, aliases=(), opener=None,
           max_files: int = MAX_FILES) -> dict:
    """Fetch, parse and fit SG1 tables for a target; refit each TOI's ephemeris; run the repeat test."""
    out = {"schema": SCHEMA, "state": "not_tested", "retrieved_utc": now_utc(), "observations": [],
           "ephemerides": [], "errors": []}
    if not exofop_receipt or exofop_receipt.get("state") != "passed":
        out["note"] = "ExoFOP target record unavailable."
        return out
    data = exofop_receipt.get("data") or {}
    if "files" not in data:
        out["note"] = "ExoFOP record predates the file listing; refresh the cache."
        return out
    chosen = measurement_files(data.get("files"))[:max_files]
    if not chosen:
        out["note"] = "No SG1 measurement tables on ExoFOP for this TIC."
        return out
    tois = _toi_rows(data)
    observations = []
    for meta in chosen:
        fetched = fetch_file(meta["fid"], cache_dir, opener=opener)
        obs = {**meta, "endpoint": fetched.get("endpoint"), "sha256": fetched.get("sha256")}
        if fetched.get("state") != "passed":
            obs["state"] = "not_tested"
            out["errors"].append(f"ExoFOP file {meta['fid']}: {fetched.get('error')}")
            observations.append(obs)
            continue
        parsed = parse_measurements(fetched["bytes"].decode("utf-8", errors="replace"))
        obs.update({k: parsed[k] for k in ("state", "note", "format", "time_column", "time_scale", "n_points",
                                           "span_days") if k in parsed})
        if parsed["state"] == "passed":
            obs["series"] = parsed
        observations.append(obs)
    # Individual transit times for each catalogued TOI with SG1 coverage.
    for toi, row in sorted(tois.items()):
        dur_h = _finite(row.get("duration_h"))
        times, fitted = [], []
        for obs in observations:
            if obs.get("ftoi") != toi or "series" not in obs or not dur_h:
                continue
            fit = mid_time(obs["series"], duration_days=dur_h / 24)
            fitted.append({"fid": obs["fid"], **fit})
            if fit["usable_mid_time"]:
                times.append((fit["tc_bjd"], fit["tc_sigma_days"]))
        if not fitted:
            continue
        times = _one_per_night(times, fitted)
        ephem = refit_ephemeris(_finite(row.get("t0_bjd")), _finite(row.get("epoch_err_days")),
                                _finite(row.get("period_days")), _finite(row.get("period_err_days")), times)
        entry = {"toi": toi, "duration_h": dur_h, "mid_time_fits": fitted, "refit": ephem}
        mid, ev_dur = _finite(event.get("mid_bjd")), _finite(event.get("duration_h"))
        if mid is not None and ev_dur:
            entry["event"] = assess_event(ephem, event_bjd=mid, event_duration_h=ev_dur, toi_duration_h=dur_h)
        out["ephemerides"].append(entry)
    depth = _finite(event.get("depth_ppm"))
    mid, ev_dur = _finite(event.get("mid_bjd")), _finite(event.get("duration_h"))
    if aliases and depth and depth > 0 and mid is not None and ev_dur:
        out["repeat"] = repeat_test([o for o in observations if "series" in o], event_bjd=mid,
                                    event_depth_ppm=depth, duration_days=ev_dur / 24, aliases=aliases)
    out["observations"] = [{k: v for k, v in o.items() if k != "series"} for o in observations]
    out["state"] = "passed" if any(o.get("state") == "passed" for o in observations) else "inconclusive"
    return out


def event_identity(sg1: dict | None) -> dict:
    """Summarise the refit assessments for the prior-art review.

    A ``match`` identifies the event as that TOI's transit. An ``uncertain``
    assessment from a passed or inconsistent refit keeps prior art open. TOIs
    with too few SG1 times add nothing beyond the catalogue review.
    """
    matches, uncertain, clear = [], [], []
    for entry in (sg1 or {}).get("ephemerides", []):
        if (entry.get("refit") or {}).get("state") not in ("passed", "inconsistent"):
            continue
        state = (entry.get("event") or {}).get("state")
        {"match": matches, "uncertain": uncertain, "clear": clear}.get(state, uncertain).append(entry["toi"])
    return {"matches": matches, "uncertain": uncertain, "clear": clear}
