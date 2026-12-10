import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("dr4_twice_seen", Path(__file__).resolve().parents[1] / "tools/dr4_twice_seen.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _ev(label, mid, depth=1000.0, dur=4.0, snr=10.0, closure=None):
    return {"label": label, "mid_bjd": mid, "depth_ppm": depth, "duration_h": dur, "snr": snr, "closure": closure}


def test_pair_needs_two_matching_open_dips_at_snr_four():
    assert mod.twice_seen_pair([_ev("E1", 100.0), _ev("E2", 110.0, snr=3.9)]) is None
    assert mod.twice_seen_pair([_ev("E1", 100.0), _ev("E2", 110.0, depth=2500.0)]) is None
    assert mod.twice_seen_pair([_ev("E1", 100.0), _ev("E2", 110.0, closure="closed_known_ephemeris")]) is None
    assert mod.twice_seen_pair([_ev("E1", 100.0), _ev("E2", 100.2)]) is None
    a, b = mod.twice_seen_pair([_ev("E1", 100.0), _ev("E2", 110.0, snr=12.0), _ev("E3", 120.0, snr=30.0)])
    assert {a["label"], b["label"]} == {"E2", "E3"}


def test_commensurate_tolerance_is_half_duration_plus_period_error():
    hit = mod.commensurate(8.469, 2.0937563, 0, 6.38 / 24)
    assert hit["k"] == 4 and hit["match"]
    assert not mod.commensurate(3.434, 3.1474843, 0, 7.91 / 24)["match"]
    assert mod.commensurate(1.0, 0, 0, 0.1) is None


def test_ephemeris_offset_places_event_on_sibling_transit():
    toi = {"period_days": 28.650340688357, "t0_bjd": 2459483.003266, "duration_h": 4.48,
           "epoch_err_days": 0.0016, "period_err_days": 0.00011}
    hit = mod.ephemeris_offset({"label": "SC35", "mid_bjd": 2460256.6034, "duration_h": 2.23}, toi)
    assert hit["n"] == 27 and hit["match"] and abs(hit["offset_h"]) < 1.2
    miss = mod.ephemeris_offset({"label": "X", "mid_bjd": 2460256.6034 + 0.5, "duration_h": 2.23}, toi)
    assert not miss["match"]
