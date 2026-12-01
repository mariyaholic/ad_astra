"""Offline tests for the T1 recovery driver's CLI and tier subprocess boundary."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, Mock, call

import pytest

import cygnus
from cygnus.fileio import atomic_write_json, sha256_file
from tools import run_t1_recovery as driver

CAPSULE = "docs/handbacks/cloud-0123456789abcdef"
REPORT = "reports/handback-cloud-0123456789abcdef"
LOCATION = "handbacks/cloud-0123456789abcdef"
CYCLE = "t1-recovery-v7-b01"
RECIPE = Path(__file__).resolve().parents[1] / "cloud/t1_recovery_small.yaml"


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "ROOT", tmp_path)
    monkeypatch.setattr(driver.sweep, "ROOT", tmp_path)
    monkeypatch.setattr(driver, "_wait", Mock(side_effect=AssertionError("unexpected wait")))
    module = ModuleType("cygnus.t1_recovery")
    module.batch_result = Mock(side_effect=AssertionError("unexpected batch"))

    def popen(cmd, *, stdout, stderr, **options):
        result = module.batch_result(cmd, **options)
        stdout.write(result.stdout)
        stderr.write(result.stderr)
        proc = MagicMock(returncode=result.returncode)
        proc.__enter__.return_value = proc
        proc.wait.return_value = result.returncode
        return proc

    monkeypatch.setattr(driver.subprocess, "Popen", Mock(side_effect=popen))

    def load_ledger(path):
        return json.loads(path.read_text()) if path.is_file() else {"due": [], "outcomes": [], "targets": {}}

    def stage_batch(root, cycle, base_recipe_path, queue_path, entries):
        recipe = root / "state/staged" / cycle / base_recipe_path.name
        queue = recipe.with_name(queue_path.name)
        recipe.parent.mkdir(parents=True, exist_ok=True)
        recipe.write_text(f"queue: {queue.relative_to(root).as_posix()}\n")
        queue.write_text("\n".join(entry["slug"] for entry in entries))
        return recipe, queue

    def record_outcome(ledger, cycle, attempted_slugs, targets, incomplete, **metadata):
        outcome = dict(cycle=cycle, attempted_slugs=attempted_slugs, targets=targets,
                       incomplete=incomplete, **metadata)
        ledger["outcomes"].append(outcome)
        ledger["due"] = [row for row in ledger["due"] if row["slug"] not in attempted_slugs]
        return outcome

    module.load_ledger = Mock(side_effect=load_ledger)
    module.save_ledger = Mock(side_effect=atomic_write_json)
    module.discover_t1_targets = Mock(return_value=0)
    module.select_due_batch = Mock(side_effect=lambda ledger, *, limit: ledger["due"][:limit])
    module.stage_recovery_batch = Mock(side_effect=stage_batch)
    module.record_batch_outcome = Mock(side_effect=record_outcome)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(cygnus, "t1_recovery", module, raising=False)
    return module


def _seed_ledger(root, *slugs):
    atomic_write_json(root / "state/t1_recovery_ledger.json", {
        "due": [{"slug": slug} for slug in slugs], "outcomes": [],
        "targets": {slug: {"status": "pending"} for slug in slugs},
    })


def _progress(root):
    return json.loads((root / "state/t1_recovery_progress.json").read_text())


def _handback(root, slug):
    capsule = root / CAPSULE
    report = root / REPORT
    report.mkdir(parents=True)
    atomic_write_json(capsule / "HANDBACK.json",
                      {"targets": {slug: {"status": "completed", "earned": "T2"}}})
    atomic_write_json(capsule / "LINEAGE.json", {"targets": {
        slug: {"name": "TOI-100.01", "tic": "TIC 12345", "ra_deg": 150.1234567, "dec_deg": -20,
               "depth_ppm": 850, "t0_bjd": 2459001, "period_days": 6.5},
    }})
    return capsule, report


def _seed_cycle(root, recipe_sha256, *, targets=None, delivered=False):
    cycle = root / "state/tier_cycles" / CYCLE
    capsule = root / CAPSULE
    plan = root / "state/cloud_runs" / capsule.name / "PLAN.json"
    steps = {"deliver": {"state": "done"}} if delivered else {}
    if targets is not None:
        steps["plan"] = {"state": "done", "plan": plan.relative_to(root).as_posix()}
        atomic_write_json(plan, {"id": capsule.name, "targets": targets})
        atomic_write_json(capsule / "HANDBACK.json", {"targets": targets})
    atomic_write_json(cycle / "CYCLE.json", {"name": CYCLE, "recipe_sha256": recipe_sha256, "steps": steps})
    return cycle, plan.parent, capsule


def _result(cmd, *, counts, incomplete=(), delivery=None, handback=CAPSULE, code=0, stderr=""):
    payload = {
        "cycle": cmd[cmd.index("--name") + 1],
        "counts": counts,
        "incomplete": list(incomplete),
        "handback": handback,
        "delivery": delivery if delivery is not None else {"mode": "drive", "location": LOCATION},
    }
    return subprocess.CompletedProcess(cmd, code, "Running tier cycle\n" + json.dumps(payload, indent=2), stderr)


def test_once_exits_with_no_due_targets(tmp_path, recovery):
    assert driver.main(["--once"]) == 0

    progress_paths, queue, ledger = recovery.discover_t1_targets.call_args.args
    assert progress_paths == [tmp_path / "state/sweep_1000_progress.json"]
    assert queue == tmp_path / "campaigns/tess-sweep-1000/target_queue.csv"
    recovery.select_due_batch.assert_called_once_with(ledger, limit=5)
    recovery.stage_recovery_batch.assert_not_called()
    driver.subprocess.Popen.assert_not_called()
    driver._wait.assert_not_called()
    assert _progress(tmp_path)["batches"] == []


def test_daemon_discovers_sorted_ingest_files_on_each_poll(tmp_path, recovery):
    ingest = tmp_path / "ingest"
    local = tmp_path / "sweep.json"
    other = tmp_path / "other.json"
    late = ingest / "z-colab.progress.json"
    early = ingest / "a-colab.progress.json"
    atomic_write_json(late, {"batches": []})
    (ingest / "ignore.json").write_text("{}")
    (ingest / "directory.progress.json").mkdir()
    seen = []

    def discover(paths, queue, ledger):
        seen.append(paths)
        if early in paths:
            ledger["due"].append({"slug": "toi-100-01"})
            return 1
        return 0

    recovery.discover_t1_targets.side_effect = discover
    driver._wait.side_effect = lambda _: atomic_write_json(early, {"batches": []})
    recovery.batch_result.side_effect = lambda cmd, **_: _result(cmd, counts={"T2": 1})

    assert driver.main(["--ingest-dir", str(ingest), "--progress-source", str(local),
                        "--progress-source", str(other), "--max-batches", "1"]) == 0

    assert seen == [[local, other, late], [local, other, early, late]]
    driver._wait.assert_called_once_with(300)
    recovery.stage_recovery_batch.assert_called_once()
    assert _progress(tmp_path)["processed_targets"] == 1


def test_stages_batch_and_persists_public_targets_and_ledger(tmp_path, recovery, monkeypatch):
    _seed_ledger(tmp_path, "toi-100-01")
    capsule, _ = _handback(tmp_path, "toi-100-01")
    progress_file = tmp_path / "output/progress.json"
    workers_file = tmp_path / "output/workers.json"
    recipe = tmp_path / "cloud/custom.yaml"
    queue = tmp_path / "campaigns/custom.csv"
    monkeypatch.setenv("CYGNUS_SHARD_INDEX", "1")
    monkeypatch.setenv("CYGNUS_SHARD_TOTAL", "2")
    recovery.batch_result.side_effect = lambda cmd, **_: _result(cmd, counts={"T2": 1})

    assert driver.main(["--once", "--recipe", str(recipe), "--queue", str(queue),
                        "--progress-file", str(progress_file), "--live-workers-file", str(workers_file),
                        "--prefix", "recovery-b", "--workers", "3", "--max-attempts", "4"]) == 0

    cycle = "recovery-b01"
    recovery.stage_recovery_batch.assert_called_once_with(
        tmp_path, cycle, recipe, queue, [{"slug": "toi-100-01"}],
    )
    cmd, = driver.subprocess.Popen.call_args.args
    assert cmd == [
        sys.executable, str(Path(driver.__file__).resolve()), "_batch", "auto",
        "state/staged/recovery-b01/custom.yaml", "--name", cycle, "--workers", "3",
        "--deliver", "drive", "--harness", "cloud-agent", "--cleanup",
    ]
    run_options = driver.subprocess.Popen.call_args.kwargs
    assert run_options["cwd"] == tmp_path
    assert run_options["env"]["CYGNUS_LIVE_CYCLE"] == cycle
    assert run_options["env"]["CYGNUS_LIVE_WORKERS_PATH"] == str(workers_file)
    assert "CYGNUS_SHARD_INDEX" not in run_options["env"]
    assert "CYGNUS_SHARD_TOTAL" not in run_options["env"]
    assert capsule.is_dir()
    progress = json.loads(progress_file.read_text())
    assert progress["schema"] == "cygnus.sweep_progress/1"
    assert progress["processed_targets"] == 1
    assert progress["tier_totals"] == {"T2": 1}
    batch, = progress["batches"]
    assert batch["cycle"] == cycle
    assert batch["exit_code"] == 0
    assert batch["location"] == LOCATION
    target, = batch["targets"]
    assert (target["slug"], target["tier"], target["tic"], target["ra_deg"], target["depth_ppm"]) == (
        "toi-100-01", "T2", 12345, 150.123457, 850,
    )
    ledger = recovery.load_ledger(tmp_path / "state/t1_recovery_ledger.json")
    assert ledger["due"] == []
    assert ledger["outcomes"] == [{
        "cycle": cycle, "attempted_slugs": ["toi-100-01"], "targets": [target], "incomplete": [],
        "handback": CAPSULE, "location": LOCATION, "max_attempts": 4,
    }]


def test_zero_exit_without_result_is_recorded_as_failure(tmp_path, recovery):
    _seed_ledger(tmp_path, "toi-100-01")
    recovery.batch_result.side_effect = lambda *args, **kwargs: subprocess.CompletedProcess([], 0, "no result", "")
    assert driver.main(["--once"]) == 1
    batch, = _progress(tmp_path)["batches"]
    assert batch["exit_code"] == 1
    assert "Missing result JSON" in batch["stderr_tail"]
    recovery.record_batch_outcome.assert_not_called()


def test_batch_cap_and_restart_use_highest_recorded_number(tmp_path, recovery):
    _seed_ledger(tmp_path, "toi-100-01", "toi-101-01", "toi-102-01")
    progress_path = tmp_path / "state/t1_recovery_progress.json"
    atomic_write_json(progress_path, {"schema": "cygnus.sweep_progress/1", "batches": [
        {"cycle": "other-prefix-b12", "exit_code": 75},
        {"cycle": "t1-recovery-v7-b07", "exit_code": 0},
        {"cycle": "unrelated-run", "exit_code": 0},
    ]})
    recovery.batch_result.side_effect = lambda cmd, **_: _result(cmd, counts={"T2": 1})

    assert driver.main(["--once", "--batch-size", "1", "--max-batches", "1"]) == 0
    assert driver.subprocess.Popen.call_count == 1
    assert driver.main(["--once", "--batch-size", "1"]) == 0

    rows = _progress(tmp_path)["batches"]
    assert [row["cycle"] for row in rows[3:]] == [
        "t1-recovery-v7-b13", "t1-recovery-v7-b14", "t1-recovery-v7-b15",
    ]


@pytest.mark.parametrize(("delivery", "options", "purged"), [
    ({"mode": "drive", "location": LOCATION}, ["--deliver", "auto"], True),
    ({"location": LOCATION}, [], True),
    ({"mode": "git", "location": LOCATION}, [], False),
    ({"mode": "drive", "spool_id": "job"}, [], False),
    ({"mode": "drive", "location": LOCATION, "ok": False}, [], False),
    ({"mode": "drive", "location": LOCATION}, ["--spool-deliver"], False),
])
def test_purge_requires_verified_drive_delivery(tmp_path, recovery, delivery, options, purged):
    _seed_ledger(tmp_path, "toi-100-01")
    capsule, report = _handback(tmp_path, "toi-100-01")
    recovery.batch_result.side_effect = lambda cmd, **_: _result(cmd, counts={"T2": 1}, delivery=delivery)

    assert driver.main(["--once", "--purge-handbacks", *options]) == 0

    assert capsule.exists() is not purged
    assert report.exists() is not purged
    batch, = _progress(tmp_path)["batches"]
    assert batch["targets"][0]["slug"] == "toi-100-01"
    assert batch["spooled"] == ("--spool-deliver" in options)
    assert batch["spooled"] == ("--spool-deliver" in driver.subprocess.Popen.call_args.args[0])


@pytest.mark.parametrize("code", [0, 75])
def test_outage_batches_back_off_and_exit_75(tmp_path, recovery, code):
    _seed_ledger(tmp_path, "toi-100-01", "toi-101-01", "toi-102-01")
    slugs = iter(("toi-100-01", "toi-101-01"))
    recovery.batch_result.side_effect = lambda cmd, **_: _result(
        cmd, counts={"incomplete": 1}, incomplete=[next(slugs)], code=code,
    )
    driver._wait.side_effect = None

    assert driver.main(["--once", "--batch-size", "1", "--outage-backoff-s", "19",
                        "--max-consecutive-outages", "2"]) == 75

    driver._wait.assert_called_once_with(19)
    assert recovery.record_batch_outcome.call_count == 2
    progress = _progress(tmp_path)
    assert len(progress["batches"]) == 2
    assert progress["processed_targets"] == 0
    assert progress["incomplete_total"] == 2


def test_a_partial_transient_batch_preserves_completed_targets(tmp_path, recovery):
    _seed_ledger(tmp_path, "toi-100-01", "toi-101-01")
    _handback(tmp_path, "toi-100-01")
    recovery.batch_result.side_effect = lambda cmd, **_: _result(
        cmd, counts={"T2": 1, "incomplete": 1}, incomplete=["toi-101-01"], code=75,
    )

    assert driver.main(["--once", "--max-consecutive-outages", "1"]) == 0

    driver._wait.assert_not_called()
    batch, = _progress(tmp_path)["batches"]
    assert batch["exit_code"] == 75
    assert batch["targets"][0]["slug"] == "toi-100-01"
    assert recovery.record_batch_outcome.call_args.args[3:] == (batch["targets"], ["toi-101-01"])


def test_failure_diagnostics_include_both_streams(tmp_path, recovery, capsys):
    _seed_ledger(tmp_path, "toi-100-01")
    recovery.batch_result.side_effect = None
    recovery.batch_result.return_value = subprocess.CompletedProcess(
        [], 1, "o" * 600 + " stdout delivery detail", "e" * 600 + " stderr traceback detail",
    )

    assert driver.main(["--once"]) == 1

    batch, = _progress(tmp_path)["batches"]
    stderr = capsys.readouterr().err
    for detail in ("stdout delivery detail", "stderr traceback detail"):
        assert detail in stderr
        assert detail in batch["stderr_tail"]
    recovery.record_batch_outcome.assert_not_called()


@pytest.mark.parametrize("interrupted", ["changed-recipe", "empty-plan", "pre-plan"])
def test_retires_obsolete_cycle_before_launch(tmp_path, recovery, interrupted):
    from cygnus.tier import Cycle

    _seed_ledger(tmp_path, "toi-100-01")
    queue = f"state/staged/{CYCLE}/target_queue.csv"
    recipe = tmp_path / f"state/staged/{CYCLE}/t1_recovery_small.yaml"
    recipe.parent.mkdir(parents=True)
    recipe.write_text(f"queue: {queue}\n")
    recipe_sha256 = sha256_file(recipe) if interrupted == "empty-plan" else "old recipe digest"
    targets = {"toi-101-01": {}} if interrupted == "changed-recipe" else None
    if interrupted == "empty-plan":
        targets = {}
    cycle_dir, run_dir, capsule = _seed_cycle(tmp_path, recipe_sha256, targets=targets)

    def launch(cmd, **options):
        assert not cycle_dir.exists()
        assert not run_dir.exists()
        assert not capsule.exists()
        archive, = (tmp_path / "state/interrupted_stale").iterdir()
        assert (archive / "cycle/CYCLE.json").is_file()
        if targets is not None:
            assert json.loads((archive / run_dir.name / "PLAN.json").read_text())["targets"] == targets
            assert (archive / "handback/HANDBACK.json").is_file()
        Cycle(tmp_path, CYCLE).open(recipe.relative_to(tmp_path).as_posix(), "cloud-agent", sha256_file(recipe))
        return _result(cmd, counts={"T2": 1})

    recovery.batch_result.side_effect = launch
    assert driver.main(["--once"]) == 0
    assert _progress(tmp_path)["processed_targets"] == 1


@pytest.mark.parametrize("guard", ["matching", "done", "location", "flat-spool", "job", "receipt"])
def test_preserves_resumable_or_delivered_cycles(tmp_path, guard):
    recipe = tmp_path / "staged.yaml"
    recipe.write_text("queue: queue.csv\n")
    digest = sha256_file(recipe) if guard == "matching" else "old digest"
    cycle, run_dir, capsule = _seed_cycle(tmp_path, digest, targets={"toi-100-01": {}}, delivered=guard == "done")
    spool = tmp_path / "state/delivery_spool"
    if guard == "location":
        atomic_write_json(capsule / "LOCATION.json", {"id": LOCATION})
    elif guard == "flat-spool":
        atomic_write_json(spool / f"{capsule.name}.json", {})
    elif guard == "job":
        atomic_write_json(spool / "jobs/hash/JOB.json", {"capsule": capsule.name})
    elif guard == "receipt":
        atomic_write_json(spool / "delivered/hash.json", {"ingest": {"id": capsule.name}})

    assert driver._retire_mismatched_cycle(tmp_path, CYCLE, recipe) is False
    assert all(path.is_dir() for path in (cycle, run_dir, capsule))
    assert not (tmp_path / "state/interrupted_stale").exists()


@pytest.mark.parametrize(("stdout", "stderr"), [("no targets", ""), ("", "No target selected for cycle")])
def test_empty_plan_records_incomplete_attempt_without_a_batch(tmp_path, recovery, stdout, stderr):
    _seed_ledger(tmp_path, "toi-100-01")
    recovery.batch_result.side_effect = None
    recovery.batch_result.return_value = subprocess.CompletedProcess([], 1, stdout, stderr)

    assert driver.main(["--once"]) == 0

    assert _progress(tmp_path)["batches"] == []
    assert recovery.discover_t1_targets.call_count == 2
    ledger = recovery.load_ledger(tmp_path / "state/t1_recovery_ledger.json")
    assert ledger["outcomes"] == [{"cycle": CYCLE, "attempted_slugs": ["toi-100-01"], "targets": [],
                                   "incomplete": ["toi-100-01"], "max_attempts": 3}]


@pytest.mark.parametrize("freeze_all", [False, True])
def test_empty_plan_retires_cycle_and_rechecks_claims_before_backoff(tmp_path, monkeypatch, freeze_all):
    from cygnus import t1_recovery

    monkeypatch.setattr(driver, "ROOT", tmp_path)
    queue = tmp_path / "campaigns/sweep/queue.csv"
    queue.parent.mkdir(parents=True)
    queue.write_text("name,tic\nTOI-100.01,1\nTOI-101.01,2\n")
    atomic_write_json(tmp_path / "state/sweep_1000_progress.json", {
        "schema": "cygnus.sweep_progress/1", "batches": [{
            "cycle": "sweep-v7-b01", "exit_code": 0, "finished_utc": "2026-11-29T12:00:00Z",
            "targets": [{"slug": f"toi-{i}-01", "tier": "T1"} for i in (100, 101)],
        }],
    })

    def launch(args, recipe, cycle):
        assert cycle == CYCLE
        _seed_cycle(tmp_path, sha256_file(recipe), targets={})
        (tmp_path / "campaigns/toi-100-01.yaml").touch()
        if freeze_all:
            (tmp_path / "campaigns/toi-101-01.yaml").touch()
        return subprocess.CompletedProcess([], 1, "", "no target selected")

    launch_batch = Mock(side_effect=launch)
    def stop_at_idle_poll(_seconds):
        if wait.call_count == 2:
            driver._request_stop(signal.SIGTERM, None)

    wait = Mock(side_effect=stop_at_idle_poll)
    monkeypatch.setattr(driver, "_launch_batch", launch_batch)
    monkeypatch.setattr(driver, "_wait", wait)
    assert driver.main(["--queue", str(queue), "--recipe", str(RECIPE)]) == 0
    launch_batch.assert_called_once()
    assert wait.call_count == 2
    archive, = (tmp_path / "state/interrupted_stale").iterdir()
    assert (archive / "cycle/CYCLE.json").is_file()
    assert (archive / Path(CAPSULE).name / "PLAN.json").is_file()
    assert not (tmp_path / "state/tier_cycles" / CYCLE).exists()

    entries = t1_recovery.load_ledger(tmp_path / "state/t1_recovery_ledger.json")["targets"]
    frozen, other = entries["toi-100-01"], entries["toi-101-01"]
    assert (frozen["status"], frozen["attempts"], frozen["next_retry_utc"]) == ("skipped_frozen", 0, None)
    if freeze_all:
        assert (other["status"], other["attempts"], other["next_retry_utc"]) == ("skipped_frozen", 0, None)
    else:
        assert (other["status"], other["attempts"], other["recovery_cycle"]) == ("pending", 1, CYCLE)
        assert datetime.fromisoformat(other["next_retry_utc"]) - datetime.fromisoformat(
            other["last_attempt_utc"],
        ) == timedelta(hours=6)
    assert _progress(tmp_path)["batches"] == []


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_stop_signal_finishes_the_current_batch(tmp_path, recovery, sig):
    _seed_ledger(tmp_path, "toi-100-01", "toi-101-01")
    previous_handler = signal.getsignal(sig)

    def run(cmd, **kwargs):
        if sys.platform != "win32":
            assert kwargs["start_new_session"]
        signal.raise_signal(sig)
        return _result(cmd, counts={"T2": 1})

    recovery.batch_result.side_effect = run

    assert driver.main(["--batch-size", "1"]) == 0

    assert signal.getsignal(sig) == previous_handler
    driver.subprocess.Popen.assert_called_once()
    driver._wait.assert_not_called()
    assert _progress(tmp_path)["processed_targets"] == 1
    ledger = recovery.load_ledger(tmp_path / "state/t1_recovery_ledger.json")
    assert ledger["due"] == [{"slug": "toi-101-01"}]
    assert ledger["outcomes"][0]["attempted_slugs"] == ["toi-100-01"]


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_stop_signal_wakes_poll_wait(monkeypatch, sig):
    monkeypatch.setattr(driver, "_STOP_EVENT", threading.Event())
    entered = threading.Event()
    original_wait = driver._STOP_EVENT.wait

    def wait_for_stop(timeout):
        entered.set()
        return original_wait(timeout)

    monkeypatch.setattr(driver._STOP_EVENT, "wait", wait_for_stop)
    waiter = threading.Thread(target=driver._wait, args=(60,), daemon=True)
    previous_handler = signal.signal(sig, driver._request_stop)
    try:
        waiter.start()
        assert entered.wait(timeout=1)
        signal.raise_signal(sig)
        waiter.join(timeout=1)
        assert not waiter.is_alive()
    finally:
        driver._STOP_EVENT.set()
        waiter.join(timeout=1)
        signal.signal(sig, previous_handler)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process group signals")
@pytest.mark.parametrize("needs_kill", [False, True])
def test_shutdown_forwards_term_to_child_group_and_bounds_wait(tmp_path, recovery, monkeypatch, needs_kill):
    _seed_ledger(tmp_path, "toi-100-01", "toi-101-01")
    terminate = Mock()
    monkeypatch.setattr(driver.os, "killpg", terminate)
    proc = MagicMock(pid=1234, returncode=None)
    proc.__enter__.return_value = proc

    def wait_for_process(*, timeout=None):
        if timeout == 0.5:
            signal.raise_signal(signal.SIGINT)
            raise subprocess.TimeoutExpired([], timeout)
        if timeout == 10 and needs_kill:
            raise subprocess.TimeoutExpired([], timeout)
        proc.returncode = -signal.SIGKILL if needs_kill else -signal.SIGTERM
        return proc.returncode

    proc.wait.side_effect = wait_for_process
    driver.subprocess.Popen.side_effect = None
    driver.subprocess.Popen.return_value = proc
    assert driver.main(["--batch-size", "1"]) == 0

    assert driver.subprocess.Popen.call_args.kwargs["start_new_session"] is True
    expected_signals = [call(proc.pid, signal.SIGTERM)]
    expected_waits = [call(timeout=0.5), call(timeout=10)]
    if needs_kill:
        expected_signals.append(call(proc.pid, signal.SIGKILL))
        expected_waits.append(call())
    assert terminate.call_args_list == expected_signals
    assert proc.wait.call_args_list == expected_waits
    driver.subprocess.Popen.assert_called_once()
    driver._wait.assert_not_called()
    recovery.record_batch_outcome.assert_not_called()
    assert _progress(tmp_path)["batches"] == []


@pytest.mark.parametrize("child_error", [False, True])
def test_clears_active_workers_at_startup_and_shutdown(tmp_path, recovery, child_error):
    _seed_ledger(tmp_path, "toi-100-01")
    workers = tmp_path / "workers.json"
    previous_events = [{"cycle": "previous", "stage": "deliver"}]
    finished_events = [*previous_events, {"cycle": CYCLE, "stage": "screen"}]
    atomic_write_json(workers, {"workers": [{"cycle": "previous"}], "recent_events": previous_events})

    def launch(cmd, **options):
        assert json.loads(workers.read_text()) == {"workers": [], "recent_events": previous_events}
        atomic_write_json(workers, {"workers": [{"cycle": CYCLE}], "recent_events": finished_events})
        if child_error:
            raise RuntimeError("child stopped")
        return _result(cmd, counts={"T2": 1})

    recovery.batch_result.side_effect = launch
    args = ["--once", "--live-workers-file", str(workers)]
    if child_error:
        with pytest.raises(RuntimeError, match="child stopped"):
            driver.main(args)
    else:
        assert driver.main(args) == 0
    assert json.loads(workers.read_text()) == {"workers": [], "recent_events": finished_events}


@pytest.mark.parametrize("contents", [None, "{", "[]"])
def test_clear_workers_skips_missing_or_invalid_state(tmp_path, contents):
    workers = tmp_path / "workers.json"
    if contents is not None:
        workers.write_text(contents)
    driver._clear_active_workers(workers)
    assert (workers.read_text() if workers.exists() else None) == contents


def test_child_retires_stale_cycle_and_clears_delivery_lane_on_error(tmp_path, recovery, monkeypatch):
    from cygnus import cloud, tier

    cycle = "t1-recovery-v7-b01"
    monkeypatch.setenv("CYGNUS_LIVE_CYCLE", cycle)
    retire = Mock()
    telemetry = Mock()
    deliver = Mock(side_effect=RuntimeError("delivery stopped"))
    monkeypatch.setattr(driver.sweep, "_retire_stale_cycle", retire)
    monkeypatch.setattr(cloud, "_emit_worker_event", telemetry)
    monkeypatch.setattr(tier, "deliver_handback", deliver)

    def tier_main(argv):
        retire.assert_called_once_with(tmp_path, cycle)
        assert argv == ["auto", "staged.yaml"]
        tier.deliver_handback(tmp_path, tmp_path / CAPSULE, env="cloud-agent")

    monkeypatch.setattr(tier, "main", tier_main)
    with pytest.raises(RuntimeError, match="delivery stopped"):
        driver._run_batch(["auto", "staged.yaml"])

    assert tier.deliver_handback is deliver
    assert [call.args for call in telemetry.call_args_list] == [
        (tmp_path, 0, cycle, "deliver"), (tmp_path, 0, cycle, None),
    ]


def test_sweep_retire_stale_cycle_preserves_nested_spool_job(tmp_path, monkeypatch):
    from cygnus import cloud

    cycle = "t1-recovery-v7-b01"
    plan_id = "cloud-0123456789abcdef"
    plan_path = tmp_path / "state/cloud_runs" / plan_id / "PLAN.json"
    plan_path.parent.mkdir(parents=True)
    plan_path.write_text(json.dumps({"id": plan_id, "targets": {"toi-1": {}}}), encoding="utf-8")
    cycle_dir = tmp_path / "state/tier_cycles" / cycle
    cycle_dir.mkdir(parents=True)
    (cycle_dir / "CYCLE.json").write_text(
        json.dumps({"name": cycle, "steps": {"plan": {"state": "done", "plan": f"state/cloud_runs/{plan_id}/PLAN.json"}}}),
        encoding="utf-8",
    )
    handback_dir = tmp_path / "docs/handbacks" / plan_id
    handback_dir.mkdir(parents=True)
    job_dir = tmp_path / "state/delivery_spool/jobs/job-001"
    job_dir.mkdir(parents=True)
    (job_dir / "JOB.json").write_text(json.dumps({"capsule": plan_id}), encoding="utf-8")
    monkeypatch.setattr(
        cloud, "load_plan",
        lambda _root, _path: (_ for _ in ()).throw(ValueError("source queue changed; create a new plan")),
    )

    assert driver.sweep._retire_stale_cycle(tmp_path, cycle) is False
    assert cycle_dir.is_dir() and plan_path.is_file() and handback_dir.is_dir()
