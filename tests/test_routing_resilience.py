"""Offline checks for archive health tracking and verified delivery."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import test_tier_cycle
from test_handback import no_git, seed_capsule
from test_storage import FakeDrive

from cygnus import handback, storage, tier
from cygnus.ingest import netio
from cygnus.ingest.netio import CircuitBreaker, RequestReceipt, is_html_error_on_200

HOST = "archive.example"
OP = "metadata"
cycle_env = test_tier_cycle.env


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_breaker_opens_by_host_and_operation_and_closes_on_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path))
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    assert breaker.state_dir == tmp_path / "circuit_breaker"
    assert breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP)
    assert breaker.allow(HOST, OP)
    breaker.record_failure(f"https://{HOST.upper()}/query", OP)

    restarted = CircuitBreaker(clock=clock)
    assert restarted.state(HOST, OP) == "open"
    assert not restarted.allow(HOST, OP)
    assert restarted.allow(HOST, "download")
    assert restarted.allow("other.example", OP)
    breaker.record_success(HOST, OP)
    clock.now += 59
    assert not restarted.allow(HOST, OP)
    clock.now += 1
    assert restarted.state(HOST, OP) == "half-open"
    assert restarted.allow(HOST, OP)
    assert not breaker.allow(HOST, OP)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(breaker.record_success, HOST, OP).result()
    assert breaker.state(HOST, OP) == "half-open"
    restarted.record_success(HOST, OP)
    assert breaker.state(HOST, OP) == "closed"
    assert breaker.allow(HOST, OP) and restarted.allow(HOST, OP)
    breaker.record_failure(HOST, OP)
    assert breaker.state(HOST, OP) == "closed"


def test_breaker_uses_last_five_outcomes_and_caps_exponential_cooldown(tmp_path):
    clock = Clock()
    breaker = CircuitBreaker(tmp_path, clock=clock)
    for success in (False, True, True, False, True, False):
        assert breaker.allow(HOST, OP)
        (breaker.record_success if success else breaker.record_failure)(HOST, OP)
    assert breaker.state(HOST, OP) == "closed"
    breaker.record_success(HOST, OP)
    breaker.record_failure(HOST, OP)
    for cooldown in (60, 120, 240, 480, 900, 900):
        clock.now += cooldown - 1
        assert breaker.state(HOST, OP) == "open"
        assert not breaker.allow(HOST, OP)
        clock.now += 1
        assert breaker.allow(HOST, OP)
        breaker.record_failure(HOST, OP)


def test_breaker_respects_retry_after_beyond_backoff_and_on_a_single_failure(tmp_path):
    clock = Clock()
    breaker = CircuitBreaker(tmp_path, clock=clock)
    breaker.record_failure(HOST, OP, retry_after_s=10)
    clock.now += 9
    assert not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)
    breaker.record_success(HOST, OP)
    breaker.record_failure(HOST, OP, retry_after_s=float("nan"))
    assert breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP, retry_after_s=950)
    clock.now += 949
    assert not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP, retry_after_s=1)
    clock.now += 119
    assert not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)
    breaker.record_success(HOST, OP)
    assert breaker.state(HOST, OP) == "closed"


@pytest.mark.parametrize(("first_delay", "second_delay", "hold"), [(5, None, 60), (90, 5, 90), (5, 90, 90)])
def test_breaker_counts_inflight_failures_during_a_retry_after_hold(tmp_path, first_delay, second_delay, hold):
    clock = Clock()
    breaker = CircuitBreaker(tmp_path, clock=clock)
    assert breaker.allow(HOST, OP) and breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP, retry_after_s=first_delay)
    assert not breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP, retry_after_s=second_delay)

    clock.now += hold - 1
    assert not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)
    breaker.record_failure(HOST, OP)
    clock.now += 119
    assert not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)


def test_breaker_keeps_a_concurrent_retry_after_after_probe_success(tmp_path):
    clock = Clock()
    breaker = CircuitBreaker(tmp_path, clock=clock)
    breaker.record_failure(HOST, OP)
    breaker.record_failure(HOST, OP)
    clock.now += 60
    assert breaker.allow(HOST, OP)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(breaker.record_failure, HOST, OP, retry_after_s=30).result()
    breaker.record_success(HOST, OP)
    clock.now += 29
    assert breaker.state(HOST, OP) == "open" and not breaker.allow(HOST, OP)
    clock.now += 1
    assert breaker.allow(HOST, OP)


def test_breaker_claims_one_probe_across_processes_and_recovers_after_exit(tmp_path):
    clock = Clock()
    breaker = CircuitBreaker(tmp_path, clock=clock, probe_timeout_s=5)
    breaker.record_failure(HOST, OP)
    breaker.record_failure(HOST, OP)
    clock.now += 60
    script = """
import sys
from pathlib import Path
from cygnus.ingest.netio import CircuitBreaker

breaker = CircuitBreaker(Path(sys.argv[1]), clock=lambda: float(sys.argv[2]), probe_timeout_s=5)
print(breaker.allow(sys.argv[3], sys.argv[4]))
"""
    args = [sys.executable, "-c", script, str(tmp_path), str(clock.now), HOST, OP]
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: subprocess.run(args, capture_output=True, text=True, check=True,
                                                           timeout=10).stdout.strip(), range(2)))
    assert sorted(attempts) == ["False", "True"]
    assert not breaker.allow(HOST, OP)
    clock.now += 5
    assert breaker.allow(HOST, OP)
    breaker.record_success(HOST, OP)
    assert breaker.state(HOST, OP) == "closed"


@pytest.mark.parametrize(("body", "kind", "expected"), [
    (b"\xef\xbb\xbf \n<!DOCTYPE HTML><html>Maintenance", "csv", True),
    (" <!-- load balancer -->\n<html lang=en>Unavailable", "application/json", True),
    (b"<?xml version='1.0'?><html xmlns='http://www.w3.org/1999/xhtml'>", "fits", True),
    (b"<TITLE>Access denied</TITLE>", "votable", True),
    (b"<html><head>", "text/HTML; charset=utf-8", False),
    (b"<?xml version='1.0'?><VOTABLE><RESOURCE>", "votable", False),
    (b"<headers><head_count>4", "xml", False),
    (b'{"html":"<title>Parameter value</title>"}', "json", False),
    (b"ra,dec\n1.0,2.0", "csv", False),
    (b"", "fits", False),
])
def test_html_interstitial_detection(body, kind, expected):
    assert is_html_error_on_200(body, kind) is expected


def test_request_receipt_serializes_transport_failure():
    receipt = RequestReceipt(OP, HOST, 1.25, 0, None, "timeout", "defer")
    assert json.loads(json.dumps(receipt.to_dict())) == {
        "operation": OP, "host": HOST, "elapsed_s": 1.25, "bytes": 0, "http_status": None,
        "outcome": "timeout", "retry_decision": "defer",
    }


@pytest.mark.parametrize("status", [403, 404])
def test_fetch_to_file_does_not_retry_permanent_http_errors(tmp_path, monkeypatch, status):
    monkeypatch.setenv("CYGNUS_RATE_S", "0")
    url = f"https://{HOST}/file"
    response = requests.Response()
    response.status_code = status
    response.url = url
    calls = []
    waits = []

    def request(method, request_url, **kwargs):
        calls.append((method, request_url))
        return nullcontext(response)

    monkeypatch.setattr(netio.time, "sleep", waits.append)
    dest = tmp_path / "product.fits"
    with pytest.raises(requests.HTTPError) as error:
        netio.fetch_to_file(url, dest, sess=SimpleNamespace(request=request))

    assert error.value.response is response
    assert calls == [("GET", url)] and waits == []
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("configured", "workers"), [(None, 2), ("invalid", 2), ("50", 4), ("0", 1)])
def test_gdrive_creates_folders_before_bounded_uploads_and_checks_remote_hashes(tmp_path, monkeypatch,
                                                                               configured, workers):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    if configured is None:
        monkeypatch.delenv("CYGNUS_UPLOAD_WORKERS", raising=False)
    else:
        monkeypatch.setenv("CYGNUS_UPLOAD_WORKERS", configured)
    drive = FakeDrive()
    local = tmp_path / "capsule"
    (local / "nested/deep").mkdir(parents=True)
    (local / "empty").mkdir()
    for n in range(6):
        (local / "nested/deep" / f"file-{n}.txt").write_text(str(n), encoding="utf-8")
    index = tmp_path / "locations.jsonl"
    calls_lock = threading.Lock()
    wave = threading.Barrier(workers)
    active = peak = started = 0
    downloaded = set()

    def run(cmd, **kwargs):
        nonlocal active, peak, started
        if cmd[:3] == ["gdrive", "mutate", "upload"] and Path(cmd[3]).name != storage.LOCATION_FILE:
            with calls_lock:
                assert [row["name"] for row in drive.rows.values() if row["mimeType"] == storage.FOLDER_MIME] == [
                    "Cygnus", "cloud_runs", "run", "empty", "nested", "deep",
                ]
                folder = drive.rows[cmd[5]]
                assert folder["name"] == ("run" if Path(cmd[3]).name == storage.MANIFEST_NAME else "deep")
                active += 1
                started += 1
                peak = max(peak, active)
                first_wave = started <= workers
            if first_wave:
                wave.wait(timeout=5)
            with calls_lock:
                response = drive.run(cmd, **kwargs)
                active -= 1
                return response
        if cmd[:3] == ["gdrive", "readonly", "download"]:
            downloaded.add(drive.rows[cmd[3]]["name"])
        if cmd[:3] == ["gdrive", "mutate", "upload"] and Path(cmd[3]).name == storage.LOCATION_FILE:
            assert downloaded == {storage.MANIFEST_NAME, *(f"file-{n}.txt" for n in range(6))}
            assert not index.exists()
        return drive.run(cmd, **kwargs)

    entry = storage.upload(local, "Cygnus/cloud_runs/run", kind="cloud_run", producer="test",
                           route=drive.route, run=run, index=index)
    assert peak == workers and started == 7
    assert storage.LOCATION_FILE in downloaded
    assert storage.read_index(index) == [entry]
    assert entry["files"] == 6 and entry["drive_path"] == "Cygnus/cloud_runs/run"


def test_parallel_gdrive_retries_partial_upload_and_rejects_corrupt_readback(tmp_path, monkeypatch):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    drive = FakeDrive()
    local = tmp_path / "capsule"
    local.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (local / name).write_text(name, encoding="utf-8")
    index = tmp_path / "locations.jsonl"
    calls_lock = threading.Lock()
    interrupted = False

    def run(cmd, **kwargs):
        nonlocal interrupted
        with calls_lock:
            if cmd[:3] == ["gdrive", "mutate", "upload"] and Path(cmd[3]).name == "b.txt" and not interrupted:
                interrupted = True
                return subprocess.CompletedProcess(cmd, 1, "", "test interruption")
            return drive.run(cmd, **kwargs)

    options = {"kind": "cloud_run", "producer": "test", "route": drive.route, "run": run, "index": index}
    with pytest.raises(storage.StorageError, match="test interruption"):
        storage.upload(local, "cloud_runs/run", **options)
    assert not index.exists() and not (local / storage.LOCATION_FILE).exists()
    drive.corrupt_uploads.add("b.txt")
    with pytest.raises(storage.StorageError, match="not read back identically.*b.txt"):
        storage.upload(local, "cloud_runs/run", **options)
    assert not index.exists() and not (local / storage.LOCATION_FILE).exists()
    uploaded = [Path(cmd[3]).name for cmd in drive.calls if cmd[:3] == ["gdrive", "mutate", "upload"]]
    assert set(uploaded) == {"a.txt", "b.txt", "c.txt", storage.MANIFEST_NAME} and len(uploaded) == 4


@pytest.mark.parametrize("failure", ["location upload", "index upsert"])
def test_local_location_requires_remote_upload_and_registration(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    drive = FakeDrive()
    local = tmp_path / "capsule"
    local.mkdir()
    (local / "payload.txt").write_text("payload", encoding="utf-8")
    location = local / storage.LOCATION_FILE
    index = tmp_path / "locations.jsonl"

    def run(cmd, **kwargs):
        if cmd[:3] == ["gdrive", "mutate", "upload"] and Path(cmd[3]).name == storage.LOCATION_FILE:
            assert not location.exists()
            if failure == "location upload":
                return subprocess.CompletedProcess(cmd, 1, "", failure)
        return drive.run(cmd, **kwargs)

    def fail_upsert(entry, index_path):
        assert not location.exists() and index_path == index
        remote = storage.read_bytes(drive.route, "cloud_runs/run/LOCATION.json", run=drive.run)
        assert json.loads(remote) == entry
        raise storage.StorageError(failure)

    if failure == "index upsert":
        monkeypatch.setattr(storage, "upsert", fail_upsert)
    with pytest.raises(storage.StorageError, match=failure):
        storage.upload(local, "cloud_runs/run", kind="cloud_run", producer="test",
                       route=drive.route, run=run, index=index)
    assert not location.exists() and not index.exists()


def test_location_registration_preserves_concurrent_entries(tmp_path):
    index = tmp_path / "locations.jsonl"
    entries = [storage.make_entry(f"cloud_runs/run-{number}", kind="cloud_run", writer="test", producer="test")
               for number in range(12)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda entry: storage.upsert(entry, index), entries))
    assert storage.read_index(index) == sorted(entries, key=lambda entry: entry["id"])


@pytest.fixture
def packed_capsule(tmp_path, monkeypatch):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setattr(handback, "git_code_check", lambda repo: no_git)
    _, _, capsule = seed_capsule(tmp_path, t2=False)
    return capsule


def test_spool_keeps_a_verified_snapshot_and_deduplicates_completed_jobs(tmp_path, packed_capsule, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("git delivery must work offline")

    monkeypatch.setattr(storage, "resolve_route", offline)
    queued = tier.spool_capsule(tmp_path, packed_capsule, mode="git")
    assert queued["state"] == "spooled"
    assert tier.spool_capsule(tmp_path, packed_capsule, mode="git") == queued
    job = tmp_path / tier.DELIVERY_SPOOL / "jobs" / queued["spool_id"]
    saved = job / "docs/handbacks" / packed_capsule.name
    assert handback.verify(saved, repo=tmp_path)["ok"]
    report = (packed_capsule / "REPORT.md").read_bytes()
    # Move the producer's copy aside to exercise ingestion from the snapshot.
    packed_capsule.rename(tmp_path / "producer-copy")
    assert not packed_capsule.exists()
    result = tier.drain_spool(tmp_path)
    assert result["ok"] and result["entries"][0]["ingest"]["id"] == packed_capsule.name
    assert (packed_capsule / "REPORT.md").read_bytes() == report and not job.exists()
    # Ingest normalizes the handback summary. Use the original producer bytes for an exact replay.
    original = tmp_path / "producer-copy"
    (tmp_path / "replay/docs/handbacks").mkdir(parents=True)
    original = original.rename(tmp_path / "replay/docs/handbacks" / packed_capsule.name)
    assert tier.spool_capsule(tmp_path, original, mode="git")["state"] == "delivered"
    assert tier.drain_spool(tmp_path) == {"ok": True, "entries": []}


def test_spool_rejects_integrity_failure_before_delivery(tmp_path, packed_capsule, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("altered capsule must be rejected before delivery")

    monkeypatch.setattr(tier, "deliver_handback", unexpected)
    report = packed_capsule / "REPORT.md"
    original = report.read_bytes()
    report.write_bytes(b"changed before enqueue")
    with pytest.raises(handback.HandbackError, match="checksum mismatch"):
        tier.spool_capsule(tmp_path, packed_capsule)
    report.write_bytes(original)
    queued = tier.spool_capsule(tmp_path, packed_capsule)
    job = tmp_path / tier.DELIVERY_SPOOL / "jobs" / queued["spool_id"]
    (job / "docs/handbacks" / packed_capsule.name / report.name).write_bytes(b"changed after enqueue")
    result = tier.drain_spool(tmp_path)
    assert not result["ok"] and "checksum mismatch" in result["entries"][0]["error"]
    assert job.exists()
    assert not (tmp_path / tier.DELIVERY_SPOOL / "delivered").exists()


def test_spool_can_enqueue_while_a_drain_is_delivering(tmp_path, packed_capsule, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    deliver = tier.deliver_handback

    def slow_delivery(*args, **kwargs):
        started.set()
        assert release.wait(timeout=10)
        return deliver(*args, **kwargs)

    tier.spool_capsule(tmp_path, packed_capsule, mode="git")
    monkeypatch.setattr(tier, "deliver_handback", slow_delivery)
    with ThreadPoolExecutor(max_workers=2) as pool:
        drain = pool.submit(tier.drain_spool, tmp_path)
        try:
            assert started.wait(timeout=5)
            enqueue = pool.submit(tier.spool_capsule, tmp_path, packed_capsule, env="local")
            assert enqueue.result(timeout=5)["state"] == "spooled"
        finally:
            release.set()
        assert len(drain.result(timeout=5)["entries"]) == 1
    assert len(tier.drain_spool(tmp_path)["entries"]) == 1


def test_spool_retries_drive_failure_before_registering_delivery(tmp_path, packed_capsule, monkeypatch):
    drive = tmp_path / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda: route)
    queued = tier.spool_capsule(tmp_path, packed_capsule, mode="drive")
    job = tmp_path / tier.DELIVERY_SPOOL / "jobs" / queued["spool_id"]
    receipt = tmp_path / tier.DELIVERY_SPOOL / "delivered" / f"{queued['spool_id']}.json"
    index = tmp_path / "storage/locations.jsonl"
    copyfile = shutil.copyfile

    def fail_location(source, dest, **kwargs):
        if Path(source).name == storage.LOCATION_FILE and Path(dest).is_relative_to(drive):
            raise OSError("test location interruption")
        return copyfile(source, dest, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", fail_location)
    result = tier.drain_spool(tmp_path)
    assert not result["ok"] and "test location interruption" in result["entries"][0]["error"]
    assert job.exists() and not receipt.exists() and not index.exists()
    remote = drive / "colab_runs" / packed_capsule.name
    assert (remote / "MANIFEST.sha256").is_file()

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    result = tier.drain_spool(tmp_path)
    assert result["ok"] and result["entries"][0]["location"] == f"colab_runs/{packed_capsule.name}"
    assert receipt.is_file() and not job.exists()
    assert storage.read_index(index)[0]["manifest_sha256"] == queued["manifest_sha256"]
    assert (remote / storage.LOCATION_FILE).read_bytes() == (packed_capsule / storage.LOCATION_FILE).read_bytes()
    assert tier.drain_spool(tmp_path)["entries"] == []


def test_spool_delivers_partial_snapshot_without_replacing_resumed_capsule(tmp_path, packed_capsule, monkeypatch):
    drive = tmp_path / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda: route)
    initial = tier.spool_capsule(tmp_path, packed_capsule, mode="drive", partial_attempts=1)
    monkeypatch.setattr(handback, "now_utc", lambda: "2099-01-01T00:00:00Z")
    handback.pack(packed_capsule, environment="cloud-agent", harness="synthetic", repo=tmp_path)
    resumed = tier.spool_capsule(tmp_path, packed_capsule, mode="drive")
    assert resumed["handback_sha256"] != initial["handback_sha256"]

    result = tier.drain_spool(tmp_path)
    assert result["ok"]
    entries = {row["spool_id"]: row for row in result["entries"]}
    assert entries[initial["spool_id"]]["ingest"]["state"] == "superseded"
    assert entries[resumed["spool_id"]]["ingest"]["id"] == packed_capsule.name
    for key, folder in ((initial, f"{packed_capsule.name}-partial-a1"), (resumed, packed_capsule.name)):
        assert tier.sha256_file(drive / "colab_runs" / folder / handback.HANDBACK_FILE) == key["handback_sha256"]
    assert tier.sha256_file(packed_capsule / handback.HANDBACK_FILE) == resumed["handback_sha256"]


@pytest.mark.parametrize("command", ["auto", "cycle"])
def test_spool_cli_queues_without_drive_access_and_drains_separately(cycle_env, monkeypatch, capsys, command):
    root, _, _, _, calls = cycle_env
    delivered = []
    deliver = tier.deliver_handback

    def track_delivery(*args, **kwargs):
        delivered.append(True)
        return deliver(*args, **kwargs)

    monkeypatch.setattr(tier, "deliver_handback", track_delivery)
    base = ["--root", str(root)]
    options = [command, "recipe.yaml", "--env", "local", "--name", "spooled", "--spool-deliver"]
    assert tier.main([*base, *options]) == 0
    cycle = tier.Cycle(root, "spooled")
    assert cycle.step("deliver")["state"] == "spooled" and delivered == []
    assert tier.main([*base, "spool-drain"]) == 0
    assert delivered == [True] and calls["run"] == 1
    assert tier.main([*base, *options]) == 0
    assert tier.Cycle(root, "spooled").step("deliver")["state"] == "done"
    assert delivered == [True] and calls["run"] == 1
    assert "spool_id" in capsys.readouterr().out
