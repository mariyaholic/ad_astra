"""Background-model checks on discovery dips (cygnus.triage_background).

The reference case is TOI-3713 sector 86: asteroid (35) Leukothea crossed the
top row of the pixel stamp during a 10,300 ppm, 2.9 h dip and raised the SPOC
background estimate by about 3 e-/s per pixel. Over 7 aperture pixels that is
21 e-/s, about 1.6% of the aperture flux. The scatter test gave SAP_BKG
z = +0.7 and passed the dip.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from cygnus import triage_background as tb

LEUKOTHEA = {"Number": "35", "Name": "Leukothea", "V": "13.7", "centerdist": "109.0 arcsec",
             "RA_rate": "-31.0 arcsec / h", "DEC_rate": "0.0 arcsec / h"}
TARGET = {"name": "TOI-3713", "ra_deg": 120.0, "dec_deg": 10.0, "tmag": 12.2}


def _flat_lc(delta_total, *, flux=1312.5, n_pixels=7, noise=0.5, seed=1):
    rng = np.random.default_rng(seed)
    t = 2460000.0 + np.arange(0, 6, 2 / 1440)
    tmid, dur = 2460003.0, 2.9 / 24
    bkg = 7 * 40.0 + rng.normal(0, noise, t.size)
    bkg[np.abs(t - tmid) <= dur / 2] += delta_total
    lc = SimpleNamespace(t=t, ok=np.ones(t.size, bool), col={"SAP_BKG": bkg},
                         aperture={"background": "aperture_sum", "flux_e_s": flux, "n_pixels": n_pixels})
    return lc, tmid, dur


def test_implied_flux_shift_matches_the_leukothea_numbers():
    # 3 e-/s per pixel over 7 pixels is 21 e-/s; on 1,312.5 e-/s of aperture flux that is 1.6%.
    assert tb.implied_flux_shift(3.0, 7, 1312.5) == pytest.approx(0.016)
    assert tb.implied_flux_shift(-3.0, 7, 1312.5) == pytest.approx(-0.016)
    with pytest.raises(ValueError):
        tb.implied_flux_shift(3.0, 7, 0.0)


def test_implied_shift_check_fails_the_leukothea_dip():
    lc, tmid, dur = _flat_lc(21.0)
    out = tb.implied_shift_check(lc, tmid, dur, 10_300)
    assert out["state"] == "failed"
    assert out["background_change_per_pixel_e_s"] == pytest.approx(3.0, abs=0.1)
    assert out["implied_shift_ppm"] == pytest.approx(16_000, rel=0.02)
    assert out["implied_over_depth"] == pytest.approx(1.55, abs=0.03)


@pytest.mark.parametrize(("delta", "state"), [(0.0, "passed"), (-21.0, "passed"), (4.5, "passed"),
                                              (6.0, "inconclusive"), (13.0, "inconclusive"), (14.5, "failed")])
def test_implied_shift_check_steps(delta, state):
    # On 2,625 e-/s a 10,300 ppm dip is 27.0 e-/s: 0.2 of it is 5.4 e-/s and 0.5 is 13.5 e-/s.
    lc, tmid, dur = _flat_lc(delta, flux=2 * 1312.5)
    assert tb.implied_shift_check(lc, tmid, dur, 10_300)["state"] == state


def test_implied_shift_check_ignores_a_change_within_its_own_noise():
    # 4 e-/s on a 2,000 ppm dip would be a 1.5x ratio, but the flank scatter is 60 e-/s per cadence.
    lc, tmid, dur = _flat_lc(4.0, noise=60.0, seed=3)
    out = tb.implied_shift_check(lc, tmid, dur, 2_000)
    assert abs(out["background_change_snr"]) < 3 and out["state"] == "passed"


def test_implied_shift_thresholds_are_configurable():
    lc, tmid, dur = _flat_lc(21.0)
    lenient = tb.BackgroundGuardRule(implied_fail_fraction=2.0, implied_inconclusive_fraction=1.8)
    assert tb.implied_shift_check(lc, tmid, dur, 10_300, lenient)["state"] == "passed"
    with pytest.raises(ValueError):
        tb.BackgroundGuardRule(implied_fail_fraction=0.2, implied_inconclusive_fraction=0.5)


def test_implied_shift_check_needs_a_stated_background_convention():
    lc, tmid, dur = _flat_lc(21.0)
    for aperture in (None, {"background": "per_pixel", "flux_e_s": 1312.5}, {"background": "aperture_sum"}):
        assert tb.implied_shift_check(SimpleNamespace(**{**vars(lc), "aperture": aperture}), tmid, dur,
                                      10_300)["state"] == "not_tested"
    assert tb.implied_shift_check(lc, tmid, dur, None)["state"] == "not_tested"
    no_pixels = SimpleNamespace(**{**vars(lc), "aperture": {**lc.aperture, "n_pixels": None}})
    out = tb.implied_shift_check(no_pixels, tmid, dur, 10_300)
    assert out["state"] == "failed" and out["background_change_per_pixel_e_s"] is None


def test_moving_object_check_flags_leukothea():
    seen = {}

    def lookup(ra, dec, bjd, *, radius_arcsec, location):
        seen.update(ra=ra, dec=dec, bjd=bjd, radius=radius_arcsec, location=location)
        return [LEUKOTHEA, {**LEUKOTHEA, "Name": "far", "centerdist": "590 arcsec", "RA_rate": "1 arcsec / h"}]

    out = tb.moving_object_check(TARGET, 2460003.0, 2.9, 10_300, lookup=lookup)
    assert out["state"] == "inconclusive"
    assert [hit["name"] for hit in out["bright_enough"]] == ["Leukothea"] and out["too_far"] == 1
    assert seen == {"ra": 120.0, "dec": 10.0, "bjd": 2460003.0, "radius": 600.0, "location": "C57"}


def test_moving_object_check_is_not_tested_on_an_outage_and_never_passes():
    def outage(*args, **kwargs):
        raise TimeoutError("ssp.imcce.fr timed out")

    out = tb.moving_object_check(TARGET, 2460003.0, 2.9, 10_300, lookup=outage)
    assert out["state"] == "not_tested" and "Not checked" in out["note"]
    # The test session's default lookup is offline too.
    assert tb.moving_object_check(TARGET, 2460003.0, 2.9, 10_300)["state"] == "not_tested"
    assert tb.moving_object_check({"name": "x"}, 2460003.0, 2.9, 10_300, lookup=lambda *a, **k: [])["state"] == "not_tested"
    off = tb.BackgroundGuardRule(moving_object_lookup=False)
    assert tb.moving_object_check(TARGET, 2460003.0, 2.9, 10_300, off, lambda *a, **k: [])["state"] == "not_tested"


def test_moving_object_check_passes_only_on_an_answered_empty_field():
    assert tb.moving_object_check(TARGET, 2460003.0, 2.9, 10_300, lookup=lambda *a, **k: [])["state"] == "passed"


@pytest.mark.parametrize(("scatter", "implied", "moving", "rose", "expected"), [
    ("passed", "failed", "not_tested", True, "failed"),
    ("passed", "passed", "inconclusive", True, "failed"),
    ("passed", "passed", "inconclusive", False, "inconclusive"),
    ("passed", "not_tested", "not_tested", False, "passed"),
    ("not_tested", "not_tested", "passed", False, "not_tested"),
    ("inconclusive", "passed", "passed", False, "inconclusive"),
])
def test_combine_background(scatter, implied, moving, rose, expected):
    hits = [LEUKOTHEA] if moving == "inconclusive" else []
    assert tb.combine_background(scatter, {"state": implied}, {"state": moving, "bright_enough": hits},
                                 rose) == expected
