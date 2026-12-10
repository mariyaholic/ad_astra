import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "dr4_t2_astrometry", Path(__file__).resolve().parents[1] / "tools" / "dr4_t2_astrometry.py")
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)


def test_period_window_recovers_earth_orbit_for_a_central_13_hour_transit():
    lo, hi = mod.period_window(13.0, 1.0, 1.0, 84.0, impact_max=0.0, slack=(1.0, 1.0))
    assert lo == pytest.approx(hi)
    assert 330 < lo < 400


def test_period_window_widens_with_impact_parameter_and_slack():
    lo, hi = mod.period_window(6.0, 1.0, 1.0)
    assert lo < 12 < 300 < hi


def test_astrometric_signature_of_jupiter_seen_from_ten_parsecs():
    alpha = mod.astrometric_signature_mas(4332.6, 1.0, mod.M_JUP_SUN, 100.0)
    assert alpha == pytest.approx(0.497, rel=0.02)


def test_mass_for_signature_inverts_the_signature():
    m = mod.mass_for_signature(1000.0, 0.9, 20.0, alpha_mas=1.0)
    assert mod.astrometric_signature_mas(1000.0, 0.9, m, 20.0) == pytest.approx(1.0, rel=1e-6)
    assert mod.mass_for_signature(30.0, 1.0, 0.5, alpha_mas=1.0) is None


def _eb(phase_primary, duration, reference_bjd_tdb=2460000.0, period=2.0):
    # Gaia time: BJD(TCB) - 2455197.5; the TCB-TDB offset (~20 s) is below these tolerances.
    return {"frequency": str(1 / period), "frequency_error": "0", "reference_time": str(reference_bjd_tdb - 2455197.5),
            "derived_primary_ecl_phase": str(phase_primary), "derived_primary_ecl_phase_error": "0.001",
            "derived_primary_ecl_duration": str(duration), "derived_primary_ecl_depth": "0.1"}


def test_eclipse_window_matches_a_dip_at_the_predicted_primary():
    eb = _eb(0.25, 0.05)
    res = mod.eb_eclipse_test(2460000.0 + 0.5 + 10 * 2.0, eb, 5000.0, 1e9)
    assert res["state"] == "match"
    far = mod.eb_eclipse_test(2460000.0 + 1.5 + 10 * 2.0, eb, 5000.0, 1e9)
    assert far["state"] == "clear"


def test_broad_eclipse_cannot_single_out_a_dip():
    res = mod.eb_eclipse_test(2460000.0 + 0.5, _eb(0.25, 0.4), 5000.0, 1e9)
    assert res["state"] == "inconclusive_broad_eclipse"


def test_diluted_eclipse_too_shallow_for_the_dip():
    res = mod.eb_eclipse_test(2460000.0 + 0.5, _eb(0.25, 0.05), 50000.0, 0.01)
    assert res["state"] == "time_match_depth_too_shallow"


def test_circular_orbit_conjunctions_sit_a_quarter_cycle_from_periastron():
    period, tp = 10.0, 2460000.0
    offsets = mod.conjunction_offsets(tp + 2.5, period, tp, 0.0, 0.0)
    assert min(abs(o) for o in offsets) == pytest.approx(0.0, abs=1e-9)
    offsets = mod.conjunction_offsets(tp, period, tp, 0.0, 0.0)
    assert min(abs(o) for o in offsets) == pytest.approx(2.5, abs=1e-9)


def _assessment(**over):
    base = {"dr4_eclipsing_binaries_within_2px": [], "dr4_orbits": [], "dr4_planetary_transit": [],
            "context": {"acceleration_solutions": [], "ruwe": 1.0, "ipd_frac_multi_peak": 0.0,
                        "rv_assumed_sb2": "false", "non_linear_spectro": []},
            "dr4_source_id": "1", "dr4_identity_note": "unique probable match"}
    base.update(over)
    return base


def test_verdict_prefers_a_variability_explanation_over_no_constraint():
    a = _assessment(variability={"state": "explained", "ls_period_days": 5.0, "model_peak_to_peak_ppm": 10000.0,
                                 "event_offset_from_model_minimum_cycles": -0.02})
    assert mod.verdict(a)["class"] == "explained_by_stellar_variability"


def test_verdict_keeps_a_cleared_neighbour_binary_out_of_the_competitors():
    eb = {"source_id": "9", "is_target": False, "sep_arcsec": 36.1, "state": "inconclusive_broad_eclipse",
          "tess_fold": {"state": "clear"}}
    v = mod.verdict(_assessment(dr4_eclipsing_binaries_within_2px=[eb]))
    assert v["class"] == "no_dr4_constraint"
    assert "too shallow" in v["note"]


def test_verdict_flags_high_ruwe_as_binarity_competitor():
    a = _assessment()
    a["context"]["ruwe"] = 3.2
    assert mod.verdict(a)["class"] == "binarity_competitor"


def test_spoc_url_splits_the_tic_into_folders():
    url = mod.spoc_url("tess2019279210107-s0017-0000000283884522-0161-s_lc.fits")
    assert url.endswith("/s0017/0000/0002/8388/4522/tess2019279210107-s0017-0000000283884522-0161-s_lc.fits")
