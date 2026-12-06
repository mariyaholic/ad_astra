import hashlib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("replay_detection_floor", ROOT / "tools" / "replay_detection_floor.py")
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


def _result(snrs, *, guarded_repeat=False):
    events = [{"label": f"E{i}", "product": "p", "depth_ppm": 1000.0 * s, "depth_err_ppm": 1000.0, "snr": s}
              for i, s in enumerate(snrs)]
    return {"discovery": {"best_event": events[0], "events": events, "discovery_forensics": {}},
            "diagnostics": {"guarded_repeat": guarded_repeat}}


def test_replay_applies_the_rule_only_to_ledger_matched_held_results(tmp_path):
    files, targets = [], {}
    cases = {"weak": (_result([2.0, 1.0]), "T2"), "strong": (_result([6.0]), "T2"),
             "repeat": (_result([2.0], guarded_repeat=True), "T2"), "done": (_result([2.0]), "closed")}
    for name, (result, tier) in cases.items():
        blob = json.dumps(result).encode()
        path = tmp_path / f"{name}.json"
        path.write_bytes(blob)
        files.append(path)
        targets[name] = {"cycle": "t2-triage-v7-b01", "result_sha256": hashlib.sha256(blob).hexdigest(),
                         "target": {"name": name, "tier": tier, "disposition": "t2_archival_ceiling"}}
    stray = tmp_path / "stray.json"
    stray.write_text("{}")
    rows = {row.get("name", "stray"): row for row in replay.replay({"targets": targets}, [*files, stray])}
    assert rows["weak"]["state"] == "closed" and rows["weak"]["peak_dip"] == {"label": "E0", "snr": 2.0}
    assert rows["strong"]["state"] == "open"
    assert rows["repeat"]["state"] == "open"
    assert rows["done"]["state"] == "not_held"
    assert rows["stray"]["state"] == "no_ledger_match"
