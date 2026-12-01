"""Conservative, bounded diagnostics for independent TESS time series.

These are descriptive follow-up statistics, not search-calibrated significance
or evidence that a catalog ephemeris identifies the discovery event.
"""
from __future__ import annotations

import math


def phase_diagnostics(lc, event, periods, measure, checkpoint=lambda: None):
    """Compare odd/even depths, box/triangle shapes and scan secondary phase.

    Periods are preselected aliases; every sector is analyzed independently.
    Window depths use the same local-flank measurement as the held-out search.
    The secondary scan is explicitly uncorrected for its trials and correlations.
    """
    import numpy as np

    result = {"state": "not_tested", "aliases": [], "truncated_aliases": len(periods) > 8,
              "note": "Descriptive tests only; alias selection, red noise and secondary-phase trials are not calibrated."}
    t = np.asarray(lc.t, float)
    flux = np.asarray(lc.col["PDCSAP_FLUX"], float)
    ok = np.asarray(lc.ok, bool) & np.isfinite(t) & np.isfinite(flux)
    duration = float(event["duration_h"]) / 24
    epoch = float(event["mid_bjd"])
    if ok.sum() < 50 or duration <= 0:
        return result
    series = (t, flux, lc.col.get("PDCSAP_FLUX_ERR", t * float("nan")), ok)
    for period in periods[:8]:
        checkpoint()
        if not math.isfinite(period) or period <= 10 * duration:
            continue
        lo = math.ceil((float(t[ok].min()) - epoch) / period)
        hi = math.floor((float(t[ok].max()) - epoch) / period)
        if hi - lo + 1 > 128:
            result["aliases"].append({"period_days": period, "state": "not_tested", "reason": "cycle_budget_exceeded"})
            continue
        rows = []
        for cycle in range(lo, hi + 1):
            value = measure(series, epoch + cycle * period, duration, None)
            depth, error = value.get("depth_ppm"), value.get("depth_error_ppm")
            if (depth is not None and error is not None and math.isfinite(depth)
                    and math.isfinite(error) and error > 0):
                rows.append((cycle, float(depth), float(error)))
        groups = [[r for r in rows if r[0] % 2 == parity] for parity in (0, 1)]
        odd_even = {"state": "not_tested", "even_windows": len(groups[0]), "odd_windows": len(groups[1])}
        if all(len(g) >= 2 for g in groups):
            # Between-event scatter rather than cadence-level errors controls this comparison.
            means = [float(np.mean([r[1] for r in g])) for g in groups]
            se = [float(np.std([r[1] for r in g], ddof=1) / math.sqrt(len(g))) for g in groups]
            uncertainty = math.hypot(*se)
            odd_even = {"state": "inconclusive", "even_windows": len(groups[0]), "odd_windows": len(groups[1]),
                        "even_mean_ppm": means[0], "odd_mean_ppm": means[1],
                        "difference_ppm": means[1] - means[0], "difference_scatter_error_ppm": uncertainty,
                        "note": "Window scatter omits common systematics; zero scatter is not infinite significance."}
        # A local-flank normalized template comparison, conditional on the fixed ephemeris.
        normalized, phases = [], []
        for cycle, _, _ in rows:
            mid = epoch + cycle * period
            dt = t - mid
            flank = ok & (np.abs(dt) > duration) & (np.abs(dt) <= 2 * duration)
            fit = ok & (np.abs(dt) <= duration)
            if flank.sum() >= 10 and fit.sum() >= 8:
                base = float(np.median(flux[flank]))
                normalized.extend((flux[fit] - base).tolist())
                phases.extend((dt[fit] / duration).tolist())
        shape = {"state": "not_tested"}
        if len(normalized) >= 40 and len(rows) >= 2:
            y, x = np.asarray(normalized), np.asarray(phases)
            noise = float(1.4826 * np.median(np.abs(y[np.abs(x) > .55] - np.median(y[np.abs(x) > .55])))) if np.any(np.abs(x) > .55) else 0
            if noise > 0 and math.isfinite(noise):
                scores = {}
                for name, template in (("box", (np.abs(x) <= .5).astype(float)),
                                       ("triangle", np.maximum(0, 1 - np.abs(x) / .5))):
                    design = np.column_stack([np.ones(len(y)), -template])
                    coef = np.linalg.lstsq(design, y, rcond=None)[0]
                    residual = y - design @ coef
                    scores[name] = float(np.sum((residual / noise) ** 2))
                shape = {"state": "inconclusive", "n_points": len(y), "box_chi2": scores["box"],
                         "triangle_chi2": scores["triangle"],
                         "triangle_minus_box_chi2": scores["triangle"] - scores["box"],
                         "note": "Fixed-duration, non-integrated templates; correlated noise and cadence are unmodeled."}
        scan = []
        # Coarse predeclared grid; avoid primary and adjacent windows.
        for phase in np.arange(.1, .901, .05):
            if min(phase, 1 - phase) * period <= 3 * duration:
                continue
            depths = []
            for cycle in range(lo - 1, hi + 1):
                value = measure(series, epoch + (cycle + phase) * period, duration, None)
                d, e = value.get("depth_ppm"), value.get("depth_error_ppm")
                if d is not None and e is not None and math.isfinite(d) and math.isfinite(e) and e > 0:
                    depths.append(float(d))
            if len(depths) >= 2:
                mean = float(np.mean(depths))
                scatter = float(np.std(depths, ddof=1) / math.sqrt(len(depths)))
                scan.append({"phase": round(float(phase), 3), "n_windows": len(depths),
                             "mean_depth_ppm": mean, "scatter_error_ppm": scatter})
        secondary = {"state": "not_tested", "tested_phases": len(scan)}
        if scan:
            secondary = {"state": "inconclusive", "tested_phases": len(scan),
                         "deepest": max(scan, key=lambda v: v["mean_depth_ppm"]),
                         "grid": scan, "note": "Deepest phase is selected after scanning; no false-alarm calibration."}
        result["aliases"].append({"period_days": period, "state": "inconclusive", "odd_even": odd_even,
                                  "shape": shape, "secondary": secondary})
    if result["aliases"]:
        result["state"] = "inconclusive"
    return result


def gaia_quality(source_id, opener, timestamp):
    """Query official Gaia DR3 columns at the AIP TAP mirror for one exact ID."""
    import hashlib
    import re
    import xml.etree.ElementTree as ET
    from urllib.parse import urlencode

    endpoint = "https://gaia.aip.de/tap/sync"
    result = {"state": "not_tested", "archive": "Gaia DR3", "endpoint": endpoint,
              "retrieved_utc": timestamp, "source_id": str(source_id),
              "note": "Astrometric flags are diagnostics, not a multiplicity classification."}
    if not re.fullmatch(r"[0-9]+", str(source_id)):
        result["reason"] = "invalid_source_id"
        return result
    query = ("SELECT TOP 2 source_id,ruwe,non_single_star,ipd_frac_multi_peak "
             f"FROM gaiadr3.gaia_source WHERE source_id={source_id}")
    result["query"] = query
    url = endpoint + "?" + urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "votable", "QUERY": query})
    try:
        with opener(url, timeout=25) as response:
            body = response.read(1024**2 + 1)
            result["http_status"] = getattr(response, "status", None)
        if len(body) > 1024**2:
            raise ValueError("Gaia diagnostics exceed the byte cap")
        result["sha256"] = hashlib.sha256(body).hexdigest()
        xml = ET.fromstring(body)
        statuses = [x.get("value") for x in xml.findall('.//{*}INFO') if x.get("name") == "QUERY_STATUS"]
        if statuses != ["OK"]:
            raise ValueError("Gaia TAP query did not return an untruncated OK response")
        fields = [v.get("name") for v in xml.findall('.//{*}TABLE/{*}FIELD')]
        expected = ["source_id", "ruwe", "non_single_star", "ipd_frac_multi_peak"]
        if fields != expected:
            raise ValueError("Unexpected Gaia diagnostic columns")
        rows = [[v.text or "" for v in row] for row in xml.findall('.//{*}TABLEDATA/{*}TR')]
        if len(rows) != 1 or len(rows[0]) != 4 or rows[0][0] != str(source_id):
            raise ValueError("Gaia diagnostic source identity is missing or ambiguous")
        values = {}
        for key, value in zip(expected[1:], rows[0][1:]):
            if not value.strip():
                values[key] = None
            elif key == "ruwe":
                values[key] = float(value)
                if not math.isfinite(values[key]) or values[key] < 0:
                    raise ValueError("Invalid RUWE")
            else:
                values[key] = int(value)
                if values[key] < 0 or (key == "ipd_frac_multi_peak" and values[key] > 100):
                    raise ValueError("Invalid Gaia diagnostic flag")
        result.update(state="inconclusive", values=values,
                      missing=[key for key, value in values.items() if value is None])
    except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    return result
