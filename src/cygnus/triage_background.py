"""Background-model checks on a triage discovery dip.

The discovery guard's original background test compares each engineering
series' in-box shift with random epochs of the same light curve. A small rise
in the SPOC background estimate can pass that test and still cause the whole
dip: SAP flux is raw aperture flux minus the background model, so a background
rise is subtracted from the target one for one. On TOI-3713 sector 86 the
asteroid (35) Leukothea crossed the stamp's top row, the background estimate
rose by about 3 e-/s per pixel, and over 7 aperture pixels that removed about
21 e-/s, 1.6% of the aperture flux. The scatter test gave z = +0.7 and passed.

Two checks close that gap:

* ``implied_shift_check`` compares the dip depth with the flux shift the
  background model implies (aperture pixels x background change per pixel /
  aperture flux).
* ``moving_object_check`` asks SkyBoT for known solar-system objects near the
  target at the dip time. An outage or a missing input is ``not_tested``,
  never ``passed``.

``combine_background`` folds both into the guard's single ``background`` state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

TESS_PIX_ARCSEC = 21.0
# Light-curve products whose SAP_BKG is the background model summed over the
# optimal aperture in e-/s, with SAP_FLUX in e-/s (TESS SDPDD, LC extension).
APERTURE_SUM_PIPELINES = ("SPOC", "TESS-SPOC")
_ORDER = {"not_tested": 0, "passed": 1, "inconclusive": 2, "failed": 3}


@dataclass(frozen=True)
class BackgroundGuardRule:
    """Thresholds for the background checks on a discovery dip.

    ``implied_fail_fraction``: the background check fails when the flux shift
    implied by the in-dip background change is at least this fraction of the
    dip depth. ``implied_inconclusive_fraction`` is the lower step. The defaults
    are a starting point set from one case (TOI-3713 sector 86, where the ratio
    was about 1.5), not a calibration. A background change smaller than
    ``min_change_snr`` times its own measurement error is treated as no change,
    so flank noise alone cannot fail a shallow dip.

    The moving-object lookup is a SkyBoT cone of ``moving_object_radius_arcsec``
    seen from ``moving_object_location`` (``C57`` is TESS; seen from the
    geocentre a main-belt object can sit arcminutes away). An object counts when
    it lies within ``moving_object_near_arcsec`` plus its own motion over the
    dip's duration and is at least ``moving_object_min_flux_fraction`` of the
    depth in flux. One that counts makes the background check inconclusive, and
    failed when the background estimate also rose in the dip.
    """

    implied_fail_fraction: float = 0.5
    implied_inconclusive_fraction: float = 0.2
    min_change_snr: float = 3.0
    moving_object_lookup: bool = True
    moving_object_radius_arcsec: float = 600.0
    moving_object_near_arcsec: float = 8 * TESS_PIX_ARCSEC
    moving_object_location: str = "C57"
    moving_object_min_flux_fraction: float = 0.1

    def __post_init__(self):
        if not 0 < self.implied_inconclusive_fraction <= self.implied_fail_fraction:
            raise ValueError("Need 0 < implied_inconclusive_fraction <= implied_fail_fraction")


DEFAULT_BACKGROUND_RULE = BackgroundGuardRule()


def _finite(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def implied_flux_shift(delta_bkg_per_pixel: float, n_pixels: float, aperture_flux: float) -> float:
    """Fractional flux change the background model imposes on the aperture.

    A positive background change is subtracted from the target, so a positive
    result is a flux deficit (a dip) of that fraction.
    """
    if not aperture_flux > 0 or not n_pixels > 0:
        raise ValueError("Aperture flux and pixel count must be positive")
    return n_pixels * delta_bkg_per_pixel / aperture_flux


def implied_shift_check(lc, tmid: float, duration: float, depth_ppm, rule: BackgroundGuardRule = DEFAULT_BACKGROUND_RULE) -> dict:
    """Compare a dip with the flux shift its in-dip background change implies.

    ``lc.aperture`` must say how SAP_BKG is defined: ``{"background":
    "aperture_sum", "flux_e_s": <median raw SAP_FLUX>, "n_pixels": <NPIXSAP or
    None>}``. Without it, or without enough in-dip and flank cadences, the check
    is ``not_tested``. ``duration`` is in days.
    """
    import numpy as np

    out = {"state": "not_tested", "fail_fraction": rule.implied_fail_fraction,
           "inconclusive_fraction": rule.implied_inconclusive_fraction}
    aperture = getattr(lc, "aperture", None) or {}
    flux = _finite(aperture.get("flux_e_s"))
    depth = _finite(depth_ppm)
    if aperture.get("background") != "aperture_sum" or flux is None or flux <= 0 or "SAP_BKG" not in lc.col:
        out["note"] = "The product does not state SAP_BKG as an aperture sum with SAP_FLUX in e-/s."
        return out
    if depth is None or depth <= 0:
        out["note"] = "No positive dip depth to compare."
        return out
    bkg = np.asarray(lc.col["SAP_BKG"], float)
    delta_t = np.abs(lc.t - tmid)
    good = lc.ok & np.isfinite(bkg)
    inside = good & (delta_t <= duration / 2)
    flank = good & (delta_t > duration) & (delta_t <= 3 * duration)
    if inside.sum() < 3 or flank.sum() < 10:
        out["note"] = f"Needs 3 in-dip and 10 flank cadences; has {int(inside.sum())} and {int(flank.sum())}."
        return out
    delta_total = float(np.median(bkg[inside]) - np.median(bkg[flank]))
    sigma = 1.4826 * float(np.median(np.abs(bkg[flank] - np.median(bkg[flank]))))
    # Error of a difference of medians: 1.2533 sigma / sqrt(n) for each median.
    error = 1.2533 * sigma * math.sqrt(1 / inside.sum() + 1 / flank.sum())
    change_snr = delta_total / error if error > 0 else math.inf if delta_total else 0.0
    n_pixels = _finite(aperture.get("n_pixels"))
    if n_pixels is not None and n_pixels > 0:
        per_pixel = delta_total / n_pixels
        shift = implied_flux_shift(per_pixel, n_pixels, flux)
    else:
        per_pixel = None
        shift = implied_flux_shift(delta_total, 1, flux)
    ratio = shift / (depth * 1e-6)
    state = ("passed" if change_snr < rule.min_change_snr else
             "failed" if ratio >= rule.implied_fail_fraction else
             "inconclusive" if ratio >= rule.implied_inconclusive_fraction else "passed")
    out.update(state=state, background_change_e_s=delta_total, background_change_err_e_s=error,
               background_change_snr=change_snr, background_change_per_pixel_e_s=per_pixel,
               aperture_pixels=n_pixels, aperture_flux_e_s=flux, implied_shift_ppm=shift * 1e6,
               depth_ppm=depth, implied_over_depth=ratio,
               note="Implied shift = aperture pixels x in-dip background change per pixel / aperture flux; "
                    "positive values are a flux deficit.")
    return out


def skybot_lookup(ra_deg: float, dec_deg: float, bjd_tdb: float, *, radius_arcsec: float, location: str) -> list[dict]:
    """Known solar-system objects from SkyBoT at a BJD_TDB epoch. Raises when the service cannot answer."""
    from .multi.archives import base
    from .multi.measures import bjd_tdb_to_utc_iso

    iso = bjd_tdb_to_utc_iso(bjd_tdb, ra_deg, dec_deg)
    target = base.Target(name="triage-dip", ra_deg=ra_deg, dec_deg=dec_deg)
    refs = base.get("skybot").discover(target, epoch_iso=iso, radius_arcsec=radius_arcsec, location=location)
    rows = []
    for ref in refs:
        rows += list((ref.extra or {}).get("rows") or [])
    return rows


Lookup = Callable[..., list]


def moving_object_check(target, tmid: float, duration_h: float, depth_ppm,
                        rule: BackgroundGuardRule = DEFAULT_BACKGROUND_RULE, lookup: Lookup | None = None) -> dict:
    """Known solar-system objects near the target at the dip time.

    ``passed`` only when SkyBoT answered and listed nothing that counts.
    ``not_tested`` when the lookup is off, the position is missing or the
    service could not answer; ``inconclusive`` when an object counts or one
    lacks a magnitude or distance.
    """
    from .multi.measures import moving_object_hits

    out = {"state": "not_tested", "service": "SkyBoT", "location": rule.moving_object_location,
           "radius_arcsec": rule.moving_object_radius_arcsec}
    if not rule.moving_object_lookup:
        out["note"] = "Moving-object lookup is switched off."
        return out
    target = target or {}
    ra, dec = _finite(target.get("ra_deg")), _finite(target.get("dec_deg"))
    if ra is None or dec is None:
        out["note"] = "No target position."
        return out
    lookup = lookup or skybot_lookup
    try:
        rows = lookup(ra, dec, float(tmid), radius_arcsec=rule.moving_object_radius_arcsec,
                      location=rule.moving_object_location)
    except Exception as exc:  # noqa: BLE001 - an outage is recorded as not checked, never as an empty field
        out["note"] = f"Not checked: SkyBoT did not answer ({type(exc).__name__}: {str(exc)[:200]})."
        return out
    depth = _finite(depth_ppm)
    hits = moving_object_hits(rows, target_mag=_finite(target.get("tmag")), depth_ppm=depth,
                              min_flux_fraction_of_depth=rule.moving_object_min_flux_fraction,
                              near_arcsec=rule.moving_object_near_arcsec, window_h=float(duration_h))
    state = ("inconclusive" if hits["bright_enough"] or hits["unknown_brightness"] or hits["unknown_distance"]
             else "passed")
    out.update(state=state, **hits)
    out["note"] = (f"{len(hits['bright_enough'])} known object(s) within {rule.moving_object_near_arcsec:g}\" plus "
                   f"their motion over {float(duration_h):g} h and bright enough to matter."
                   if hits["bright_enough"] else
                   "No known object near the stamp at the dip time (supports, does not prove, a non-asteroid origin)."
                   if state == "passed" else "Objects with no magnitude or distance were listed.")
    return out


def combine_background(scatter_state: str, implied: dict, moving: dict, background_rose: bool) -> str:
    """One ``background`` state from the scatter test, the implied shift and the moving-object lookup.

    The worst tested state of the scatter test and the implied shift wins. A
    known moving object near the stamp raises that to inconclusive, or to failed
    when the background estimate also rose in the dip. A clear moving-object
    lookup adds nothing: it says no known object was there, not that the
    background model is sound. A check that could not run never turns another
    into a pass.
    """
    states = [scatter_state, implied.get("state", "not_tested")]
    if moving.get("state") == "inconclusive":
        states.append("failed" if moving.get("bright_enough") and background_rose else "inconclusive")
    return max(states, key=lambda s: _ORDER.get(s, 0))
