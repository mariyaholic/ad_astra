"""Test swarm-2 T2 dips against Gaia DR4 binarity, orbits and eclipse ephemerides.

Each T2 survivor is a single dip on a TOI host. This tool asks what Gaia DR4 says about
the host and its neighbours that could explain the dip or compete with a new transiting
body:

1. DR4 eclipsing-binary ephemerides of the host and of every DR4 eclipsing binary within
   two TESS pixels: does the dip time fall in a predicted primary or secondary eclipse,
   and could the diluted eclipse reach the measured depth?
2. DR4 two-body orbits of the host (astrometric, SB1, SB2, eclipsing): is the orbital
   period inside the range the dip duration allows, and does the dip fall at a predicted
   conjunction?
3. DR4 planetary-transit ephemeris of the host, if any: does it predict the dip?
4. Context only: RUWE, astrometric excess noise, multi-peak image fraction, acceleration
   solutions, RV scatter, DR4 exoplanet-candidate rows.
5. Sensitivity: the astrometric semi-major axis a companion on the longest allowed orbit
   would produce, compared with the DR4 parallax uncertainty of the host.

A DR4 eclipse window that contains the dip is then checked in the discovery light curve:
the binary's other predicted eclipses in that sector must dim the target comparably.

The output is a per-target JSON record. No test here promotes a target; a matched
ephemeris is a closure argument for review, and the context columns are competitors.

Usage:
    python tools/dr4_t2_astrometry.py --inventory reports/t2-triage-swarm2-2026-12-08/inventory.json \
        --receipts state/t2_triage/reports --cache <scratch>/dr4_t2_cache.json \
        --lc-dir <scratch>/lc --out <dir>/results.json
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cygnus.triage_gaia_dr4 import GAIA_TIME_ZERO, _tap_csv, tcb_to_tdb_jd  # noqa: E402

G_SI = 6.674e-11
M_SUN = 1.989e30
R_SUN = 6.957e8
M_JUP_SUN = 9.546e-4
AU_M = 1.496e11
TESS_PIXEL_ARCSEC = 21.0
NEIGHBOUR_RADIUS_ARCSEC = 2 * TESS_PIXEL_ARCSEC
IMPACT_MAX = 0.9
DURATION_SLACK = (2 / 3, 3 / 2)   # screen box widths are grid values, not fitted durations
UNINFORMATIVE_PHASE_SIGMA = 0.1   # a 1-sigma phase error above this leaves timing untested
MAX_WINDOW_FRACTION = 0.2         # a window covering more phase than this cannot single out a dip
MAX_CONJ_WINDOW_FRACTION = 0.05   # orbit conjunction windows wider than this fraction of P are uninformative
TIMING_SIGMAS = 3.0
# DR4 publishes nss t_periastron as days from a reference epoch. Until a control fixes it,
# the conjunction test runs from both candidate origins and reports a state only if they agree.
T_PERI_ORIGINS_JD_TCB = {"J2016.0": 2457389.0, "J2017.5": 2457936.875}
VIZIER_TIC = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
NSS_TABLES = ("nss_two_body_orbit", "nss_acceleration_astro", "nss_non_linear_spectro",
              "nss_multiple_orbits", "nss_masses", "rvs_two_body_orbit",
              "vari_planetary_transit", "vari_rad_vel_statistics", "gaia_exoplanet_candidates",
              "vari_eclipsing_binary")
SOURCE_COLUMNS = ("source_id, ra, dec, phot_g_mean_mag, parallax, parallax_error, ruwe, "
                  "astrometric_excess_noise, ipd_frac_multi_peak, ipd_gof_harmonic_amplitude, "
                  "radial_velocity, radial_velocity_error, rv_nb_transits, rv_renormalised_gof, "
                  "rv_assumed_sb2, teff")


# ---------------------------------------------------------------- physics helpers

def period_window(duration_h, rstar_rsun, mstar_msun, depth_ppm=0.0,
                  impact_max=IMPACT_MAX, slack=DURATION_SLACK):
    """Circular-orbit period range (days) a transit of this duration allows.

    T = P R* X / (pi a) with X = sqrt((1+k)^2 - b^2) and Kepler's third law give
    P = pi T^3 G M / (4 R*^3 X^3). The short end takes b = 0 and the shortest duration,
    the long end b = impact_max and the longest duration.
    """
    if not all(v and v > 0 for v in (duration_h, rstar_rsun, mstar_msun)):
        return None
    k = math.sqrt(max(depth_ppm, 0.0) * 1e-6)
    gm = G_SI * mstar_msun * M_SUN
    r = rstar_rsun * R_SUN

    def p_days(t_h, b):
        x = math.sqrt(max((1 + k) ** 2 - b ** 2, 1e-6))
        t = t_h * 3600.0
        return math.pi * t ** 3 * gm / (4 * r ** 3 * x ** 3) / 86400.0

    return (p_days(duration_h * slack[0], 0.0), p_days(duration_h * slack[1], impact_max))


def astrometric_signature_mas(period_d, mstar_msun, mcomp_msun, parallax_mas):
    """Photocentre semi-major axis (mas) of a dark companion on a circular orbit."""
    if not (period_d and mstar_msun and parallax_mas and parallax_mas > 0):
        return None
    a_au = ((period_d / 365.25) ** 2 * (mstar_msun + mcomp_msun)) ** (1 / 3)
    return a_au * mcomp_msun / (mstar_msun + mcomp_msun) * parallax_mas


DR4_BASELINE_DAYS = 2005.0       # 2014-07-25 to 2020-01-20
ORBIT_P_FLOOR_DAYS = 30.0        # shorter orbits are not used for the astrometric bound
WOBBLE_BOUND_MAS = 1.0           # photocentre semi-major axis treated as excluded by a clean DR4 solution


def mass_for_signature(period_d, mstar_msun, parallax_mas, alpha_mas=WOBBLE_BOUND_MAS):
    """Dark-companion mass (solar masses) whose photocentre orbit has semi-major axis alpha_mas."""
    if not (period_d and mstar_msun and parallax_mas and parallax_mas > 0):
        return None
    lo, hi = 1e-6, 5.0
    if astrometric_signature_mas(period_d, mstar_msun, hi, parallax_mas) < alpha_mas:
        return None
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        if astrometric_signature_mas(period_d, mstar_msun, mid, parallax_mas) < alpha_mas:
            lo = mid
        else:
            hi = mid
    return hi


def eb_eclipse_test(event_bjd_tdb, eb, depth_ppm, flux_ratio):
    """Compare a dip time with one DR4 eclipsing-binary ephemeris.

    `flux_ratio` is the binary's flux over the flux of the TESS target (1 for the target
    itself). Returns the phase of the event, the nearest eclipse, its distance in phase,
    the matching window and whether the diluted eclipse can reach the measured depth.
    """
    freq = _f(eb.get("frequency"))
    t_ref = _f(eb.get("reference_time"))
    if not freq or t_ref is None:
        return {"state": "not_tested", "note": "No frequency or reference time."}
    period = 1.0 / freq
    t_ref_tdb = tcb_to_tdb_jd(t_ref + GAIA_TIME_ZERO)
    cycles = (event_bjd_tdb - t_ref_tdb) * freq
    phase = cycles % 1.0
    freq_err = _f(eb.get("frequency_error")) or 0.0
    phase_sigma_freq = abs(event_bjd_tdb - t_ref_tdb) * freq_err
    best = None
    for which in ("primary", "secondary"):
        ph = _f(eb.get(f"derived_{which}_ecl_phase"))
        if ph is None:
            continue
        ph_err = _f(eb.get(f"derived_{which}_ecl_phase_error")) or 0.0
        dur = _f(eb.get(f"derived_{which}_ecl_duration")) or 0.0
        depth_mag = _f(eb.get(f"derived_{which}_ecl_depth"))
        dist = abs(((phase - ph) + 0.5) % 1.0 - 0.5)
        sigma = math.hypot(phase_sigma_freq, ph_err)
        window = dur / 2 + TIMING_SIGMAS * sigma
        undiluted = (1 - 10 ** (-0.4 * depth_mag)) * 1e6 if depth_mag is not None else None
        diluted = undiluted * flux_ratio / (1 + flux_ratio) if undiluted is not None else None
        row = {"eclipse": which, "eclipse_phase": ph, "phase_distance": dist,
               "phase_sigma": sigma, "half_duration_phase": dur / 2, "window_phase": window,
               "undiluted_depth_ppm": undiluted, "diluted_depth_ppm": diluted,
               "in_window": dist <= window,
               "depth_reachable": (diluted is not None and depth_ppm is not None
                                   and diluted >= depth_ppm / 3)}
        if best is None or dist - window < best["phase_distance"] - best["window_phase"]:
            best = row
    if best is None:
        return {"state": "not_tested", "note": "No derived eclipse phases."}
    best["window_fraction"] = min(1.0, 2 * best["window_phase"])
    informative = best["phase_sigma"] <= UNINFORMATIVE_PHASE_SIGMA
    if not informative:
        state = "inconclusive"
    elif best["window_fraction"] > MAX_WINDOW_FRACTION:
        state = "inconclusive_broad_eclipse" if best["in_window"] else "clear"
    elif best["in_window"] and best["depth_reachable"]:
        state = "match"
    elif best["in_window"]:
        state = "time_match_depth_too_shallow"
    else:
        state = "clear"
    return {"state": state, "period_days": period, "event_phase": phase, **best}


def kepler_true_anomaly(mean_anomaly, ecc):
    e_anom = mean_anomaly if ecc < 0.8 else math.pi
    for _ in range(60):
        f = e_anom - ecc * math.sin(e_anom) - mean_anomaly
        e_anom -= f / (1 - ecc * math.cos(e_anom))
    return 2 * math.atan2(math.sqrt(1 + ecc) * math.sin(e_anom / 2),
                          math.sqrt(1 - ecc) * math.cos(e_anom / 2))


def conjunction_offsets(event_bjd_tdb, period, t_peri_bjd, ecc, omega_deg):
    """Offsets (days) from the event to the nearest of the two conjunctions.

    Conjunctions fall at true anomaly f = pi/2 - omega and f = 3 pi/2 - omega. Testing
    both makes the result independent of whether omega refers to the primary or the
    companion, and covers eclipses of either body.
    """
    out = []
    for f_conj in (math.pi / 2 - math.radians(omega_deg), 3 * math.pi / 2 - math.radians(omega_deg)):
        e_anom = 2 * math.atan2(math.sqrt(1 - ecc) * math.sin(f_conj / 2),
                                math.sqrt(1 + ecc) * math.cos(f_conj / 2))
        m_anom = e_anom - ecc * math.sin(e_anom)
        t_conj = t_peri_bjd + m_anom / (2 * math.pi) * period
        n = round((event_bjd_tdb - t_conj) / period)
        out.append(event_bjd_tdb - (t_conj + n * period))
    return out


def orbit_conjunction_test(event_bjd_tdb, orbit, t_peri_zero_jd, half_duration_d, draws=2000, seed=7):
    """Monte Carlo the conjunction times of a DR4 orbit and compare with the dip time."""
    period, perr = _f(orbit.get("period")), _f(orbit.get("period_error")) or 0.0
    tp, tperr = _f(orbit.get("t_periastron")), _f(orbit.get("t_periastron_error")) or 0.0
    ecc, eerr = _f(orbit.get("eccentricity")), _f(orbit.get("eccentricity_error")) or 0.0
    om, omerr = _f(orbit.get("arg_periastron")), _f(orbit.get("arg_periastron_error")) or 0.0
    if period is None or tp is None:
        return {"state": "not_tested", "note": "No period or periastron epoch."}
    ecc = ecc or 0.0
    om = om or 0.0
    t_peri_tdb = tcb_to_tdb_jd(tp + t_peri_zero_jd)
    rng = random.Random(seed)
    offsets = []
    for _ in range(draws):
        p = rng.gauss(period, perr)
        e = min(max(rng.gauss(ecc, eerr), 0.0), 0.95)
        o = rng.gauss(om, omerr)
        t0 = rng.gauss(t_peri_tdb, tperr)
        offsets.append(min(conjunction_offsets(event_bjd_tdb, p, t0, e, o), key=abs))
    offsets.sort()
    med = offsets[len(offsets) // 2]
    lo, hi = offsets[int(0.16 * draws)], offsets[int(0.84 * draws)]
    sigma = (hi - lo) / 2
    informative = TIMING_SIGMAS * sigma <= MAX_CONJ_WINDOW_FRACTION * period
    nominal = min(conjunction_offsets(event_bjd_tdb, period, t_peri_tdb, ecc, om), key=abs)
    if not informative:
        state = "inconclusive"
    elif abs(nominal) <= half_duration_d + TIMING_SIGMAS * sigma:
        state = "match"
    else:
        state = "clear"
    return {"state": state, "nominal_offset_d": nominal, "median_offset_d": med,
            "offset_sigma_d": sigma, "period_days": period}


def spoc_url(product):
    """MAST URL of a SPOC 2-min light curve from its file name."""
    parts = product.split("-")
    sector, tic16 = parts[1], parts[2]
    folders = "/".join(tic16[i:i + 4] for i in range(0, 16, 4))
    return f"https://archive.stsci.edu/missions/tess/tid/{sector}/{folders}/{product}"


def tess_fold_check(lc_path, eb, event_bjd_tdb, duration_h, depth_ppm):
    """Measure the target light curve at every predicted eclipse of a DR4 binary.

    If the binary caused the dip, the predicted eclipses inside the same sector should dim
    the target by a comparable amount. Returns the per-eclipse box depths (ppm) with the
    dip's duration, the event's own box depth and their comparison.
    """
    import numpy as np
    from astropy.io import fits

    with fits.open(lc_path) as hdul:
        data = hdul[1].data
        t = np.asarray(data["TIME"], float) + hdul[1].header["BJDREFI"] + hdul[1].header["BJDREFF"]
        flux = np.asarray(data["PDCSAP_FLUX"], float)
        ok = np.isfinite(t) & np.isfinite(flux) & (np.asarray(data["QUALITY"]) == 0)
    t, flux = t[ok], flux[ok] / np.nanmedian(flux[ok])
    half = duration_h / 48.0
    freq = float(eb["frequency"])
    t_ref = tcb_to_tdb_jd(float(eb["reference_time"]) + GAIA_TIME_ZERO)

    def box(tc):
        w = np.abs(t - tc) < half
        return (float((1 - np.median(flux[w])) * 1e6), int(w.sum())) if w.sum() >= 5 else (None, int(w.sum()))

    out = {"event_box_ppm": box(event_bjd_tdb)[0], "reported_depth_ppm": depth_ppm, "eclipses": {}}
    for which in ("primary", "secondary"):
        ph = _f(eb.get(f"derived_{which}_ecl_phase"))
        if ph is None:
            continue
        n0 = math.ceil((t.min() - t_ref) * freq - ph)
        n1 = math.floor((t.max() - t_ref) * freq - ph)
        rows = []
        for n in range(n0, n1 + 1):
            tc = t_ref + (n + ph) / freq
            d, m = box(tc)
            if d is not None and abs(tc - event_bjd_tdb) > half:
                rows.append({"bjd_tdb": tc, "box_ppm": d, "n": m})
        depths = [r["box_ppm"] for r in rows]
        out["eclipses"][which] = {"count": len(rows), "median_box_ppm": float(np.median(depths)) if depths else None,
                                  "max_box_ppm": max(depths) if depths else None, "rows": rows}
    medians = [e["median_box_ppm"] for e in out["eclipses"].values() if e["median_box_ppm"] is not None]
    ev = out["event_box_ppm"]
    if not medians or ev is None:
        out["state"] = "not_tested"
    else:
        out["state"] = "clear" if max(medians) < ev / 3 else "consistent"
        out["note"] = (f"Predicted eclipses in the same sector dim the target by a median of "
                       f"{max(medians):.0f} ppm; the event box measures {ev:.0f} ppm.")
    return out


def variability_check(lc_path, event_bjd_tdb, duration_h, depth_ppm, n_harmonics=2):
    """Ask whether the dip is a minimum of the star's own quasi-periodic modulation.

    The light curve outside one duration of the event sets a Lomb-Scargle period and a
    harmonic model (with a linear trend). The model is then evaluated at the event. The dip
    is explained by variability when the modulation is strong (power >= 0.3), the event lies
    within 0.15 cycles of a model minimum, the dip lasts at least a tenth of a cycle, and the
    modulation's peak-to-peak amplitude is at least half the reported depth. Spot amplitudes
    evolve from cycle to cycle, so the residual after the model is reported but not required.
    A shorter dip is also explained when it lies within 0.15 cycles of a model minimum and
    the model alone produces at least half of the dip measured against its local flanks.
    """
    import numpy as np
    from astropy.io import fits
    from astropy.timeseries import LombScargle

    with fits.open(lc_path) as hdul:
        data = hdul[1].data
        t = np.asarray(data["TIME"], float) + hdul[1].header["BJDREFI"] + hdul[1].header["BJDREFF"]
        flux = np.asarray(data["PDCSAP_FLUX"], float)
        ok = np.isfinite(t) & np.isfinite(flux) & (np.asarray(data["QUALITY"]) == 0)
    t, flux = t[ok], flux[ok] / np.nanmedian(flux[ok])
    dur = duration_h / 24.0
    fit = np.abs(t - event_bjd_tdb) > dur
    span = t.max() - t.min()
    freq, power = LombScargle(t[fit], flux[fit]).autopower(minimum_frequency=2.0 / span,
                                                           maximum_frequency=1 / 0.3, samples_per_peak=20)
    best = int(np.argmax(power))
    period, peak = float(1 / freq[best]), float(power[best])

    def design(x):
        cols = [np.ones_like(x), x - event_bjd_tdb]
        for k in range(1, n_harmonics + 1):
            w = 2 * np.pi * k * (x - event_bjd_tdb) / period
            cols += [np.sin(w), np.cos(w)]
        return np.vstack(cols).T

    coef, *_ = np.linalg.lstsq(design(t[fit]), flux[fit], rcond=None)
    model = design(t) @ coef
    win = np.abs(t - event_bjd_tdb) < dur / 2
    flank = (np.abs(t - event_bjd_tdb) >= dur / 2) & (np.abs(t - event_bjd_tdb) < 1.5 * dur)

    def local_dip(y):
        return float((np.median(y[flank]) - np.median(y[win])) * 1e6) if win.sum() and flank.sum() else None

    box = local_dip(flux)
    model_dip = local_dip(model)
    resid = box - model_dip if box is not None and model_dip is not None else None
    grid = np.linspace(event_bjd_tdb - period / 2, event_bjd_tdb + period / 2, 2001)
    gm = design(grid) @ coef
    t_min = float(grid[int(np.argmin(gm))])
    offset = (event_bjd_tdb - t_min) / period
    ptp = float((gm.max() - gm.min()) * 1e6)
    whole_cycle = dur >= 0.1 * period and ptp >= depth_ppm / 2
    local = box is not None and model_dip is not None and box > 0 and model_dip >= box / 2
    explained = peak >= 0.3 and abs(offset) <= 0.15 and (whole_cycle or local)
    state = ("explained" if explained else
             "competitor" if peak >= 0.3 and ptp >= depth_ppm / 2 else "clear")
    return {"state": state, "ls_period_days": period, "ls_power": peak, "model_peak_to_peak_ppm": ptp,
            "event_local_dip_ppm": box, "model_local_dip_ppm": model_dip, "residual_local_dip_ppm": resid, "event_offset_from_model_minimum_cycles": offset,
            "duration_over_period": dur / period, "reported_depth_ppm": depth_ppm}


def tic_stellar(tic):
    """TIC 8.2 radius and mass from the CfA VizieR mirror, for targets without TOI stellar values."""
    from urllib.parse import urlencode
    from urllib.request import urlopen

    url = VIZIER_TIC + "?" + urlencode({"-source": "IV/39/tic82", "TIC": str(tic), "-out": "TIC,Rad,Mass,Teff"})
    with urlopen(url, timeout=60) as r:
        lines = [ln for ln in r.read().decode().splitlines() if ln and not ln.startswith("#")]
    for ln in lines[3:]:
        cols = [c.strip() for c in ln.split("\t")]
        if cols and cols[0] == str(tic):
            return {"rstar_rsun": _f(cols[1]), "mstar_msun": _f(cols[2]), "teff_k": _f(cols[3]), "url": url}
    return {"rstar_rsun": None, "mstar_msun": None, "teff_k": None, "url": url}


# ---------------------------------------------------------------- inputs

def _f(value):
    try:
        if value in (None, ""):
            return None
        out = float(value)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def load_targets(inventory_path, receipts_root):
    rows = json.loads(Path(inventory_path).read_text())
    targets = []
    for r in rows:
        if r.get("route") != "triaged" or r.get("tier") != "T2":
            continue
        dirs = sorted(glob.glob(os.path.join(receipts_root, "*", f"tic-{r['tic']}")))
        if not dirs:
            raise SystemExit(f"no triage receipt for TIC {r['tic']}")
        rdir = dirs[-1]
        tri = json.loads(Path(rdir, "TRIAGE.json").read_text())
        disc = tri.get("discovery") or {}
        best = disc.get("best_event") or {}
        toi_rows = disc.get("catalog_tois") or []
        toi = (toi_rows[0].get("row") if toi_rows else None) or {}
        dr3 = None
        gpath = Path(rdir, "gaia_dr3.csv")
        if gpath.is_file():
            g = sorted(csv.DictReader(gpath.open()), key=lambda x: float(x["separation"]))
            if g and float(g[0]["separation"]) * 3600 < 1.0:
                dr3 = g[0]["source_id"]
        targets.append({
            "name": r["name"], "slug": r["slug"], "tic": r["tic"],
            "ra_deg": r["ra_deg"], "dec_deg": r["dec_deg"], "frame": r["frame"], "epoch": r["epoch"],
            "receipt": os.path.relpath(rdir, ROOT),
            "toi_period_days": r.get("period_days"),
            "toi_t0_bjd": disc.get("catalog_t0_bjd"),
            "event_bjd_tdb": best.get("mid_bjd", r.get("event_bjd_tdb")),
            "event_product": best.get("product"),
            "duration_h": best.get("duration_h"),
            "depth_ppm": best.get("depth_ppm", r.get("depth_ppm")),
            "depth_err_ppm": best.get("depth_err_ppm", r.get("depth_err_ppm")),
            "snr": best.get("snr"),
            "tmag": (tri.get("target") or {}).get("tmag"),
            "rstar_rsun": _f(toi.get("Stellar Radius (R_Sun)")),
            "mstar_msun": _f(toi.get("Stellar Mass (M_Sun)")),
            "dr3_source_id_receipt": dr3,
            "stellar_source": "TOI row" if _f(toi.get("Stellar Radius (R_Sun)")) and _f(toi.get("Stellar Mass (M_Sun)")) else None,
        })
    return targets


# ---------------------------------------------------------------- archive layer

class Cache:
    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.is_file() else {}

    def query(self, adql, timeout=120):
        if adql in self.data and self.data[adql]["rows"] is not None:
            return self.data[adql]["rows"]
        rows, attempts = _tap_csv(adql, timeout=timeout)
        self.data[adql] = {"rows": rows, "attempts": attempts}
        self.path.write_text(json.dumps(self.data))
        if rows is None:
            raise RuntimeError(f"TAP failed: {attempts[-1].get('error')} for {adql[:120]}")
        return rows


def resolve_dr3(cache, t):
    """Nearest Gaia DR3 source within 2 arcsec of the TOI position (DR2 positions at J2015.5)."""
    q = ("SELECT source_id, phot_g_mean_mag, DISTANCE(POINT(ra, dec), POINT({ra}, {dec})) AS d "
         "FROM gaiadr3.gaia_source WHERE 1 = CONTAINS(POINT(ra, dec), CIRCLE({ra}, {dec}, {r})) "
         "ORDER BY d").format(ra=t["ra_deg"], dec=t["dec_deg"], r=2 / 3600)
    rows = cache.query(q)
    return rows


def gather(cache, targets):
    for t in targets:
        if not t["stellar_source"]:
            key = f"vizier-tic82:{t['tic']}"
            if key not in cache.data:
                cache.data[key] = {"rows": [tic_stellar(t["tic"])], "attempts": []}
                cache.path.write_text(json.dumps(cache.data))
            st = cache.data[key]["rows"][0]
            t["rstar_rsun"] = t["rstar_rsun"] or st["rstar_rsun"]
            t["mstar_msun"] = t["mstar_msun"] or st["mstar_msun"]
            t["stellar_source"] = "TIC 8.2 (VizieR IV/39/tic82)" if t["mstar_msun"] and t["rstar_rsun"] else "none"
        rows = resolve_dr3(cache, t)
        nearest = rows[0] if rows else None
        t["dr3_cone_rows"] = len(rows)
        t["dr3_source_id"] = t["dr3_source_id_receipt"] or (nearest or {}).get("source_id")
        t["dr3_identity_note"] = (
            "receipt" if t["dr3_source_id_receipt"] and nearest and nearest["source_id"] == t["dr3_source_id_receipt"]
            else "receipt (cone nearest differs)" if t["dr3_source_id_receipt"]
            else "nearest DR3 source within 2 arcsec" if nearest else "none")
    ids = [t["dr3_source_id"] for t in targets if t["dr3_source_id"]]
    nb = cache.query("SELECT * FROM gaiadr4.dr3_neighbourhood WHERE dr3_source_id IN ({})".format(",".join(ids)))
    by_dr3 = {}
    for r in nb:
        by_dr3.setdefault(r["dr3_source_id"], []).append(r)
    for t in targets:
        cands = [r for r in by_dr3.get(t["dr3_source_id"] or "", []) if r["probable_match"] == "true"]
        t["dr4_source_id"] = cands[0]["source_id"] if len(cands) == 1 else None
        t["dr4_identity_note"] = {0: "no probable DR4 match", 1: "unique probable match"}.get(
            len(cands), f"{len(cands)} probable matches")
    dr4_ids = [t["dr4_source_id"] for t in targets if t["dr4_source_id"]]
    id_list = ",".join(dr4_ids)
    src = {r["source_id"]: r for r in cache.query(
        f"SELECT {SOURCE_COLUMNS} FROM gaiadr4.gaia_source WHERE source_id IN ({id_list})")}
    tables = {}
    for name in NSS_TABLES:
        rows = cache.query(f"SELECT * FROM gaiadr4.{name} WHERE source_id IN ({id_list})")
        for r in rows:
            tables.setdefault(r["source_id"], {}).setdefault(name, []).append(r)
    for t in targets:
        sid = t["dr4_source_id"]
        t["dr4_source"] = src.get(sid) if sid else None
        t["dr4_rows"] = tables.get(sid, {}) if sid else {}
        s = t["dr4_source"] or {}
        ra, dec = _f(s.get("ra")) or t["ra_deg"], _f(s.get("dec")) or t["dec_deg"]
        q = ("SELECT e.*, g.ra, g.dec, g.phot_g_mean_mag, "
             "DISTANCE(POINT(g.ra, g.dec), POINT({ra}, {dec})) * 3600 AS sep_arcsec "
             "FROM gaiadr4.vari_eclipsing_binary AS e JOIN gaiadr4.gaia_source AS g ON g.source_id = e.source_id "
             "WHERE 1 = CONTAINS(POINT(g.ra, g.dec), CIRCLE({ra}, {dec}, {r}))").format(
                 ra=ra, dec=dec, r=NEIGHBOUR_RADIUS_ARCSEC / 3600)
        t["dr4_eb_cone"] = cache.query(q)
    return targets


# ---------------------------------------------------------------- assessment

def assess(t, t_peri_zero_jd=T_PERI_ORIGINS_JD_TCB):
    out = {k: t.get(k) for k in ("name", "slug", "tic", "ra_deg", "dec_deg", "frame", "epoch", "receipt",
                                 "toi_period_days", "toi_t0_bjd", "event_bjd_tdb", "event_product", "duration_h",
                                 "depth_ppm", "depth_err_ppm", "snr", "tmag", "rstar_rsun", "mstar_msun",
                                 "stellar_source", "dr3_source_id", "dr3_identity_note", "dr4_source_id", "dr4_identity_note")}
    src = t.get("dr4_source") or {}
    rows = t.get("dr4_rows") or {}
    gmag_t = _f(src.get("phot_g_mean_mag"))
    window = period_window(t.get("duration_h"), t.get("rstar_rsun"), t.get("mstar_msun"), t.get("depth_ppm") or 0)
    out["period_window_days"] = window
    if t.get("toi_t0_bjd") and t.get("toi_period_days"):
        out["event_toi_phase"] = ((t["event_bjd_tdb"] - t["toi_t0_bjd"]) / t["toi_period_days"]) % 1.0
    half_dur_d = (t.get("duration_h") or 0) / 48.0

    ebs = []
    for eb in t.get("dr4_eb_cone") or []:
        g = _f(eb.get("phot_g_mean_mag"))
        is_target = eb["source_id"] == t.get("dr4_source_id")
        ratio = 1.0 if is_target else (10 ** (-0.4 * (g - gmag_t)) if g is not None and gmag_t is not None else None)
        res = eb_eclipse_test(t["event_bjd_tdb"], eb, t.get("depth_ppm"), 1e9 if is_target else (ratio or 0.0))
        ebs.append({"source_id": eb["source_id"], "is_target": is_target,
                    "sep_arcsec": _f(eb.get("sep_arcsec")), "g_mag": g, "flux_ratio_to_target_g": ratio,
                    "global_ranking": _f(eb.get("global_ranking")), **res})
    out["dr4_eclipsing_binaries_within_2px"] = ebs

    orbits = []
    for table in ("nss_two_body_orbit", "nss_multiple_orbits", "rvs_two_body_orbit"):
        for o in rows.get(table, []):
            per = _f(o.get("period"))
            item = {"table": table, "solution_type": o.get("solution_type"), "period_days": per,
                    "eccentricity": _f(o.get("eccentricity")), "inclination_deg": _f(o.get("inclination")),
                    "mass_function_msun": _f(o.get("mass_function")),
                    "semi_major_axis_mas": _f(o.get("semi_major_axis")),
                    "significance": _f(o.get("significance")),
                    "toi_period_ratio": (per / t["toi_period_days"]) if per and t.get("toi_period_days") else None,
                    "in_duration_window": bool(window and per and window[0] <= per <= window[1])}
            per_origin = {name: orbit_conjunction_test(t["event_bjd_tdb"], o, jd, half_dur_d)
                          for name, jd in t_peri_zero_jd.items()}
            states = {r.get("state") for r in per_origin.values()}
            item["conjunction"] = {"state": states.pop() if len(states) == 1 else "inconclusive_origin",
                                   "by_origin": per_origin}
            orbits.append(item)
    out["dr4_orbits"] = orbits
    out["dr4_masses"] = [{k: _f(m.get(k)) for k in ("m1", "m2", "m2_lower", "m2_upper")} | {"flag": m.get("flag")}
                         for m in rows.get("nss_masses", [])]
    pts = []
    for p in rows.get("vari_planetary_transit", []):
        per, ref = _f(p.get("transit_period")), _f(p.get("transit_reference_time"))
        dur = _f(p.get("transit_duration"))
        if per and ref is not None:
            ref_tdb = tcb_to_tdb_jd(ref + GAIA_TIME_ZERO)
            n = round((t["event_bjd_tdb"] - ref_tdb) / per)
            off = t["event_bjd_tdb"] - (ref_tdb + n * per)
            pts.append({"period_days": per, "depth_mmag": _f(p.get("transit_depth")), "duration_d": dur,
                        "offset_d": off, "event_phase": ((t["event_bjd_tdb"] - ref_tdb) / per) % 1.0, "toi_period_ratio": per / t["toi_period_days"] if t.get("toi_period_days") else None})
    out["dr4_planetary_transit"] = pts
    out["dr4_exoplanet_candidates"] = [{k: e.get(k) for k in ("gaia_candidate_id", "gaia_confirmed_id", "known_system",
                                                               "origin", "solution_type")}
                                       for e in rows.get("gaia_exoplanet_candidates", [])]
    out["context"] = {
        "g_mag": gmag_t, "parallax_mas": _f(src.get("parallax")), "parallax_error_mas": _f(src.get("parallax_error")),
        "ruwe": _f(src.get("ruwe")), "astrometric_excess_noise_mas": _f(src.get("astrometric_excess_noise")),
        "ipd_frac_multi_peak": _f(src.get("ipd_frac_multi_peak")),
        "rv_renormalised_gof": _f(src.get("rv_renormalised_gof")), "rv_assumed_sb2": src.get("rv_assumed_sb2"),
        "acceleration_solutions": [r.get("solution_type") for r in rows.get("nss_acceleration_astro", [])],
        "non_linear_spectro": [r.get("solution_type") for r in rows.get("nss_non_linear_spectro", [])],
        "rv_std_dev_kms": [_f(r.get("std_dev_rv")) for r in rows.get("vari_rad_vel_statistics", [])],
    }
    plx = out["context"]["parallax_mas"]
    if plx is None:
        for table in ("nss_acceleration_astro", "nss_two_body_orbit"):
            for r in rows.get(table, []):
                if _f(r.get("parallax")) is not None:
                    plx = _f(r.get("parallax"))
                    out["context"]["parallax_mas"] = plx
                    out["context"]["parallax_error_mas"] = _f(r.get("parallax_error"))
                    out["context"]["parallax_source"] = f"gaiadr4.{table}"
                    break
            if plx is not None:
                break
    if window and plx and t.get("mstar_msun"):
        pmax = window[1]
        p_lo = max(window[0], ORBIT_P_FLOOR_DAYS)
        p_hi = min(window[1], DR4_BASELINE_DAYS)
        clean = (not out["dr4_orbits"] and not out["context"]["acceleration_solutions"]
                 and out["context"]["ruwe"] is not None and out["context"]["ruwe"] < 1.4)
        bound = None
        if p_lo <= p_hi:
            m_lo = mass_for_signature(p_lo, t["mstar_msun"], plx)
            m_hi = mass_for_signature(p_hi, t["mstar_msun"], plx)
            bound = {"p_range_days": [p_lo, p_hi],
                     "mass_mjup_at_p_lo": m_lo / M_JUP_SUN if m_lo else None,
                     "mass_mjup_at_p_hi": m_hi / M_JUP_SUN if m_hi else None,
                     "applies": clean,
                     "note": (f"A dark companion of at least these masses on a {p_lo:.0f}-{p_hi:.0f} d orbit "
                              f"would move the photocentre by {WOBBLE_BOUND_MAS} mas or more; "
                              + ("DR4 reports a clean single-star solution (RUWE < 1.4, no orbit or acceleration)."
                                 if clean else "DR4 binarity indicators prevent using this as a bound."))}
        out["sensitivity"] = {
            "p_max_days": pmax,
            "astrometric_bound": bound,
            "alpha_1mjup_mas": astrometric_signature_mas(pmax, t["mstar_msun"], M_JUP_SUN, plx),
            "alpha_13mjup_mas": astrometric_signature_mas(pmax, t["mstar_msun"], 13 * M_JUP_SUN, plx),
            "alpha_80mjup_mas": astrometric_signature_mas(pmax, t["mstar_msun"], 80 * M_JUP_SUN, plx),
            "parallax_error_mas": out["context"]["parallax_error_mas"],
        }
    return out


def verdict(a):
    """Summarise one target. Matches explain; binarity competes; nothing here promotes."""
    for eb in a["dr4_eclipsing_binaries_within_2px"]:
        if eb.get("state") == "match" and (eb.get("tess_fold") or {}).get("state") != "clear":
            who = "host" if eb["is_target"] else f"neighbour {eb['source_id']} at {eb['sep_arcsec']:.1f} arcsec"
            return {"class": "explained_by_dr4_eclipse",
                    "note": f"Dip falls in the DR4 {eb['eclipse']} eclipse window of the {who}."}
    for o in a["dr4_orbits"]:
        if o["conjunction"].get("state") == "match" and o["in_duration_window"]:
            return {"class": "explained_by_dr4_orbit",
                    "note": f"Dip falls at a conjunction of the DR4 {o['solution_type']} orbit (P = {o['period_days']:.4f} d)."}
    var = a.get("variability") or {}
    if var.get("state") == "explained":
        return {"class": "explained_by_stellar_variability",
                "note": (f"Dip is a minimum of a {var['ls_period_days']:.2f} d modulation "
                         f"(peak-to-peak {var['model_peak_to_peak_ppm']:.0f} ppm, event "
                         f"{var['event_offset_from_model_minimum_cycles']:+.2f} cycles from a model minimum).")}
    for p in a["dr4_planetary_transit"]:
        if p["duration_d"] and abs(p["offset_d"]) <= p["duration_d"]:
            return {"class": "dr4_transit_ephemeris_match",
                    "note": f"Dip falls within one duration of the DR4 transit ephemeris (P = {p['period_days']:.4f} d)."}
    reasons, cleared = [], []
    if any(o["in_duration_window"] for o in a["dr4_orbits"]):
        reasons.append("DR4 orbit inside the duration-allowed period range, timing not matched")
    for o in a["dr4_orbits"]:
        ratio = o.get("toi_period_ratio")
        if ratio and abs(ratio - 1) < 0.01:
            phase = a.get("event_toi_phase")
            where = f"; dip at TOI phase {phase:.3f}" if phase is not None else ""
            reasons.append(f"DR4 {o['solution_type']} orbit at the TOI period (P = {o['period_days']:.4f} d){where}")
        else:
            reasons.append(f"DR4 {o['solution_type']} orbit, P = {o['period_days']:.1f} d")
    for eb in a["dr4_eclipsing_binaries_within_2px"]:
        fold = (eb.get("tess_fold") or {}).get("state")
        if fold == "clear":
            cleared.append(f"DR4 eclipsing binary {eb['source_id']} at {eb['sep_arcsec']:.1f} arcsec: "
                           "its predicted eclipses in the discovery sector are too shallow to give the dip")
        elif eb.get("state") in ("inconclusive", "inconclusive_broad_eclipse", "time_match_depth_too_shallow", "match"):
            reasons.append(f"DR4 eclipsing binary {eb['source_id']} within 2 TESS pixels, timing {eb.get('state')}")
    for p in a["dr4_planetary_transit"]:
        if p["duration_d"] and p["period_days"] and abs(p["event_phase"] - 0.5) * p["period_days"] <= 2 * p["duration_d"]:
            reasons.append(f"dip at phase {p['event_phase']:.3f} of the DR4 transit ephemeris (secondary-eclipse phase)")
    ctx = a["context"]
    if ctx["acceleration_solutions"]:
        reasons.append("DR4 acceleration solution")
    if ctx["ruwe"] and ctx["ruwe"] > 1.4:
        reasons.append(f"RUWE {ctx['ruwe']:.2f}")
    if ctx["ipd_frac_multi_peak"] and ctx["ipd_frac_multi_peak"] > 10:
        reasons.append(f"multi-peak image fraction {ctx['ipd_frac_multi_peak']:.0f}%")
    if ctx["rv_assumed_sb2"] in ("true", "True", "1"):
        reasons.append("RVS spectra flagged SB2")
    if ctx["non_linear_spectro"]:
        reasons.append("DR4 non-linear RV trend")
    competitor_var = var.get("state") == "competitor"
    if competitor_var:
        cleared.append(f"stellar modulation P = {var['ls_period_days']:.2f} d, peak-to-peak "
                       f"{var['model_peak_to_peak_ppm']:.0f} ppm (competitor, not matched to the dip)")
    if reasons:
        return {"class": "binarity_competitor", "note": "; ".join(dict.fromkeys(reasons + cleared))}
    if not a.get("dr4_source_id"):
        return {"class": "no_dr4_identity", "note": a.get("dr4_identity_note")}
    if competitor_var:
        return {"class": "variability_competitor", "note": "; ".join(cleared)}
    return {"class": "no_dr4_constraint",
            "note": "; ".join(cleared) if cleared else "No DR4 eclipse, orbit, transit or binarity indicator."}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--receipts", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--lc-dir", required=True, help="scratch directory for discovery light curves")
    args = ap.parse_args(argv)
    cache = Cache(args.cache)
    targets = gather(cache, load_targets(args.inventory, args.receipts))
    results = []
    for t in targets:
        a = assess(t, T_PERI_ORIGINS_JD_TCB)
        for eb, raw in zip(a["dr4_eclipsing_binaries_within_2px"], t.get("dr4_eb_cone") or []):
            if eb.get("in_window") and a.get("event_product", "").endswith("_lc.fits"):
                lc = Path(args.lc_dir) / a["event_product"]
                if not lc.is_file():
                    from urllib.request import urlretrieve
                    lc.parent.mkdir(parents=True, exist_ok=True)
                    urlretrieve(spoc_url(a["event_product"]), lc)
                eb["tess_fold"] = tess_fold_check(lc, raw, a["event_bjd_tdb"], a["duration_h"], a["depth_ppm"])
                eb["tess_fold"]["product_url"] = spoc_url(a["event_product"])
        bound = (a.get("sensitivity") or {}).get("astrometric_bound") or {}
        if bound.get("applies") and bound.get("mass_mjup_at_p_hi") and bound["mass_mjup_at_p_hi"] < 200 \
                and a.get("event_product", "").endswith("_lc.fits"):
            lc = Path(args.lc_dir) / a["event_product"]
            if not lc.is_file():
                from urllib.request import urlretrieve
                lc.parent.mkdir(parents=True, exist_ok=True)
                urlretrieve(spoc_url(a["event_product"]), lc)
            a["variability"] = variability_check(lc, a["event_bjd_tdb"], a["duration_h"], a["depth_ppm"])
            a["variability"]["product_url"] = spoc_url(a["event_product"])
        a["verdict"] = verdict(a)
        results.append(a)
    Path(args.out).write_text(json.dumps({"t_periastron_origins_jd_tcb": T_PERI_ORIGINS_JD_TCB,
                                          "results": results}, indent=1) + "\n")
    counts = {}
    for r in results:
        counts[r["verdict"]["class"]] = counts.get(r["verdict"]["class"], 0) + 1
        print(r["name"], r["verdict"]["class"], "|", r["verdict"]["note"])
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
