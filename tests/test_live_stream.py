"""Offline wire fixtures, producer delivery and historical replay checks."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Event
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


def _event(**overrides):
    return {**_worker(), "slug": "toi-5633-01", "tic": 119131709, "cycle": "sweep-1000-v7-b02",
            "updated_utc": "2026-11-27T16:45:00Z", **overrides}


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


def test_cycle_ids_share_the_frame_target_batch_and_event_contract():
    event = dict(_worker(), slug="toi-5633-01", tic=119131709, updated_utc=live._utc_text(_NOW))
    valid_cycles = {"sweep-1000-v7-b105", "t2-triage-v7-b01", "cycle_1"}
    for cycle in (*sorted(valid_cycles), "cycle.1", "cycle 1", "cycle-1\n", "x" * 49):
        for fields in (
            {"current_cycle": cycle}, {"recent_events": [dict(event, cycle=cycle)]},
            {"recent_batches": [_batch(cycle)]}, {"targets": [dict(_target(), batch=cycle)]},
        ):
            if cycle in valid_cycles:
                live.validate_frame_body(_body(**fields), schema=live._SSE_SCHEMA)
            else:
                with pytest.raises(ValueError):
                    live.validate_frame_body(_body(**fields), schema=live._SSE_SCHEMA)
    live.validate_frame_body(_body(current_cycle=""))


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


def test_broadcast_journal_compaction_preserves_budget_retry_and_sequence(broadcaster, monkeypatch):
    producer, clock, post, journal = broadcaster
    monkeypatch.setattr(live, "_MAX_JOURNAL_BYTES", 4096)
    broadcast = producer(max_messages_per_day=2)
    assert broadcast.tick()
    clock.now += timedelta(seconds=1)
    post.return_value = SimpleNamespace(status_code=429, headers={"Retry-After": "60"})
    assert not broadcast.update(_snapshot(), kind="batch_done")
    for _ in range(30):
        assert not broadcast.update(_snapshot())
    assert journal.stat().st_size < 4096
    before = broadcast._seq
    restarted = producer(max_messages_per_day=2)
    assert restarted._seq == before
    assert restarted._retry_at == clock.now + timedelta(seconds=60)
    assert not restarted.tick()
    clock.now += timedelta(seconds=61)
    assert not restarted.tick()
    assert post.call_count == 2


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


@_requires_crypto
def test_v3_signed_worker_events_and_interval_bounds():
    version = "cygnus.live_frame/3"
    body = _body(expected_interval_s=2, recent_events=[_event()])
    wire = live.sign_frame(body, _SEED, schema=version)
    assert json.loads(wire)["schema"] == version
    assert live.verify_frame(wire, _PUBKEY, now_utc=_NOW) == body
    with pytest.raises(ValueError):
        live.sign_frame(body, _SEED)
    for change in ({"expected_interval_s": 1}, {"expected_interval_s": 1801},
                   {"recent_events": [_event()] * 17}, {"recent_events": [_event(path="/private")]},
                   {"recent_events": [_event(stage="invalid")]}):
        with pytest.raises(ValueError):
            live.validate_frame_body({**body, **change}, schema=version)
    assert live.validate_frame_body(_body(expected_interval_s=1800), schema=version)


def test_worker_snapshot_merges_progress_and_transitions(tmp_path, monkeypatch):
    from cygnus import cloud

    progress = tmp_path / "sweep_1000_progress.json"
    progress.write_text(json.dumps({"target_goal": 700, "batches": [_batch()]}))
    worker_path = tmp_path / "custom-workers.json"
    monkeypatch.setenv("CYGNUS_LIVE_WORKERS_PATH", str(worker_path))
    now = datetime.now(timezone.utc)
    row = {"name": "TOI-5633.01", "tic": "119131709", "ra_deg": "18.2", "dec_deg": "-31.5"}
    active_cycle = "sweep-1000-v7-b02"
    cloud._emit_worker_event(tmp_path, 0, active_cycle, "fetch", slug="toi-5633-01", row=row)
    cloud._emit_worker_event(tmp_path, 0, active_cycle, "screen", slug="toi-5633-01", row=row)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda lane: cloud._emit_worker_event(
            tmp_path, lane, active_cycle, "null", slug=f"toi-{lane}", row=row), range(1, 6)))

    state = json.loads(worker_path.read_text())
    state["workers"] += [
        _event(lane=6, updated_utc=live._utc_text(now - timedelta(seconds=1801))),
        _event(lane=7, cycle="sweep-1000-v6-b02", updated_utc=live._utc_text(now)),
        _event(lane=8, target="secret.example", updated_utc=live._utc_text(now)),
    ]
    worker_path.write_text(json.dumps(state))
    snapshot = live._progress_snapshot(progress, "v7", host="Cloud CPU (1 vCPU)", include_events=True)
    assert snapshot["current_cycle"] == active_cycle
    assert snapshot["host"] == "Cloud CPU (1 vCPU)"
    assert snapshot["target_goal"] == 700
    assert snapshot["processed_targets"] == 2
    assert [w["lane"] for w in snapshot["workers"]] == list(range(6))
    assert snapshot["workers"][0] == dict(_worker(), ra_deg=18.2, dec_deg=-31.5)
    assert [e["stage"] for e in snapshot["recent_events"][:2]] == ["fetch", "screen"]

    cloud._emit_worker_event(tmp_path, 0, active_cycle, None, slug="toi-5633-01")
    snapshot = live._progress_snapshot(progress, "v7", worker_path)
    assert [w["lane"] for w in snapshot["workers"]] == list(range(1, 6))
    assert "recent_events" not in snapshot
    monkeypatch.setenv("CYGNUS_LIVE_WORKERS_PATH", str(progress / "invalid.json"))
    cloud._emit_worker_event(tmp_path, 0, active_cycle, "deliver")


def test_sse_ring_resume_drops_evicted_backlog():
    ring = live._SSERing(3)
    assert ring.next_after(None, timeout=0) is None
    for seq in range(1, 5):
        ring.publish(f"v7:{seq}", live._sse_frame("v7", seq, b'{"signed":true}'))
    head = ("v7:4", b'id: v7:4\ndata: {"signed":true}\n\n')
    assert ring.next_after(None, timeout=0) == head
    assert ring.next_after("v7:3", timeout=0) == head
    assert ring.next_after("v7:2", timeout=0)[0] == "v7:3"
    assert ring.next_after("v7:1", timeout=0) == head
    assert ring.next_after("previous-run:3", timeout=0) == head
    assert ring.next_after("v7:4", timeout=0) is None


@_requires_crypto
def test_sse_producer_coalesces_deltas_and_signs_heartbeats():
    ring = live._SSERing()
    producer = live._SSEProducer(_SEED, "v7", 2, ring)
    assert producer.poll(_snapshot(), _NOW, 0) == "heartbeat"
    first_id, _ = ring.next_after(None, timeout=0)
    changed = dict(_snapshot(), workers=[_worker("null")], recent_events=[_event(stage="null")])
    assert producer.poll(changed, _NOW, 0.5) is None
    assert producer.poll(changed, _NOW + timedelta(seconds=1), 1) == "delta"
    second_id, raw = ring.next_after(first_id, timeout=0)
    body = live.verify_frame(raw.splitlines()[1].removeprefix(b"data: "), _PUBKEY, now_utc=_NOW)
    assert second_id == f'{body["run"]}:{body["seq"]}'
    assert body["workers"][0]["stage"] == "null"
    assert body["recent_events"] == [_event(stage="null")]
    assert body["expected_interval_s"] == 2
    assert producer.poll(changed, _NOW + timedelta(seconds=2), 2) == "heartbeat"
    changed["n_batches"] += 1
    assert producer.poll(changed, _NOW + timedelta(seconds=3), 3) == "batch_done"


@_requires_crypto
def test_fit_envelope_trims_recent_events_before_recent_batches():
    events = [
        _event(stage="screen", updated_utc=live._utc_text(_NOW + timedelta(seconds=i)))
        for i in range(16)
    ]
    batches = [
        _batch(f"sweep-1000-v7-b{i:02d}") for i in range(1, 5)
    ]
    body = _body(expected_interval_s=2, recent_batches=batches, recent_events=events, targets=[])
    wire = live._fit_envelope(body, _KEY, live._SSE_SCHEMA)
    assert len(wire) <= live.MAX_ENVELOPE_BYTES
    verified = live.verify_frame(wire, _PUBKEY, now_utc=_NOW)
    assert verified["recent_batches"] == batches
    assert len(verified["recent_events"]) < len(events)


@pytest.mark.parametrize("origin", [
    "https://cygnus-sky.pages.dev",
    "https://mariyaholic-group.gitlab.io",
    "https://cygnus-sky.pages.dev.example",
])
def test_sse_handler_headers_health_and_resume_without_socket(origin):
    ring = live._SSERing()
    for seq in range(1, 4):
        ring.publish(f"v7:{seq}", live._sse_frame("v7", seq, b"{}"))
    handler = object.__new__(live._SSEHandler)
    stopped = Event()
    handler.server = SimpleNamespace(ring=ring, stopped=stopped, slots=BoundedSemaphore(1),
                                     allowed_origins=live._SSE_ORIGINS)
    handler.path = "/events?since=v7%3A2"
    handler.headers = {"Origin": origin, "Last-Event-ID": "v7:1"}
    handler.wfile = BytesIO()
    handler.wfile.flush = stopped.set
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler.end_headers = Mock()
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    assert handler.wfile.getvalue() == b"id: v7:2\ndata: {}\n\n"
    headers = dict(call.args for call in handler.send_header.call_args_list)
    assert headers["Content-Type"] == "text/event-stream"
    assert headers["Cache-Control"] == "no-cache, no-transform"
    assert headers["X-Accel-Buffering"] == "no"
    assert headers["Vary"] == "Origin"
    assert headers.get("Access-Control-Allow-Origin") == (origin if origin in live._SSE_ORIGINS else None)

    handler.path = "/healthz"
    handler.wfile = BytesIO()
    handler.send_response.reset_mock()
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    assert json.loads(handler.wfile.getvalue()) == {"status": "ok"}


def _targets_handler(server, origin=None):
    handler = object.__new__(live._SSEHandler)
    handler.server = server
    handler.path = "/targets?run=v6"
    handler.headers = {"Origin": origin} if origin is not None else {}
    handler.wfile = BytesIO()
    handler.send_error = Mock()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler.end_headers = Mock()
    return handler


def _get_targets(progress_file, *, origin=None, extra_progress_paths=(), ingest_dir=None):
    handler = _targets_handler(SimpleNamespace(
        allowed_origins=live._SSE_ORIGINS, run_name="v7", progress_file=progress_file,
        extra_progress_paths=extra_progress_paths, ingest_dir=ingest_dir, slots=BoundedSemaphore(1),
    ), origin)
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    headers = dict(call.args for call in handler.send_header.call_args_list)
    return handler.wfile.getvalue(), headers


@pytest.mark.parametrize("origin, allowed", [
    ("https://cygnus-sky.pages.dev", True),
    ("https://mariyaholic.github.io", True),
    ("https://mariyaholic-group.gitlab.io", True),
    ("https://mariyaholic-group.gitlab.io.example", False),
    (None, False),
])
def test_sse_targets_cors_and_empty_catalog(tmp_path, origin, allowed):
    body, headers = _get_targets(tmp_path / "missing.json", origin=origin)
    catalog = json.loads(body)
    live._utc(catalog.pop("utc"))
    assert catalog == {
        "schema": "cygnus.live_targets/1", "run": "v7", "n_batches": 0, "batches": [], "targets": [],
        "flows": {"t1_to_t0": 0, "t1_to_t2": 0, "t1_to_t3": 0, "t1_to_closed": 0,
                  "t2_to_t3": 0, "t2_to_closed": 0, "t2_held": 0, "dispositions": {}},
    }
    assert body == live._json(json.loads(body)).encode()
    assert headers == {
        "Content-Type": "application/json", "Content-Length": str(len(body)),
        "Vary": "Origin", "Cache-Control": "no-cache",
        **({"Access-Control-Allow-Origin": origin} if allowed else {}),
    }


def test_sse_targets_merges_all_public_batches_and_targets(tmp_path):
    def row(number, minute):
        cycle = f"sweep-1000-v7-b{number:02d}"
        return dict(
            _batch(cycle), finished_utc=live._utc_text(_NOW + timedelta(minutes=minute)), exit_code=0,
            handback="/private/handback", stderr_tail="private-trace", targets=[
                dict(_target(), batch=cycle, tic=number * 10, source_url=None),
                dict(_target(), batch=cycle, slug=f"toi-{number}-01", tic=number * 10 + 1, source_url=None),
            ],
        )

    cloud = [row(i, i) for i in range(1, 16)]
    older_target = cloud[0]["targets"][0]
    cloud[0]["targets"].extend([
        dict(older_target, slug="extra-field", tic=901, log="/private/target"),
        dict(older_target, slug="private-url", tic=902, source_url="https://example.test/private?token=secret"),
        dict(older_target, slug="invalid-position", tic=903, dec_deg=91),
        dict(older_target, slug="wrong-batch", tic=904, batch="sweep-1000-v6-b01"),
        None,
    ])
    colab = [row(101, 2), row(102, 3)]
    updated_target = dict(cloud[1]["targets"][0], depth_ppm=450)
    updated_batch = dict(cloud[1], targets=[updated_target], elapsed_s=82.5)
    extra = [row(103, 4), updated_batch, dict(row(104, 5), exit_code=1)]
    second_peer = [row(201, 5), dict(row(202, 6), counts={"private-token": 1})]
    invalid = [None, {}, dict(row(2, 100), counts={"invalid": 1}),
               dict(row(250, 100), cycle="sweep-1000-v6-b250")]
    ingest_dir = tmp_path / "peers"
    ingest_dir.mkdir()
    progress_file = tmp_path / "cloud.json"
    extra_file = tmp_path / "extra.json"
    for path, rows in (
        (progress_file, [*reversed(cloud), *invalid]),
        (extra_file, extra),
        (ingest_dir / "colab.progress.json", colab),
        (ingest_dir / "other.progress.json", second_peer),
        (ingest_dir / "ignored.workers.json", [row(999, 100)]),
    ):
        path.write_text(json.dumps({"batches": rows, "token": "private-token"}), encoding="utf-8")
    (ingest_dir / "unreadable.progress.json").write_text("{", encoding="utf-8")

    body, _ = _get_targets(progress_file, extra_progress_paths=[extra_file], ingest_dir=ingest_dir)
    catalog = json.loads(body)
    ordered = [cloud[0], updated_batch, colab[0], cloud[2], colab[1],
               cloud[3], extra[0], cloud[4], second_peer[0], *cloud[5:]]
    assert catalog["n_batches"] == len(ordered) == 19
    assert catalog["batches"] == [
        {field: entry[field] for field in ("cycle", "finished_utc", "elapsed_s", "counts")}
        for entry in ordered
    ]
    expected_targets = [*cloud[0]["targets"][:2], updated_target, cloud[1]["targets"][1]]
    expected_targets.extend(target for entry in ordered[2:] for target in entry["targets"])
    assert catalog["targets"] == expected_targets
    assert len(catalog["targets"]) == 38
    assert len(body) > live.MAX_ENVELOPE_BYTES
    for private in (b"/private", b"private-trace", b"private-token", b"token=secret"):
        assert private not in body

    snapshot = live._progress_snapshot(progress_file, "v7", extra_progress_paths=[extra_file], ingest_dir=ingest_dir)
    assert snapshot["n_batches"] == catalog["n_batches"]
    assert snapshot["recent_batches"] == catalog["batches"][-8:]
    assert snapshot["targets"] == catalog["targets"][-16:]


def test_peer_progress_keeps_batches_omitted_by_trimmed_pushes(tmp_path):
    ingest_dir = tmp_path / "peers"
    cycles = [f"sweep-1000-v7-b{i}" for i in (101, 102, 103)]
    first, second, third = (
        dict(_batch(cycle), targets=[dict(_target(), batch=cycle, tic=tic, source_url=None)])
        for tic, cycle in enumerate(cycles, 101)
    )
    updated = dict(second, finished_utc=live._utc_text(_NOW + timedelta(minutes=1)), elapsed_s=99,
                   targets=[dict(second["targets"][0], depth_ppm=450)])

    def push(*rows):
        peer, progress, workers = live._sanitize_peer_payload({
            "peer": "colab-shard1", "progress": {"batches": list(rows)},
        }, "v7")
        live._write_peer_snapshot(ingest_dir, peer, progress, workers)

    push(first, second)
    push(updated, third)
    push(second)
    body, _ = _get_targets(tmp_path / "cloud.json", ingest_dir=ingest_dir)
    catalog = json.loads(body)
    assert catalog["n_batches"] == 3
    by_cycle = {batch["cycle"]: batch for batch in catalog["batches"]}
    assert by_cycle.keys() == set(cycles)
    assert by_cycle[cycles[1]]["finished_utc"] == updated["finished_utc"]
    assert by_cycle[cycles[1]]["elapsed_s"] == 99
    assert {target["batch"]: target for target in catalog["targets"]} == {
        row["cycle"]: row["targets"][0] for row in (first, updated, third)
    }


def test_sse_targets_falls_back_to_local_handbacks(tmp_path):
    handback = "docs/handbacks/cloud-0123456789abcdef"
    capsule = tmp_path / handback
    capsule.mkdir(parents=True)
    expected = dict(_target(), depth_ppm=950, period_days=4.2, event_bjd=2459000.5)
    meta = {field: expected[field] for field in ("name", "ra_deg", "dec_deg", "tmag", "period_days", "depth_ppm")}
    meta.update(tic=f"TIC {expected['tic']}", t0_bjd=expected["event_bjd"], local_path="/private/product")
    status = {"status": "completed", "earned": expected["tier"]}
    (capsule / "HANDBACK.json").write_text(json.dumps({"targets": {
        expected["slug"]: status, "bad-name": status, "bad-coords": status,
        "incomplete": {**status, "status": "incomplete"},
    }}))
    (capsule / "LINEAGE.json").write_text(json.dumps({"targets": {
        expected["slug"]: meta, "bad-name": dict(meta, name="/private/name"),
        "bad-coords": dict(meta, ra_deg=360), "incomplete": meta,
    }}))
    purged = "docs/handbacks/cloud-1111111111111111"
    missing_lineage = "docs/handbacks/cloud-2222222222222222"
    (tmp_path / missing_lineage).mkdir()
    shutil.copyfile(capsule / "HANDBACK.json", tmp_path / missing_lineage / "HANDBACK.json")
    progress_file = tmp_path / "state/progress.json"
    progress_file.parent.mkdir()
    progress_file.write_text(json.dumps({"batches": [
        dict(_batch(), handback=handback),
        dict(_batch("sweep-1000-v7-b02"), handback=purged),
        dict(_batch("sweep-1000-v7-b03"), handback=missing_lineage),
        dict(_batch("sweep-1000-v7-b04"), handback=f"docs/../{handback}"),
        dict(_batch("sweep-1000-v7-b05"), handback=handback, targets=[]),
    ]}))

    body, _ = _get_targets(progress_file)
    catalog = json.loads(body)
    assert catalog["n_batches"] == 5
    assert catalog["targets"] == [expected]
    assert b"docs/handbacks" not in body and b"/private" not in body


@_requires_crypto
def test_serve_caches_targets_until_next_sample_and_uses_slots(tmp_path, monkeypatch):
    progress_file = tmp_path / "progress.json"
    server = SimpleNamespace()
    monkeypatch.setattr(live, "ThreadingHTTPServer", lambda *_: nullcontext(server))
    monkeypatch.setattr(live, "Thread", Mock())
    read_progress = Mock(wraps=live._merged_progress)
    serialize = Mock(wraps=live._json)
    monkeypatch.setattr(live, "_merged_progress", read_progress)
    monkeypatch.setattr(live, "_json", serialize)

    def serve_forever():
        assert read_progress.call_count == 1
        before = server.cached_targets_json
        assert json.loads(before)["n_batches"] == 0
        progress_file.write_text(json.dumps({"batches": [_batch()]}))
        server.slots = BoundedSemaphore(1)
        serialized = serialize.call_count
        handler = _targets_handler(server)
        handler.do_GET()
        assert handler.wfile.getvalue() == before
        assert serialize.call_count == serialized
        assert read_progress.call_count == 1

        server.sample_now()
        assert read_progress.call_count == 2
        after = server.cached_targets_json
        assert json.loads(after)["batches"] == [_batch()]
        with server.slots:
            busy = _targets_handler(server)
            busy.do_GET()
            busy.send_error.assert_called_once_with(503)
            assert busy.wfile.getvalue() == b""
        handler = _targets_handler(server)
        handler.do_GET()
        assert handler.wfile.getvalue() == after
        assert read_progress.call_count == 2

    server.serve_forever = serve_forever
    args = SimpleNamespace(
        run="v7", interval=2, host="Cloud CPU (1 vCPU)", ingest_token_file=None, ingest_dir=None,
        progress_file=progress_file, live_workers_file=None, extra_progress_file=[], extra_workers_file=[],
        bind="127.0.0.1", port=8765, allow_origin=[],
    )
    assert live._serve(args, _SEED) == 0


@pytest.mark.parametrize("exit_code,spool,location,purged", [
    (0, False, "handbacks/cloud-0123456789abcdef", True),
    (0, True, "handbacks/cloud-0123456789abcdef", False),
    (75, False, "handbacks/cloud-0123456789abcdef", False),
    (0, False, None, False),
])
def test_sweep_purges_only_successful_direct_drive_handbacks(tmp_path, monkeypatch, exit_code, spool, location, purged):
    from tools import run_sweep_1000 as sweep

    monkeypatch.setattr(sweep, "ROOT", tmp_path)
    monkeypatch.setattr(sweep, "PROGRESS_PATH", tmp_path / "state/sweep_1000_progress.json")
    monkeypatch.setattr(sweep.time, "sleep", lambda _: None)
    capsule = "cloud-0123456789abcdef"
    cycle = "sweep-1000-v7-b01"
    capsule_paths = [tmp_path / prefix / f"{suffix}{capsule}"
                     for prefix, suffix in (("docs/handbacks", ""), ("reports", "handback-"))]
    cycle_paths = [tmp_path / prefix / f"{suffix}{cycle}"
                   for prefix, suffix in (("docs/handbacks", ""), ("reports", "handback-"))]
    for path in capsule_paths + cycle_paths:
        path.mkdir(parents=True)
    launch = Mock(return_value=SimpleNamespace(returncode=exit_code, stderr="", stdout=json.dumps({
        "cycle": cycle, "counts": {"T2": 1}, "handback": f"docs/handbacks/{capsule}",
        "delivery": {"mode": "drive", "location": location},
    })))
    monkeypatch.setattr(sweep.subprocess, "run", launch)
    worker_path = tmp_path / "workers.json"
    args = ["--prefix", "sweep-1000-v7-b", "--max-batches", "1", "--purge-handbacks",
            "--live-workers-file", str(worker_path)]
    assert sweep.main(args + (["--spool-deliver"] if spool else [])) == 0
    assert all(path.is_dir() != purged for path in capsule_paths)
    assert all(path.is_dir() for path in cycle_paths)
    assert launch.call_args.kwargs["env"]["CYGNUS_LIVE_WORKERS_PATH"] == str(worker_path)
    assert launch.call_args.kwargs["env"]["CYGNUS_LIVE_CYCLE"] == cycle
    assert json.loads(sweep.PROGRESS_PATH.read_text())["batches"][0]["exit_code"] == exit_code


def test_sweep_reports_real_delivery_even_when_delivery_fails(tmp_path, monkeypatch):
    from cygnus import tier
    from tools import run_sweep_1000 as sweep

    workers = tmp_path / "state/live_workers.json"
    cycle = "sweep-1000-v7-b01"
    monkeypatch.setenv("CYGNUS_LIVE_CYCLE", cycle)
    monkeypatch.setenv("CYGNUS_LIVE_WORKERS_PATH", str(workers))

    def deliver(root, capsule, *, mode):
        state = json.loads(workers.read_text())
        (lane,) = state["workers"]
        assert lane["lane"] == 0 and lane["stage"] == "deliver" and lane["cycle"] == cycle
        raise OSError("delivery failed")

    monkeypatch.setattr(tier, "deliver_handback", deliver)
    monkeypatch.setattr(tier, "main", lambda _: tier.deliver_handback(tmp_path, tmp_path / "capsule", mode="drive"))
    with pytest.raises(OSError, match="delivery failed"):
        sweep._run_batch([])
    state = json.loads(workers.read_text())
    assert state["workers"] == []
    assert [event["stage"] for event in state["recent_events"]] == ["deliver"]


@_requires_crypto
def test_progress_snapshot_merges_runtimes_streams_targets_and_keeps_newest_in_envelope(tmp_path):
    p1 = tmp_path / "cloud_progress.json"
    p2 = tmp_path / "colab_progress.json"
    t1 = dict(_target(), slug="toi-100-01", name="TOI-100.01", tic=1001, batch="sweep-1000-v7-b01",
              source_url="https://exofop.ipac.caltech.edu/tess/target.php?id=1001")
    t2 = dict(_target(), slug="toi-200-01", name="TOI-200.01", tic=2002, batch="sweep-1000-v7-b101",
              source_url="https://exofop.ipac.caltech.edu/tess/target.php?id=2002")
    p1.write_text(json.dumps({
        "target_goal": 1000,
        "batches": [{
            "cycle": "sweep-1000-v7-b01", "finished_utc": "2026-11-28T12:00:00Z",
            "elapsed_s": 120.0, "exit_code": 0, "counts": {"T0": 4, "T2": 1}, "targets": [t1],
        }],
    }))
    p2.write_text(json.dumps({
        "target_goal": 1000,
        "batches": [{
            "cycle": "sweep-1000-v7-b101", "finished_utc": "2026-11-28T12:05:00Z",
            "elapsed_s": 90.0, "exit_code": 0, "counts": {"T0": 3, "T2": 2}, "targets": [t2],
        }],
    }))
    snap = live._progress_snapshot(p1, "v7", extra_progress_paths=[p2])
    assert snap["n_batches"] == 2
    assert snap["processed_targets"] == 10
    assert snap["tier_totals"] == {"T0": 7, "T2": 3}
    assert [b["cycle"] for b in snap["recent_batches"]] == ["sweep-1000-v7-b01", "sweep-1000-v7-b101"]
    assert [t["slug"] for t in snap["targets"]] == ["toi-100-01", "toi-200-01"]

    many_targets = [
        dict(_target(), slug=f"toi-{i}-01", name=f"TOI-{i}.01", tic=1000 + i,
             batch="sweep-1000-v7-b101", source_url=f"https://exofop.ipac.caltech.edu/tess/target.php?id={1000 + i}")
        for i in range(12)
    ]
    events = [_event(stage="screen", updated_utc=live._utc_text(_NOW + timedelta(seconds=i))) for i in range(10)]
    body = _body(expected_interval_s=2, recent_batches=snap["recent_batches"], targets=many_targets, recent_events=events)
    wire = live._fit_envelope(body, _KEY, live._SSE_SCHEMA)
    assert len(wire) <= live.MAX_ENVELOPE_BYTES
    verified = live.verify_frame(wire, _PUBKEY, now_utc=_NOW)
    assert verified["recent_batches"] == snap["recent_batches"]
    assert verified["targets"]
    assert verified["targets"][-1]["slug"] == "toi-11-01"


def test_partially_completed_recovery_progress_requires_handback_and_completed_counts(tmp_path):
    progress = tmp_path / "progress.json"
    partial = dict(_batch("t1-recovery-v7-b01"), exit_code=75, counts={"T2": 1, "incomplete": 2},
                   handback="docs/handbacks/cloud-0123456789abcdef")
    progress.write_text(json.dumps({"batches": [
        dict(_batch(), exit_code=0, counts={"T1": 2}),
        partial,
        dict(partial, cycle="t1-recovery-v7-b02", handback=None),
        dict(partial, cycle="t1-recovery-v7-b03", counts={}),
        dict(partial, cycle="t1-recovery-v7-b04", counts={"incomplete": 2}),
        dict(partial, cycle="t1-recovery-v7-b05", counts={"T2": 0, "incomplete": 2}),
        dict(partial, cycle="t1-recovery-v7-b06", counts={"T2": "invalid"}),
        dict(partial, cycle="t1-recovery-v7-b07", exit_code=1),
    ]}))

    snap = live._progress_snapshot(progress, "v7")
    assert snap["n_batches"] == 2
    assert [batch["cycle"] for batch in snap["recent_batches"]] == [_batch()["cycle"], partial["cycle"]]
    assert snap["recent_batches"][-1]["counts"] == partial["counts"]
    assert snap["processed_targets"] == 2
    assert snap["tier_totals"] == {"T1": 1, "T2": 1}


def test_recovery_progress_keeps_all_batches_and_applies_latest_tier_per_tic(tmp_path):
    progress = tmp_path / "sweep_1000_progress.json"
    recovery = tmp_path / "t1_recovery_progress.json"
    sweep = _batch()
    progress.write_text(json.dumps({"batches": [
        dict(sweep, counts={"T0": 4, "T1": 3, "incomplete": 1}, targets=[dict(_target(), tier="T1")]),
        dict(sweep, cycle="sweep-1000-v7-b02", counts={"T1": 2}),
    ]}))
    first = "t1-recovery-v7-b01"
    second = "t1-recovery-v7-b02"
    target_a = dict(_target(), batch=first)
    target_b = dict(target_a, slug="toi-5634-01", name="TOI-5634.01", tic=2, source_url=None)
    target_c = dict(target_a, slug="toi-5635-01", name="TOI-5635.01", tic=3, source_url=None)
    first_row = dict(_batch(first), counts={"T2": 3}, targets=[target_a, target_b, target_c])
    second_row = dict(
        _batch(second), finished_utc="2026-11-27T16:41:00Z", counts={"T0": 1, "T1": 1, "incomplete": 1},
        targets=[dict(target_a, batch=second, tier="T0"), dict(target_c, batch=second, tier="T1")],
    )
    recovery.write_text(json.dumps({"batches": [
        second_row, first_row,
        _batch("t1-recovery-v6-b01"), _batch("t1-recovery-v7-01"),
        _batch(f"t1-recovery-{'x' * 33}-b01"), dict(_batch("t1-recovery-v7-b03"), exit_code=1),
    ]}))

    paths = [recovery]
    snap = live._progress_snapshot(progress, "v7", extra_progress_paths=paths)
    assert snap["n_batches"] == 4
    assert [batch["cycle"] for batch in snap["recent_batches"]] == [sweep["cycle"], "sweep-1000-v7-b02", first, second]
    assert snap["processed_targets"] == 9
    assert snap["tier_totals"] == {"T0": 5, "T1": 3, "T2": 1, "incomplete": 1}
    payload, _ = _get_targets(progress, extra_progress_paths=paths)
    catalog = json.loads(payload)
    assert catalog["n_batches"] == 4
    assert catalog["batches"] == snap["recent_batches"]
    assert [(row["batch"], row["tier"]) for row in snap["targets"] if row["slug"] == target_a["slug"]] == [
        (sweep["cycle"], "T1"), (first, "T2"), (second, "T0"),
    ]
    canonical = {row["tic"]: row for row in catalog["targets"]}
    assert len(catalog["targets"]) == len(canonical) == 3
    assert {tic: (row["batch"], row["tier"]) for tic, row in canonical.items()} == {
        target_a["tic"]: (second, "T0"), target_b["tic"]: (first, "T2"), target_c["tic"]: (second, "T1"),
    }
    assert [(row["batch"], row["to_tier"]) for row in canonical[target_a["tic"]]["transitions"]] == [
        (first, "T2"), (second, "T0"),
    ]


def test_summary_only_recovery_transfers_at_most_the_remaining_t1_count(tmp_path):
    progress = tmp_path / "progress.json"
    named = "t1-recovery-v7-b02"
    progress.write_text(json.dumps({"batches": [
        dict(_batch(), counts={"T0": 4, "T1": 3, "incomplete": 1}),
        dict(_batch("t1-recovery-b01"), counts={"T0": 1, "T1": 1, "incomplete": 2}, targets=[_target()]),
        dict(_batch(named), counts={"T2": 1}, targets=[dict(_target(), batch=named)]),
        dict(_batch("t1-recovery-v7-b03"), counts={"closed": 5}),
    ]}))

    snap = live._progress_snapshot(progress, "v7")
    assert snap["n_batches"] == 4
    assert snap["processed_targets"] == 7
    assert snap["tier_totals"] == {"T0": 5, "T2": 1, "closed": 1, "incomplete": 1}


@pytest.mark.parametrize("available_t1,upgrades", [(0, {}), (2, {"T2": 1, "T3": 1})])
def test_named_recovery_transfers_at_most_the_remaining_t1_count(tmp_path, available_t1, upgrades):
    progress = tmp_path / "progress.json"
    cycle = "t1-recovery-v7-b01"
    target = dict(_target(), batch=cycle, source_url=None)
    recovery_targets = [
        dict(target, slug=f"toi-{i}-01", name=f"TOI-{i}.01", tic=i, tier=tier)
        for i, tier in enumerate(("T2", "T3", "T3", "closed"), start=1)
    ]
    progress.write_text(json.dumps({"batches": [
        dict(_batch(), counts={"T0": 4, "T1": available_t1, "incomplete": 1}),
        dict(_batch(cycle), counts={"T2": 1, "T3": 2, "closed": 1}, targets=recovery_targets),
        dict(_batch("t1-recovery-v7-b02"), counts={"T0": 1}),
    ]}))

    snap = live._progress_snapshot(progress, "v7")
    assert snap["n_batches"] == 3
    assert snap["processed_targets"] == 4 + available_t1
    assert snap["tier_totals"] == {"T0": 4, "incomplete": 1, **upgrades}
    assert sum(count for tier, count in snap["tier_totals"].items() if tier != "incomplete") == snap["processed_targets"]


def test_triage_worker_events_merge_and_validate_in_sse_snapshot(tmp_path):
    path = tmp_path / "progress.json"
    workers = tmp_path / "live_workers_t2_triage.json"
    cycle = "t2-triage-v7-b01"
    updated = live._utc_text(datetime.now(timezone.utc))
    stages = ("triage_gate", "held_out", "prf_fit", "dispose", "deliver", "idle")
    events = [_event(stage=stage, lane=lane, cycle=cycle, updated_utc=updated) for lane, stage in enumerate(stages)]
    events[-1].update(target=None, slug=None, tic=None)
    workers.write_text(json.dumps({"workers": events, "recent_events": [
        _event(cycle="t2-triage-v6-b01", updated_utc=updated), *events,
        _event(stage="unknown_stage", cycle=cycle, updated_utc=updated),
    ]}))
    snapshot = live._progress_snapshot(path, "v7", extra_workers_paths=[workers], include_events=True)
    assert snapshot["current_cycle"] == cycle
    assert [worker["stage"] for worker in snapshot["workers"]] == list(stages)
    assert snapshot["recent_events"] == events
    live.validate_frame_body(_body(**snapshot), schema=live._SSE_SCHEMA)


@pytest.mark.parametrize(("available_t2", "transfers"), [
    (0, {}), (2, {"T3": 1, "closed": 1}), (8, {"T3": 1, "closed": 6, "T2": 1}),
])
def test_triage_transfers_unique_tics_and_caps_summary_upgrades(tmp_path, available_t2, transfers):
    path = tmp_path / "sweep_progress.json"
    path.write_text(json.dumps({"batches": [dict(_batch(), counts={"T0": 4, "T2": available_t2, "incomplete": 1})]}))
    first, second, anonymous, retry = (f"t2-triage-v7-b{i:02d}" for i in range(1, 5))
    promoted = dict(_target(), batch=first, tier="T3", disposition="promoted_t3")
    closed = dict(_target(), batch=second, slug="toi-2-01", tic=2, source_url=None, tier="closed",
                  disposition="closed_prf_blend")
    triage_progress = tmp_path / "t2_triage_progress.json"
    triage_progress.write_text(json.dumps({"batches": [
        dict(_batch(first), counts={"T3": 1}, targets=[promoted]),
        dict(_batch(second), counts={"T3": 1, "closed": 1}, targets=[dict(promoted, batch=second, slug="toi-1-02"), closed]),
        dict(_batch(anonymous), counts={"closed": 5, "T2": 1, "incomplete": 4}),
        dict(_batch(retry), counts={"incomplete": 1}, targets=[dict(promoted, batch=retry, tier="incomplete")]),
        dict(_batch("t2-triage-v6-b01"), counts={"T3": 7}),
        dict(_batch("t2-triage-v7-04"), counts={"T3": 7}),
    ]}))
    snap = live._progress_snapshot(path, "v7", extra_progress_paths=[triage_progress])
    assert [row["cycle"] for row in snap["recent_batches"]] == [_batch()["cycle"], first, second, anonymous, retry]
    assert snap["processed_targets"] == 4 + available_t2
    assert snap["tier_totals"] == {"T0": 4, "incomplete": 1, **transfers}


@_requires_crypto
def test_signed_totals_include_anonymous_closures_in_a_partially_named_batch(tmp_path):
    path = tmp_path / "progress.json"
    cycle = "t2-triage-v7-b01"
    closed = dict(_target(), batch=cycle, tier="closed", disposition="closed_prf_blend")
    path.write_text(json.dumps({"batches": [
        dict(_batch(), counts={"T2": 2}),
        dict(_batch(cycle), counts={"closed": 2}, targets=[closed, dict(closed, slug="toi-5633-02")]),
    ]}))
    snap = live._progress_snapshot(path, "v7")
    envelope = live.sign_frame(_body(**snap), _SEED, schema=live._SSE_SCHEMA)
    signed = json.loads(json.loads(envelope)["payload"])
    catalog = live._progress_catalog(path, "v7", (), None)
    assert signed["processed_targets"] == 2
    assert signed["tier_totals"] == {"closed": catalog["flows"]["t2_to_closed"]} == {"closed": 2}


@_requires_crypto
@pytest.mark.parametrize("known_slug_in_sweep", [False, True])
def test_signed_transfers_resolve_slug_only_closures_like_targets_catalog(tmp_path, known_slug_in_sweep):
    path = tmp_path / "progress.json"
    sweep = _target()
    first, second = "t2-triage-v7-b01", "t2-triage-v7-b02"
    closed = dict(sweep, batch=first, tier="closed", disposition="closed_prf_blend")
    slug_only = dict(closed, tic=None, source_url=None)
    known_tic = dict(closed, batch=second, slug="toi-5633-02" if known_slug_in_sweep else closed["slug"])
    path.write_text(json.dumps({"batches": [
        dict(_batch(), counts={"T2": 2}, targets=[sweep] if known_slug_in_sweep else []),
        dict(_batch(first), counts={"closed": 1}, targets=[slug_only]),
        dict(_batch(second), counts={"closed": 1}, targets=[known_tic]),
    ]}))

    snapshot = live._progress_snapshot(path, "v7")
    envelope = live.sign_frame(_body(**snapshot), _SEED, schema=live._SSE_SCHEMA)
    signed = live.verify_frame(envelope, _PUBKEY, now_utc=_NOW)
    catalog = json.loads(_get_targets(path)[0])
    assert catalog["flows"]["t2_to_closed"] == 1
    assert signed["processed_targets"] == 2
    assert signed["tier_totals"] == {"T2": 1, "closed": 1}


def _history_cells(*rows):
    return [{key: row[key] for key in ("batch", "tier", "disposition")} for row in rows]


@pytest.mark.parametrize("donor_epoch", [2459000.5, None])
def test_catalog_carries_forward_photometry_from_completed_rows(donor_epoch):
    sweep = dict(_target(), batch="sweep-1000-v7-b102", depth_ppm=1200, depth_err_ppm=35, event_bjd=2459000)
    donor = dict(sweep, batch="t2-triage-v7-b17", depth_ppm=950, depth_err_ppm=None, event_bjd=donor_epoch,
                 loc="inconclusive", tmag=None, source_url=None)
    partial = dict(donor, batch="t2-triage-v7-b18", depth_ppm=None, depth_err_ppm=80, event_bjd=2459001,
                   period_days=4.2)
    winner = dict(partial, batch="t2-triage-v7-b19", disposition="t2_held_inconclusive", event_bjd=2459002,
                  tmag=None, period_days=None, loc=None)
    retry = dict(sweep, batch="t2-triage-v7-b20", tier="incomplete", depth_ppm=500, tmag=12, period_days=7)
    targets = [partial, retry, winner, sweep, donor]
    original = [row.copy() for row in targets]
    batches = [dict(_batch(row["batch"]), counts={row["tier"]: 1}) for row in targets]

    (target,), _ = live._catalog_targets(batches, targets)

    assert target["batch"] == winner["batch"]
    assert target["disposition"] == winner["disposition"]
    assert (target["depth_ppm"], target["depth_err_ppm"], target["event_bjd"]) == (
        donor["depth_ppm"], None, donor_epoch,
    )
    assert (target["period_days"], target["tmag"], target["loc"], target["source_url"]) == (
        partial["period_days"], sweep["tmag"], donor["loc"], sweep["source_url"],
    )
    assert targets == original


def test_targets_catalog_prefers_triage_then_recovery_by_tic_and_reports_flows(tmp_path):
    sweep, recovery = "sweep-1000-v7-b101", "t1-recovery-v7-b02"
    triage, retry = "t2-triage-v7-b01", "t2-triage-v7-b02"
    swept = [dict(_target(), batch=sweep, tic=tic, slug=f"toi-{tic}-01", tier=tier, source_url=None)
             for tic, tier in ((1, "T1"), (2, "T2"), (3, "T1"), (4, "T2"))]
    recovered = [dict(swept[tic - 1], batch=recovery, slug=f"toi-{tic}-02", tier="T2") for tic in (1, 3)]
    first = _batch(recovery)["finished_utc"]
    last = "2026-11-27T16:39:00Z"
    promoted_history = {"batch": triage, "from_tier": "T2", "to_tier": "T3", "disposition": "promoted_t3", "utc": last}
    recovery_history = {"batch": recovery, "from_tier": "T1", "to_tier": "T2", "disposition": None, "utc": first}
    promoted = dict(swept[0], batch=triage, slug="toi-1-03", tier="T3", disposition="promoted_t3",
                    prior_tier="T2", transitions=[recovery_history, promoted_history])
    closed = dict(swept[1], batch=triage, tier="closed", disposition="closed_gap_artifact", prior_tier="T2", tic=None)
    held = dict(swept[3], batch=triage, tier="T2", disposition="t2_held_inconclusive")
    path = tmp_path / "progress.json"
    path.write_text(json.dumps({"batches": [
        dict(_batch(sweep), finished_utc="2026-11-27T16:44:00Z", counts={"T1": 2, "T2": 2}, targets=swept),
        dict(_batch(recovery), counts={"T2": 2}, targets=recovered),
    ]}))
    ingest = tmp_path / "peers"
    peer, progress, workers = live._sanitize_peer_payload({"peer": "colab-t2-triage", "progress": {"batches": [
        dict(_batch(triage), finished_utc=last, counts={"T3": 1, "closed": 2, "T2": 1}, targets=[promoted, closed, held]),
        dict(_batch(retry), counts={"incomplete": 1}, targets=[dict(promoted, batch=retry, tier="incomplete",
             disposition="incomplete_archive", transitions=[])]),
    ]}}, "v7")
    live._write_peer_snapshot(ingest, peer, progress, workers)
    payload, _ = _get_targets(path, ingest_dir=ingest)
    catalog = json.loads(payload)
    canonical = {row["tic"]: row for row in catalog["targets"]}
    assert len(catalog["targets"]) == len(canonical) == 4
    assert canonical[1] == dict(promoted, history=_history_cells(
        swept[0], recovered[0], promoted, dict(promoted, batch=retry, tier="incomplete", disposition="incomplete_archive"),
    ))
    assert canonical[2] == dict(closed, tic=2, transitions=[
        {"batch": triage, "from_tier": "T2", "to_tier": "closed", "disposition": closed["disposition"], "utc": last},
    ], history=_history_cells(swept[1], closed))
    assert canonical[3] == dict(recovered[1], prior_tier="T1", transitions=[recovery_history],
                                history=_history_cells(swept[2], recovered[1]))
    assert canonical[4] == dict(held, prior_tier="T2", transitions=[
        {"batch": triage, "from_tier": "T2", "to_tier": "T2", "disposition": held["disposition"], "utc": last},
    ], history=_history_cells(swept[3], held))
    assert catalog["flows"] == {
        "t1_to_t0": 0, "t1_to_t2": 2, "t1_to_t3": 0, "t1_to_closed": 0,
        "t2_to_t3": 1, "t2_to_closed": 2, "t2_held": 1,
        "dispositions": {"closed_gap_artifact": 1, "promoted_t3": 1, "t2_held_inconclusive": 1},
    }


@_requires_crypto
def test_fresh_targets_catalog_keeps_sweep_cells_outside_recent_frames(tmp_path):
    path = tmp_path / "progress.json"
    sweep = _target()
    triage = dict(sweep, batch="t2-triage-v7-b01", slug="toi-5633-02", tier="T3", disposition="promoted_t3")
    filler = [_batch(f"sweep-1000-v7-b{i:02}") for i in range(2, 11)]
    path.write_text(json.dumps({"batches": [
        dict(_batch(), targets=[sweep]), *filler,
        dict(_batch(triage["batch"]), counts={"T3": 1}, targets=[triage]),
    ]}))
    catalog = json.loads(_get_targets(path)[0])
    target, = catalog["targets"]
    assert target["tic"] == sweep["tic"] and target["tier"] == "T3"
    assert target["history"] == _history_cells(sweep, triage)

    snapshot = live._progress_snapshot(path, "v7", include_events=True)
    ring = live._SSERing()
    producer = live._SSEProducer(_SEED, "v7", 5, ring)
    assert producer.poll(snapshot, _NOW, 0) == "heartbeat"
    _, frame = ring.next_after(None, timeout=0)
    envelope = next(line.removeprefix(b"data: ") for line in frame.splitlines() if line.startswith(b"data: "))
    assert len(envelope) <= live.MAX_ENVELOPE_BYTES
    body = json.loads(json.loads(envelope)["payload"])
    assert all(batch["cycle"] != sweep["batch"] for batch in body["recent_batches"])
    assert body["targets"] == [triage]


def test_catalog_bounds_per_target_batch_history(tmp_path):
    path = tmp_path / "progress.json"
    attempts = [dict(_target(), batch=f"t2-triage-v7-b{i:02}", tier="incomplete", disposition="incomplete_archive")
                for i in range(1, live._MAX_TARGET_HISTORY + 2)]
    path.write_text(json.dumps({"batches": [
        dict(_batch(target["batch"]), counts={"incomplete": 1}, targets=[target]) for target in attempts
    ]}))
    target, = live._progress_catalog(path, "v7", (), None)["targets"]
    assert target["history"] == _history_cells(*attempts[-live._MAX_TARGET_HISTORY:])


@_requires_crypto
@pytest.mark.parametrize("repeat_sweep", [False, True])
def test_catalog_pins_originating_sweep_batch_after_retries_fill_history(tmp_path, repeat_sweep):
    path = tmp_path / "progress.json"
    sweep = _target()
    sweeps = [sweep]
    if repeat_sweep:
        sweeps.append(dict(sweep, batch="sweep-1000-v7-b02"))
    attempts = [dict(sweep, batch=f"t2-triage-v7-b{i:02}", tier="incomplete", disposition="incomplete_archive")
                for i in range(1, 40)]
    closure = dict(sweep, batch="t2-triage-v7-b40", tier="closed", disposition="closed_prf_blend")
    path.write_text(json.dumps({"batches": [
        dict(_batch(row["batch"]), counts={row["tier"]: 1}, targets=[row])
        for row in (*sweeps, *attempts, closure)
    ]}))

    catalog = json.loads(_get_targets(path)[0])
    target, = catalog["targets"]
    assert target["batch"] == closure["batch"] and target["tier"] == "closed"
    assert len(target["history"]) == live._MAX_TARGET_HISTORY
    assert target["history"] == _history_cells(sweep, *attempts[1:], closure)

    snapshot = live._progress_snapshot(path, "v7", include_events=True)
    ring = live._SSERing()
    producer = live._SSEProducer(_SEED, "v7", 5, ring)
    assert producer.poll(snapshot, _NOW, 0) == "heartbeat"
    _, frame = ring.next_after(None, timeout=0)
    assert len(frame) <= live.MAX_ENVELOPE_BYTES
    envelope = next(line.removeprefix(b"data: ") for line in frame.splitlines() if line.startswith(b"data: "))
    body = live.verify_frame(envelope, _PUBKEY, now_utc=_NOW)
    assert body["targets"][-1] == closure


def test_extra_workers_file_merges_recovery_events_with_primary_and_peer_workers(tmp_path, monkeypatch):
    monkeypatch.delenv("CYGNUS_LIVE_WORKERS_PATH", raising=False)
    ingest_dir = tmp_path / "live_peers"
    ingest_dir.mkdir()
    workers = tmp_path / "live_workers.json"
    recovery_workers = tmp_path / "live_workers_t1.json"
    peer_workers = ingest_dir / "colab.workers.json"
    now = datetime.now(timezone.utc)
    cycles = ["sweep-1000-v7-b01", "t1-recovery-v7-b01", "sweep-1000-v7-b101"]
    prior_cycles = ["sweep-1000-v7-b00", "t1-recovery-v7-b00", "sweep-1000-v7-b100"]
    paths = [workers, recovery_workers, peer_workers]
    for index, (path, cycle, prior_cycle) in enumerate(zip(paths, cycles, prior_cycles)):
        row = _event(cycle=cycle, updated_utc=live._utc_text(now - timedelta(seconds=3 - index)))
        prior = dict(row, cycle=prior_cycle, updated_utc=live._utc_text(now - timedelta(seconds=10)))
        unassigned = dict(row, lane=4)
        path.write_text(json.dumps({"workers": [prior, row], "recent_events": [prior, row, unassigned]}))

    snap = live._progress_snapshot(
        tmp_path / "progress.json", "v7", include_events=True,
        extra_workers_paths=[recovery_workers], ingest_dir=ingest_dir,
    )
    assert snap["current_cycle"] == cycles[0]
    assert [row["lane"] for row in snap["workers"]] == [0, 1, 2]
    assert [(row["lane"], row["cycle"]) for row in snap["recent_events"]] == list(enumerate(cycles))


def test_sweep_extract_public_targets_and_disjoint_sharding(tmp_path, monkeypatch):
    from cygnus import cloud
    from tools import run_sweep_1000 as sweep

    assert sweep._parse_shard("0/2") == (0, 2)
    assert sweep._parse_shard("1/2") == (1, 2)
    with pytest.raises(ValueError):
        sweep._parse_shard("2/2")

    capsule = tmp_path / "docs/handbacks/cloud-0123456789abcdef"
    capsule.mkdir(parents=True)
    (capsule / "HANDBACK.json").write_text(json.dumps({
        "targets": {
            "toi-100-01": {"earned": "T2", "status": "completed"},
            "toi-101-01": {"earned": "T0", "status": "incomplete"},
        },
    }))
    (capsule / "LINEAGE.json").write_text(json.dumps({
        "targets": {
            "toi-100-01": {
                "name": "TOI-100.01", "tic": "TIC 123456", "ra_deg": 120.5, "dec_deg": -22.25,
                "tmag": 11.2, "depth_ppm": 950.0, "t0_bjd": 2459000.5, "period_days": 4.2,
            },
        },
    }))
    monkeypatch.setattr(sweep, "ROOT", tmp_path)
    extracted = sweep._extract_public_targets("docs/handbacks/cloud-0123456789abcdef", "sweep-1000-v7-b07")
    assert len(extracted) == 1
    assert extracted[0]["slug"] == "toi-100-01"
    assert extracted[0]["tic"] == 123456
    assert extracted[0]["ra_deg"] == 120.5 and extracted[0]["dec_deg"] == -22.25
    assert extracted[0]["tier"] == "T2"

    queue_csv = tmp_path / "queue.csv"
    header = "name,tic,ra_deg,dec_deg,tmag,depth_ppm,duration_h,t0_bjd,period_days,disposition,rank,rationale\n"
    rows = [
        f"TOI-{i}.01,{10000 + i},{10.0 + i},{-5.0},11.0,500,2.5,2459000.0,3.0,PC,{i},test\n"
        for i in range(1, 21)
    ]
    queue_csv.write_text(header + "".join(rows), encoding="utf-8")
    (tmp_path / "campaigns").mkdir()

    def fake_refresh(row):
        return {
            **row,
            "catalogue_endpoint": "https://exoplanetarchive.ipac.caltech.edu/TAP/sync",
            "catalogue_query": "SELECT 1",
            "catalogue_retrieved_utc": "2026-11-28T12:00:00Z",
        }

    cfg_base = {"schema": "cygnus.cloud/1", "queue": "queue.csv", "limit": 20, "max_tier": "T2", "max_source_queries": 40}
    p0 = cloud.make_plan(tmp_path, {**cfg_base, "shard": {"index": 0, "total": 2}}, refresh=fake_refresh)
    p1 = cloud.make_plan(tmp_path, {**cfg_base, "shard": {"index": 1, "total": 2}}, refresh=fake_refresh)
    s0, s1 = set(p0["targets"]), set(p1["targets"])
    assert s0 and s1
    assert s0.isdisjoint(s1)
    assert len(s0 | s1) == 20
    assert any("assigned to shard" in r["reason"] for r in p0["selection"] if r["state"] == "excluded")


@_requires_crypto
def test_sse_post_ingest_authenticates_merges_peer_workers_and_batches(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    now_iso = live._utc_text(now)
    earlier_iso = live._utc_text(now - timedelta(minutes=10))
    latest_iso = live._utc_text(now - timedelta(minutes=2))

    local_prog = tmp_path / "cloud_progress.json"
    local_prog.write_text(json.dumps({
        "target_goal": 1000,
        "batches": [{
            "cycle": "sweep-1000-v7-b11", "exit_code": 0, "finished_utc": earlier_iso,
            "elapsed_s": 120.0, "counts": {"T0": 4, "T2": 1},
        }],
    }), encoding="utf-8")
    local_workers = tmp_path / "cloud_workers.json"
    local_workers.write_text(json.dumps({
        "workers": [{
            "lane": 0, "target": "TOI-111.01", "slug": "toi-111-01", "tic": 1111,
            "ra_deg": 45.0, "dec_deg": 10.0, "stage": "screen",
            "cycle": "sweep-1000-v7-b15", "updated_utc": latest_iso,
        }],
        "recent_events": [{
            "lane": 0, "target": "TOI-111.01", "slug": "toi-111-01", "tic": 1111,
            "ra_deg": 45.0, "dec_deg": 10.0, "stage": "screen",
            "cycle": "sweep-1000-v7-b15", "updated_utc": latest_iso,
        }],
    }), encoding="utf-8")

    peer_prog = tmp_path / "colab_progress.json"
    peer_target = dict(_target(), slug="toi-222-01", name="TOI-222.01", tic=2222, batch="sweep-1000-v7-b101",
                       source_url="https://exofop.ipac.caltech.edu/tess/target.php?id=2222")
    peer_prog.write_text(json.dumps({
        "target_goal": 2000,
        "batches": [{
            "cycle": "sweep-1000-v7-b101", "exit_code": 0, "finished_utc": latest_iso,
            "elapsed_s": 95.0, "counts": {"T0": 3, "T2": 2}, "targets": [peer_target],
            "stderr_tail": "/private/colab/secret.log",
        }],
    }), encoding="utf-8")
    peer_workers = tmp_path / "colab_workers.json"
    peer_workers.write_text(json.dumps({
        "workers": [{
            "lane": 2, "target": "TOI-333.01", "slug": "toi-333-01", "tic": 3333,
            "ra_deg": 120.0, "dec_deg": -20.0, "stage": "t2_vet",
            "cycle": "sweep-1000-v7-b105", "updated_utc": now_iso,
        }],
        "recent_events": [{
            "lane": 2, "target": "TOI-333.01", "slug": "toi-333-01", "tic": 3333,
            "ra_deg": 120.0, "dec_deg": -20.0, "stage": "t2_vet",
            "cycle": "sweep-1000-v7-b105", "updated_utc": now_iso,
        }, {
            "lane": 0, "target": "TOI-222.01", "slug": "toi-222-01", "tic": 2222,
            "ra_deg": 45.0, "dec_deg": 10.0, "stage": "deliver",
            "cycle": "sweep-1000-v7-b101", "updated_utc": now_iso,
        }],
    }), encoding="utf-8")

    ingest_dir = tmp_path / "live_peers"
    ingest_dir.mkdir()
    token = "cygnus_test_shared_relay_token_2026"
    samples = []

    server = SimpleNamespace(
        run_name="v7", ingest_token=token, ingest_dir=ingest_dir, sample_now=lambda: samples.append(1),
        allowed_origins=live._SSE_ORIGINS,
    )

    def post(data, auth=""):
        handler = object.__new__(live._SSEHandler)
        handler.server = server
        handler.path = "/ingest"
        handler.headers = {"Content-Length": str(len(data)), "Authorization": auth}
        handler.rfile = BytesIO(data)
        handler.wfile = BytesIO()
        handler.send_error = Mock()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.do_POST()
        response = handler.send_error.call_args or handler.send_response.call_args
        return response.args[0], handler.wfile.getvalue()

    assert post(b'{"peer":"colab-shard1"}')[0] == 401
    assert post(b'{"peer":"colab-shard1","extra":"nope"}', f"Bearer {token}")[0] == 400

    def send_request(request, timeout):
        assert request.get_method() == "POST"
        status, body = post(request.data, request.get_header("Authorization"))
        assert json.loads(body) == {"status": "ok"}
        response = Mock(status=status)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    monkeypatch.setattr(live, "urlopen", send_request)
    assert live.push_peer_snapshot(
        "http://127.0.0.1/ingest", token, "colab-shard1",
        progress_path=peer_prog, workers_path=peer_workers, run="v7",
    ) is True
    assert len(samples) == 1

    persisted = (ingest_dir / "colab-shard1.progress.json").read_text(encoding="utf-8")
    assert "/private/colab/secret.log" not in persisted

    snap = live._progress_snapshot(
        local_prog, "v7", workers_path=local_workers, host="Cloud CPU (1 vCPU)",
        include_events=True, ingest_dir=ingest_dir,
    )
    assert snap["n_batches"] == 2
    assert snap["processed_targets"] == 10
    assert [b["cycle"] for b in snap["recent_batches"]] == ["sweep-1000-v7-b11", "sweep-1000-v7-b101"]
    assert [t["slug"] for t in snap["targets"]] == ["toi-222-01"]
    assert snap["current_cycle"] == "sweep-1000-v7-b15"
    assert [(w["lane"], w["stage"], w["target"]) for w in snap["workers"]] == [
        (0, "screen", "TOI-111.01"),
        (1, "t2_vet", "TOI-333.01"),
    ]
    assert [(event["lane"], event["cycle"]) for event in snap["recent_events"]] == [
        (0, "sweep-1000-v7-b15"), (1, "sweep-1000-v7-b105"),
    ]




@pytest.mark.parametrize("disposition", [
    "closed_no_defining_event", "closed_brightening_artifact", "closed_failed_localization",
    "closed_known_ephemeris", "closed_artifact_guard", "closed_nonpositive_depth", "closed_below_detection_floor",
    "closed_suspected_eb_secondary",
])
def test_v3_triage_closure_is_preserved_in_public_progress(disposition):
    target = dict(_target(), batch="t2-triage-v7-b21", tier="closed", disposition=disposition)
    assert live._progress_target(target)["disposition"] == disposition
    with pytest.raises(ValueError, match="closed target tier"):
        live._progress_target(dict(target, tier="T2"))


def test_worker_event_waits_out_a_brief_lock_holder(tmp_path, monkeypatch):
    """A concurrent lane writer held the lock past 40 ms on a slow runner and the event was dropped."""
    import fcntl
    import threading

    from cygnus import cloud

    worker_path = tmp_path / "workers.json"
    monkeypatch.setenv("CYGNUS_LIVE_WORKERS_PATH", str(worker_path))
    lock = worker_path.with_suffix(".json.lock").open("a+b")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    releaser = threading.Timer(0.1, lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_UN))
    releaser.start()
    try:
        cloud._write_worker_event(tmp_path, 3, "sweep-1000-v7-b02", "null", slug="toi-3", row={"name": "TOI-3"})
    finally:
        releaser.join()
        lock.close()
    assert [w["lane"] for w in json.loads(worker_path.read_text())["workers"]] == [3]


@pytest.mark.parametrize("disposition", ["promoted_t3", "promoted_t3_weekly"])
def test_triage_promotion_disposition_requires_t3_tier(disposition):
    target = dict(_target(), batch="t2-triage-weekly-2026-W50-b1", tier="T3", disposition=disposition)
    assert live._progress_target(target)["disposition"] == disposition
    with pytest.raises(ValueError, match="T3 target tier"):
        live._progress_target(dict(target, tier="T2"))
