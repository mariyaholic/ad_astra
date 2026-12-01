"""TESS PRF sampling and a source-preference model with registration and model-floor profiling.

Official UPDATED_2.0 PRF layout: 9x9 subpixel sampling, CRPIX 59 (1-based). A source preference that
flips within allowed registrations/floors is INCONCLUSIVE.
"""

from __future__ import annotations

import numpy as np


def sample_prf(image, xx, yy, x0, y0):
    """Bilinear sample of a pixel-integrated PRF (centre index 58, 9 samples per pixel)."""
    from scipy.ndimage import map_coordinates

    return map_coordinates(image, [(yy - y0) * 9 + 58, (xx - x0) * 9 + 58], order=1, mode="constant", cval=0.0)


def source_model(prf, shape, x0, y0):
    ys, xs = np.mgrid[0:shape[0], 0:shape[1]].astype(float)
    m = sample_prf(prf, xs, ys, x0, y0)
    s = m.sum()
    return m / s if s > 0 else m


def fit_deficit(diff, sigma, models, *, floor=0.0):
    """Linear fit of a difference image to source models; ``floor`` adds a fractional model systematic."""
    d = np.asarray(diff, float).ravel()
    A = np.column_stack([np.asarray(m, float).ravel() for m in models])
    sig = np.sqrt(np.asarray(sigma, float).ravel() ** 2 + (floor * np.abs(d).max()) ** 2)
    c, *_ = np.linalg.lstsq(A / sig[:, None], d / sig, rcond=None)
    return {"amplitudes": c.tolist(), "chi2": float(np.sum(((d - A @ c) / sig) ** 2))}


def profile_source_preference(diff, sigma, prf, positions, *, shifts, floors=(0.01, 0.03, 0.05)):
    """Single-source hypotheses over a registration grid and model floors.

    ``positions`` = {name: (x, y)} in cutout pixels; ``shifts`` = iterable of (dx, dy) offsets.
    """
    shifts = list(shifts)
    per_floor = {}
    for fl in floors:
        scores = {name: min(fit_deficit(diff, sigma, [source_model(prf, np.shape(diff), x + dx, y + dy)],
                                        floor=fl)["chi2"] for dx, dy in shifts)
                  for name, (x, y) in positions.items()}
        per_floor[str(fl)] = {"chi2": scores, "best": min(scores, key=scores.get)}
    flips = len({v["best"] for v in per_floor.values()}) > 1
    return {"per_floor": per_floor, "preference_flips": flips,
            "state": "inconclusive" if flips else "single_preference",
            "note": "a flip under allowed floors/registration is the result; do not assign the source"}


def neighbor_flux_budget(baseline, difference, sigma, models, plane, winner, floors):
    """Compare the neighbor's TESS flux with its deficit in the same cutout.

    Fit all catalogued sources and a plane to the interpolated out-of-event
    image. Use a single positive source and a plane for the deficit. Repeat
    both fits at each common registration and model floor. The diagonal pixel
    errors and model floors describe this conditional flux budget only.
    """
    result = {"state": "inconclusive", "source": winner, "flux_unit": "electron/s",
              "method": "joint out-of-event sources and plane; one deficit source and plane; common registration"}
    try:
        images = [np.asarray(image, float) for image in (baseline, difference, sigma)]
        shape = images[0].shape
        if (len(shape) != 2 or any(a.shape != shape or not np.isfinite(a).all() for a in images)
                or np.any(images[2] <= 0)):
            return dict(result, reason="invalid baseline, deficit or uncertainty image")
        if not isinstance(models, dict) or winner not in models or len(models) < 2 or not plane:
            return dict(result, reason="target, neighbor or background model unavailable")
        names = list(models)
        shift_count = len(models[winner])
        if not shift_count or any(len(models[n]) != shift_count for n in names):
            return dict(result, reason="inconsistent registration grids")
        templates = [np.asarray(a, float) for a in plane]
        templates.extend(np.asarray(a, float) for name in names for a in models[name])
        if any(a.shape != shape or not np.isfinite(a).all() for a in templates):
            return dict(result, reason="invalid source or background template")
        floors = [float(floor) for floor in floors]
        if not floors or any(not np.isfinite(floor) or floor < 0 for floor in floors):
            return dict(result, reason="invalid model floors")
        baseline, difference, sigma = (image.ravel() for image in images)
        plane = [np.asarray(a, float) for a in plane]
        models = {name: [np.asarray(a, float) for a in models[name]] for name in names}
    except (TypeError, ValueError, OverflowError):
        return dict(result, reason="invalid flux budget inputs")
    source_index = len(plane) + names.index(winner)

    def flux(image, templates, column, floor):
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            weights = np.hypot(sigma, floor * np.max(np.abs(image)))
            design = np.column_stack([a.ravel() for a in templates]) / weights[:, None]
            scaled = image / weights
        if (len(image) <= design.shape[1] or not np.isfinite(design).all()
                or not np.isfinite(scaled).all() or not np.isfinite(weights).all()):
            return None
        try:
            if np.linalg.cond(design) > 1e6:
                return None
            coeff, _, rank, _ = np.linalg.lstsq(design, scaled, rcond=None)
            if rank != len(coeff):
                return None
            residual = scaled - design @ coeff
            reduced = float(residual @ residual / (len(image) - len(coeff)))
            if not np.isfinite(reduced) or reduced > 3:
                return None
            covariance = np.linalg.inv(design.T @ design) * max(reduced, 1)
            variance = covariance[column, column]
            if not np.isfinite(variance) or variance < 0:
                return None
            return float(coeff[column]), float(np.sqrt(variance))
        except np.linalg.LinAlgError:
            return None

    bounds = []
    for floor in floors:
        for shift in range(len(models[winner])):
            total = flux(baseline, [*plane, *(models[n][shift] for n in names)], source_index, floor)
            missing = flux(difference, [*plane, models[winner][shift]], -1, floor)
            if total is None or missing is None:
                return dict(result, reason="ill-conditioned or excessive residuals at a tested registration")
            bounds.append((total[0] - 3 * total[1], missing[0] - 3 * missing[1], missing[0] + 3 * missing[1]))
    if bounds:
        low_total = min(row[0] for row in bounds)
        low_deficit = min(row[1] for row in bounds)
        high_deficit = max(row[2] for row in bounds)
        result.update(n_fits=len(bounds), min_source_flux_lower_bound=low_total,
                      min_deficit_lower_bound=low_deficit, max_deficit_upper_bound=high_deficit)
        if 0 < low_deficit <= high_deficit < low_total:
            result["state"] = "passed"
    return result
