"""Offline wire fixtures, producer delivery and historical replay checks."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cygnus import live_stream as live

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = Path(__file__).parent / "fixtures" / "live_stream_golden.json"
_SEED = bytes(range(32))
_HAS_CRYPTO = find_spec("cryptography") is not None
_requires_crypto = pytest.mark.skipif(not _HAS_CRYPTO, reason="live signing requires cryptography")
if _HAS_CRYPTO:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    _KEY = Ed25519PrivateKey.from_private_bytes(_SEED)
    _PUBKEY = _KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
_NOW = datetime(2026, 11, 27, 16, 45, tzinfo=timezone.utc)
_REPORTS = (
    "t2-t3-triage-2026-11-27/t2_v6_inventory.json",
    "t2-t3-triage-2026-11-27/t3_independent_checks.json",
    "t1-resolution-2026-11-27/t1_resolution.json",
    "pre-v6-resolution-2026-11-27/pre_v6_resolution.json",
    "t3-t4-disposition-2026-11-25/disposition_ledger.json",
    "t2-t3-triage-2026-11-25/t2_fleet_triage.json",
)


def _b64u(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _target():
    return {
        "slug": "toi-5633-01", "name": "TOI-5633.01", "tic": 119131709,
        "batch": "sweep-1000-v7-b01", "ra_deg": 209.753998, "dec_deg": -2.513436,
        "frame": "ICRS", "epoch": "J2015.5", "tier": "T2", "disposition": None,
        "depth_ppm": None, "depth_err_ppm": None, "event_bjd": None, "time_scale": "BJD_TDB",
        "tmag": 11.1586, "period_days": None, "loc": None,
        "source_url": "https://exofop.ipac.caltech.edu/tess/target.php?id=119131709",
    }


def _worker(stage="screen"):
    return {"lane": 0, "target": "TOI-5633.01", "stage": stage, "ra_deg": None, "dec_deg": None}


def _batch(cycle="sweep-1000-v7-b01"):
    return {"cycle": cycle, "finished_utc": "2026-11-27T16:40:00Z",
            "elapsed_s": 42.5, "counts": {"T0": 1, "T2": 1}}


def _snapshot():
    return {
        "session": "Cygnus α", "host": "Colab CPU (2 vCPU)", "processed_targets": 2,
        "target_goal": 1000, "n_batches": 1, "spoc_sectors": 105, "tier_totals": {"T0": 1, "T2": 1},
        "current_cycle": "sweep-1000-v7-b02", "workers": [_worker()],
        "recent_batches": [_batch()], "targets": [_target()],
    }


def _body(**overrides):
    return dict(dict(_snapshot(), run="v7", seq=12, utc="2026-11-27T16:45:00Z",
                     kind="heartbeat", expected_interval_s=360), **overrides)


def _wire(payload):
    return json.dumps(
        {"schema": "cygnus.live_frame/2", "kid": live.KEY_ID, "payload": payload,
         "sig": _b64u(_KEY.sign(payload.encode("utf-8")))},
        separators=(",", ":"), ensure_ascii=True,
    )


def _canonical(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _golden():
    valid = _wire(_canonical(_body()))
    tampered = json.loads(valid)
    # Change a signed bit while keeping the signature encoding canonical.
    replacement = "A" if tampered["sig"][0] != "A" else "B"
    tampered["sig"] = replacement + tampered["sig"][1:]
    return {
        "test_pubkey_spki_b64": base64.b64encode(
            _KEY.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        ).decode(),
        "test_pubkey_raw_b64u": _b64u(_PUBKEY),
        "kid": live.KEY_ID,
        "valid_envelope_json": valid,
        "tampered_sig_envelope_json": json.dumps(tampered, separators=(",", ":")),
        "expired_envelope_json": _wire(_canonical(_body(utc="2026-11-27T15:00:00Z"))),
        "bad_coords_envelope_json": _wire(_canonical(_body(targets=[dict(_target(), ra_deg=360)]))),
        "oversized_envelope_json": _wire(_canonical(_body(targets=[_target()] * 10))),
    }


@_requires_crypto
def test_golden_wire_and_pinned_key():
    golden = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert golden == _golden()
    assert live.TOPIC == "cygnus-astraea-live-v7-m98"
    assert golden["kid"] == live.KEY_ID == "cygnus-live-2026-11-27"
    pinned = serialization.load_der_public_key(base64.b64decode(live.PINNED_PUBKEY_SPKI_B64))
    assert _b64u(pinned.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)) == (
        live.PINNED_PUBKEY_RAW_B64U
    )
    assert golden["test_pubkey_raw_b64u"] != live.PINNED_PUBKEY_RAW_B64U
    assert live.MAX_ENVELOPE_BYTES == 3500

    wire = golden["valid_envelope_json"].encode()
    assert live.sign_frame(_body(), _SEED) == wire
    assert live.verify_frame(wire, _PUBKEY, now_utc=_NOW) == _body()
    assert "\\u03b1" in json.loads(wire)["payload"]
    for key in ("tampered_sig", "expired", "bad_coords", "oversized"):
        with pytest.raises(ValueError):
            live.verify_frame(golden[f"{key}_envelope_json"].encode(), _PUBKEY, now_utc=_NOW)
    assert live.verify_frame(
        golden["expired_envelope_json"].encode(), _PUBKEY, check_freshness=False,
    )["utc"] == "2026-11-27T15:00:00Z"


@_requires_crypto
@pytest.mark.parametrize("change", [
    {"schema": "cygnus.live_frame/1"}, {"kid": "unknown"},
    {"sig": "A" * 85}, {"sig": "?" * 86}, {"sig": "A" * 85 + "B"},
    {"attachment": {}}, {"actions": []}, {"payload": {}},
])
def test_envelope_rejection(change):
    wire = json.loads(_golden()["valid_envelope_json"])
    with pytest.raises((ValueError, TypeError)):
        live.verify_frame(json.dumps(dict(wire, **change)).encode(), _PUBKEY, now_utc=_NOW)


@_requires_crypto
@pytest.mark.parametrize("wire", [b"", b"\xff", b"[]", b'{"schema":1,"schema":2}'])
def test_malformed_envelope(wire):
    with pytest.raises(ValueError):
        live.verify_frame(wire, _PUBKEY)


@_requires_crypto
def test_signature_precedes_payload_json():
    wire = json.loads(_golden()["valid_envelope_json"])
    wire["payload"] = "malformed JSON"
    with pytest.raises(ValueError, match="invalid live signature"):
        live.verify_frame(json.dumps(wire).encode(), _PUBKEY)
    with pytest.raises(ValueError, match="invalid live signature"):
        live.verify_frame(live.sign_frame(_body(), _SEED), bytes(32), now_utc=_NOW)
    with pytest.raises(ValueError, match="duplicate"):
        live.verify_frame(_wire('{"seq":1,"seq":2}').encode(), _PUBKEY, check_freshness=False)


@_requires_crypto
@pytest.mark.parametrize(("offset", "valid"), [(-3601, False), (-3600, True), (120, True), (121, False)])
def test_freshness_boundaries(offset, valid):
    instant = _NOW + timedelta(seconds=offset)
    stamp = instant.strftime("%Y-%m-%dT%H:%M:%SZ")
    wire = live.sign_frame(_body(utc=stamp), _SEED, kid="test-key")
    if valid:
        assert live.verify_frame(wire, _PUBKEY, expected_kid="test-key", now_utc=_NOW)["utc"] == stamp
    else:
        with pytest.raises(ValueError, match="freshness"):
            live.verify_frame(wire, _PUBKEY, expected_kid="test-key", now_utc=_NOW)


@pytest.mark.parametrize("change", [
    {"run": ""}, {"run": "v7\n"}, {"run": "x" * 33}, {"run": "v7.test"},
    {"seq": True}, {"seq": 0}, {"seq": 1.5},
    {"utc": "2026-11-27T16:45:00+00:00"}, {"utc": "2026-11-27T16:45:00.1Z"},
    {"utc": "2026-02-30T16:45:00Z"}, {"kind": "done"}, {"kind": []},
    {"expected_interval_s": 29}, {"expected_interval_s": 1801},
    {"session": "a" * 41}, {"host": "a" * 41}, {"current_cycle": "a" * 49},
    {"processed_targets": 100001}, {"processed_targets": -1}, {"target_goal": 0},
    {"target_goal": 100001}, {"n_batches": -1}, {"n_batches": 10001},
    {"spoc_sectors": -1}, {"spoc_sectors": 501}, {"spoc_sectors": 1.5},
    {"tier_totals": {"T4": 1}}, {"tier_totals": {"T1": -1}}, {"tier_totals": {"T0": True}},
    {"workers": [_worker()] * 17}, {"recent_batches": [_batch()] * 9}, {"targets": [_target()] * 21},
    {"workers": [dict(_worker(), stage="run")]}, {"workers": [dict(_worker(), lane=True)]},
    {"workers": [dict(_worker(), ra_deg=-0.1)]}, {"workers": [dict(_worker(), dec_deg=float("nan"))]},
    {"recent_batches": [dict(_batch(), elapsed_s=-1)]},
    {"recent_batches": [dict(_batch(), elapsed_s=float("inf"))]},
    {"recent_batches": [dict(_batch(), counts={"logs": 1})]},
    {"targets": [dict(_target(), ra_deg=True)]}, {"targets": [dict(_target(), ra_deg=None)]},
    {"targets": [dict(_target(), dec_deg=90.01)]}, {"targets": [dict(_target(), dec_deg=-90.01)]},
    {"targets": [dict(_target(), frame="FK5")]}, {"targets": [dict(_target(), epoch="J2000")]},
    {"targets": [dict(_target(), time_scale="BJD_UTC")]}, {"targets": [dict(_target(), tmag=float("inf"))]},
    {"host": "worker-3.internal"}, {"host": "f11d290b2da0"}, {"session": "10.2.2.1"},
    {"current_cycle": "/content/drive/MyDrive"}, {"current_cycle": "C:\\Users\\name"},
    {"workers": [dict(_worker(), target="docs/handbacks/target")]},
    {"recent_batches": [dict(_batch(), stderr="stack trace")]},
    {"targets": [dict(_target(), filename="/tmp/secret")]},
    {"targets": [dict(_target(), source_url="https://name:pass@exofop.ipac.caltech.edu/")]},
    {"targets": [dict(_target(), source_url="https://server.internal/private")]},
    {"targets": [dict(_target(), source_url="file:///etc/passwd")]},
    {"targets": [dict(_target(), source_url=_target()["source_url"] + "&token=123")]},
    {"targets": [dict(_target(), disposition="access token data")]},
    {"session": "first line\nsecond line"}, {"logs": "anything"},
])
def test_body_rejection(change):
    with pytest.raises(ValueError):
        live.validate_frame_body(_body(**change))


@_requires_crypto
def test_body_boundaries_and_size():
    body = _body(
        run="x" * 32, seq=1, session="x" * 40, expected_interval_s=1800, spoc_sectors=0,
        workers=[_worker()] * 16, recent_batches=[_batch()] * 8,
        targets=[dict(_target(), ra_deg=0, dec_deg=-90), dict(_target(), ra_deg=359.999, dec_deg=90)] * 10,
    )
    assert live.validate_frame_body(body) == body
    with pytest.raises(ValueError, match="exceeds 3500"):
        live.sign_frame(body, _SEED)
    del body["targets"]
    assert live.validate_frame_body(body) == body
    del body["workers"]
    with pytest.raises(ValueError, match="fields"):
        live.validate_frame_body(body)


@_requires_crypto
def test_maximum_envelope_bytes():
    wire = live.sign_frame(_body(), _SEED)
    padded = wire.ljust(3500)
    assert live.verify_frame(padded, _PUBKEY, now_utc=_NOW) == _body()
    with pytest.raises(ValueError, match="exceeds 3500"):
        live.verify_frame(padded + b" ", _PUBKEY, now_utc=_NOW)


@pytest.fixture
def broadcaster(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    requests = pytest.importorskip("requests")
    clock = SimpleNamespace(now=_NOW)
    journal = tmp_path / "events.jsonl"
    post = Mock(return_value=SimpleNamespace(status_code=200, headers={}))
    monkeypatch.setattr(requests, "post", post)

    def producer(**options):
        return live.ColabLiveBroadcaster(_SEED, journal, clock=lambda: clock.now, **options)

    return producer, clock, post, journal


def _last_body(post, now):
    return live.verify_frame(post.call_args.kwargs["data"], _PUBKEY, now_utc=now)


def test_journal_before_send_and_coalescing(broadcaster):
    producer, clock, post, journal = broadcaster
    broadcast = producer()

    def deliver(url, *, data, **options):
        body = live.verify_frame(data, _PUBKEY, now_utc=clock.now)
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        assert body in rows
        assert list(rows[-1]) == ["attempt_utc"]
        assert url == f"https://ntfy.sh/{live.TOPIC}"
        assert options["allow_redirects"] is False
        return SimpleNamespace(status_code=200, headers={})

    post.side_effect = deliver
    assert broadcast.tick()
    assert _last_body(post, clock.now)["kind"] == "heartbeat"
    clock.now += timedelta(seconds=1)
    assert not broadcast.update(_snapshot())
    clock.now += timedelta(seconds=4)
    assert not broadcast.update(dict(_snapshot(), workers=[_worker("t2_vet")]))
    assert post.call_count == 1
    clock.now += timedelta(seconds=40)
    assert broadcast.tick()
    latest_delta = _last_body(post, clock.now)
    assert latest_delta["kind"] == "delta"
    assert latest_delta["workers"][0]["stage"] == "t2_vet"
    assert broadcast.update(_snapshot(), kind="batch_done")
    latest_batch = _last_body(post, clock.now)
    assert latest_batch["kind"] == "batch_done"
    assert latest_delta["seq"] < latest_batch["seq"]

    clock.now += timedelta(seconds=359)
    assert not broadcast.tick()
    clock.now += timedelta(seconds=1)
    assert broadcast.tick()
    assert _last_body(post, clock.now)["kind"] == "heartbeat"


def test_oversize_snapshots_coalesce_targets(broadcaster):
    producer, clock, post, journal = broadcaster
    assert producer().update(dict(_snapshot(), targets=[_target()] * 20), kind="batch_done")
    wire_body = _last_body(post, clock.now)
    assert 0 < len(wire_body["targets"]) < 20
    journal_body = json.loads(journal.read_text().splitlines()[0])
    assert len(journal_body["targets"]) == 20
    assert wire_body["seq"] == journal_body["seq"]


def test_budget_survives_restart(broadcaster):
    producer, clock, post, journal = broadcaster
    broadcast = producer(max_messages_per_day=2)
    assert broadcast.update(_snapshot(), kind="batch_done")
    clock.now += timedelta(seconds=1)
    assert broadcast.update(_snapshot(), kind="batch_done")
    assert not broadcast.update(_snapshot(), kind="batch_done")
    assert post.call_count == 2

    restarted = producer(max_messages_per_day=2)
    clock.now += timedelta(hours=23, minutes=59, seconds=58)
    assert not restarted.tick()
    clock.now += timedelta(seconds=1)
    assert restarted.tick()
    assert post.call_count == 3
    frames = [row for line in journal.read_text().splitlines() if "seq" in (row := json.loads(line))]
    assert [row["seq"] for row in frames] == [1, 2, 3, 4]


def test_default_daily_budget(broadcaster):
    producer, _, post, _ = broadcaster
    broadcast = producer()
    assert sum(broadcast.update(_snapshot(), kind="batch_done") for _ in range(221)) == 220
    assert post.call_count == 220


def test_429_retry_after_and_exponential_backoff(broadcaster):
    producer, clock, post, _ = broadcaster
    retry_date = format_datetime(_NOW + timedelta(seconds=20), usegmt=True)
    post.side_effect = [
        SimpleNamespace(status_code=429, headers={"Retry-After": retry_date}),
        SimpleNamespace(status_code=429, headers={"Retry-After": "5"}),
        SimpleNamespace(status_code=429, headers={"Retry-After": "garbage"}),
        SimpleNamespace(status_code=429, headers={}),
        SimpleNamespace(status_code=200, headers={}),
    ]
    assert not producer().tick()
    broadcast = producer()
    for wait in (20, 5, 240, 480):
        clock.now += timedelta(seconds=wait - 1)
        assert not broadcast.tick()
        clock.now += timedelta(seconds=1)
        broadcast.tick()
    assert post.call_count == 5
    assert _last_body(post, clock.now)["seq"] == 5
    assert _last_body(post, clock.now)["kind"] == "heartbeat"
    assert not broadcast.tick()


def test_network_failures_and_sensitive_data(broadcaster):
    from requests import Timeout

    producer, clock, post, journal = broadcaster
    broadcast = producer(max_messages_per_day=1)
    with pytest.raises(ValueError):
        broadcast.update(dict(_snapshot(), host="colo.internal"), kind="batch_done")
    assert not journal.exists()
    post.side_effect = Timeout("secret exception message")
    assert not broadcast.update(_snapshot(), kind="batch_done")
    clock.now += timedelta(seconds=61)
    assert not broadcast.tick()
    assert post.call_count == 1
    assert "secret" not in journal.read_text()


@pytest.fixture
def report_root(tmp_path):
    root = tmp_path / "checkout"
    for rel in _REPORTS:
        src = _ROOT / "reports" / rel
        dst = root / "reports" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    return root


@pytest.mark.parametrize("with_state", [False, True])
def test_export_history(report_root, tmp_path, with_state):
    if with_state:
        state = report_root / "state" / "sweep_1000_progress.json"
        state.parent.mkdir()
        batch = dict(_batch("sweep-1000-v6-b01"), counts={"T0": 14, "T1": 2, "T2": 4})
        state.write_text(json.dumps({
            "processed_targets": 99999, "tier_totals": {"T0": 99999},
            "batches": [
                dict(batch, handback="docs/handbacks/cloud-61375f3440709521", stderr_tail="/private/log"),
                dict(batch, handback="docs/handbacks/cloud-0000000000000000", cycle="sweep-1000-v6-b51"),
            ],
        }))
    out = tmp_path / "history"
    manifest = live.export_live_history(report_root, out)
    assert manifest == json.loads((out / "manifest.json").read_bytes())
    assert manifest["schema"] == "cygnus.live_history/1"
    assert manifest["default_run"] == "v6"
    v6, pre_v6 = manifest["runs"]
    assert (v6["total_targets"], v6["recorded_targets"], v6["n_batches"]) == (1011, 282, 53)
    assert v6["tier_totals"] == {"T0": 705, "T1": 31, "T2": 251, "closed": 24, "incomplete": 49}
    assert pre_v6["recorded_targets"] == 66
    for run in manifest["runs"]:
        (item,) = run["chunks"]
        raw = (out / item["path"]).read_bytes()
        assert item["sha256"] == hashlib.sha256(raw).hexdigest()
        chunk = json.loads(raw)
        assert chunk["schema"] == "cygnus.live_history_chunk/1"
        assert chunk["run"] == run["run"]
        batches, targets = chunk["batches"], chunk["targets"]
        assert len(batches) == item["n_batches"]
        assert len(targets) == item["n_targets"] == run["recorded_targets"]
        totals, indices = Counter(), []
        for batch in batches:
            totals.update(batch["counts"])
            indices.extend(batch["target_indices"])
            for index in batch["target_indices"]:
                assert targets[index]["batch"] == batch["cycle"]
        assert totals == run["tier_totals"]
        assert indices == list(range(len(targets)))
        assert len({target["slug"] for target in targets}) == len(targets)
        for target in targets:
            assert 0 <= target["ra_deg"] < 360
            assert -90 <= target["dec_deg"] <= 90
            assert live.validate_frame_body(_body(targets=[target]))
        assert b"/private/log" not in raw
        if run == v6:
            assert Counter(t["tier"] for t in targets) == {"T1": 31, "T2": 251}
            batch_cycles = {b["cycle"] for b in batches}
            assert ("sweep-1000-v6-b01" in batch_cycles) == with_state
            assert "sweep-1000-v6-b51" not in batch_cycles
            if with_state:
                assert batches[0]["elapsed_s"] == 42.5
                assert batches[0]["counts"] == {"T0": 14, "T1": 2, "T2": 4}
        else:
            assert Counter(t["disposition"] for t in targets if t["tier"] == "T3") == {
                "archival_ceiling": 9, "reject": 11,
            }

    rebuilt = tmp_path / "rebuilt"
    assert live.export_live_history(report_root, rebuilt) == manifest
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {
        p.name: p.read_bytes() for p in rebuilt.iterdir()
    }


def test_history_rejects_nonphysical_coordinates(report_root, tmp_path):
    inventory = report_root / "reports" / _REPORTS[0]
    report = json.loads(inventory.read_bytes())
    report["targets"][0]["dec_deg"] = -90.01
    inventory.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="coordinates"):
        live.export_live_history(report_root, tmp_path / "history")


def test_complete_progress_retains_all_verified_cycles(report_root, tmp_path):
    out = tmp_path / "history"
    live.export_live_history(report_root, out)
    chunk = json.loads((out / "v6-001.json").read_bytes())
    observations = []
    for index, row in enumerate(chunk["batches"], start=1):
        handback = "docs/handbacks/" + row["cycle"] if row["target_indices"] else None
        observations.append(dict(
            _batch(f"sweep-1000-v6-b{index:02d}"), handback=handback, counts=row["counts"],
        ))
    observations.append(dict(_batch("sweep-1000-v6-b53"), counts={}))
    state = report_root / "state" / "sweep_1000_progress.json"
    state.parent.mkdir()
    state.write_text(json.dumps({"batches": observations}))

    manifest = live.export_live_history(report_root, out)
    chunk = json.loads((out / "v6-001.json").read_bytes())
    assert manifest["runs"][0]["chunks"][0]["n_batches"] == 53
    assert [row["cycle"] for row in chunk["batches"]] == [row["cycle"] for row in observations]
