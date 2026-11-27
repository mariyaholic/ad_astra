"""Unit tests for the v6 T2 false-positive guards in cygnus.campaign.vet."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from cygnus.campaign import vet


def _synthetic_lc(n=5000, t0=2460000.0, dt=2.0 / 1440.0, flux=None, gap=None):
    t = t0 + np.arange(n) * dt
    y = np.ones(n, dtype=float) if flux is None else np.asarray(flux, dtype=float)
    ok = np.ones(n, dtype=bool)
    if gap is not None:
        lo, hi = gap
        ok &= ~((t >= lo) & (t <= hi))
    return SimpleNamespace(t=t, ok=ok, col={"PDCSAP_FLUX": y.copy(), "SAP_FLUX": y.copy()})


def test_flank_gap_and_sap_guard_passes_clean_interior_event():
    lc = _synthetic_lc(n=5000)
    res = vet.flank_gap_and_sap_guard(lc, 2460003.5, 0.1, pdc_depth_ppm=3000.0, sap_depth_ppm=2800.0)
    assert res["state"] == "passed"
    assert res["n_left"] >= 15 and res["n_right"] >= 15


def test_flank_gap_and_sap_guard_fails_sector_edge_and_sap_flip():
    lc = _synthetic_lc(n=5000, gap=(2460003.55, 2460004.2))
    edge = vet.flank_gap_and_sap_guard(lc, 2460003.50, 0.1, pdc_depth_ppm=3000.0, sap_depth_ppm=2900.0)
    assert edge["state"] == "failed"
    assert "gap" in edge["note"] or "flank" in edge["note"]

    lc_clean = _synthetic_lc(n=5000)
    ramp = vet.flank_gap_and_sap_guard(lc_clean, 2460003.5, 0.1, pdc_depth_ppm=8000.0, sap_depth_ppm=-2500.0)
    assert ramp["state"] == "failed"
    assert "SAP/PDCSAP" in ramp["note"]


def test_ephemeris_drift_guard_catches_drifted_primary_and_phase_half():
    # Catalog TOI at P=2.0 d, T0=2460001.0 d, depth 3000 ppm, but light curve is FLAT at catalog epochs!
    lc = _synthetic_lc(n=5000)
    sibs = [{"toi": "5633.01", "pl_orbper": 2.0, "pl_tranmid": 2460001.0, "pl_trandep": 3000.0, "pl_trandurh": 2.4}]
    drifted = vet.ephemeris_drift_guard(lc, sibs, tmid=2460002.4, dur=0.1, depth_ppm=2900.0)
    assert drifted["state"] == "failed"
    assert "drifted ephemeris" in drifted["note"]

    # Now inject the catalog primary transits so catalog IS recovered, and test phase 0.5 vs phase 0.72
    t = lc.t
    y = np.ones_like(t)
    for k in range(4):
        y[np.abs(t - (2460001.0 + 2.0 * k)) <= 0.05] -= 0.003
    lc_rec = _synthetic_lc(n=5000, flux=y)
    sec = vet.ephemeris_drift_guard(lc_rec, sibs, tmid=2460002.0, dur=0.1, depth_ppm=2900.0)
    assert sec["state"] == "failed"
    assert "0.5" in sec["note"]

    clean = vet.ephemeris_drift_guard(lc_rec, sibs, tmid=2460002.45, dur=0.1, depth_ppm=2900.0)
    assert clean["state"] == "passed"


def test_sinusoidal_variability_guard_distinguishes_flat_and_variable_hosts():
    rng = np.random.default_rng(42)
    lc_flat = _synthetic_lc(n=5000, flux=1.0 + rng.normal(0.0, 5e-4, 5000))
    assert vet.sinusoidal_variability_guard(lc_flat)["state"] == "passed"

    t = 2460000.0 + np.arange(5000) * (2.0 / 1440.0)
    var_flux = 1.0 + 0.005 * np.sin(2.0 * np.pi * (t - t[0]) / 2.3) + rng.normal(0.0, 5e-4, 5000)
    lc_var = _synthetic_lc(n=5000, flux=var_flux)
    res = vet.sinusoidal_variability_guard(lc_var)
    assert res["state"] == "failed"
    assert res["peak_power"] >= 0.20
