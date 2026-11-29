"""Offline contracts for discovering, retrying, and tracking T1 targets."""
from __future__ import annotations

import codecs
import csv
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from cygnus import cloud, fileio
from cygnus.multi.scaffold import read_queue, slug_for
from cygnus.t1_recovery import (
    LEDGER_SCHEMA,
    _completed_batches,
    discover_t1_targets,
    load_ledger,
    record_batch_outcome,
    save_ledger,
    select_due_batch,
    stage_recovery_batch,
)

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
RECIPE = Path(__file__).resolve().parents[1] / "cloud/t1_recovery_small.yaml"


def utc(stamp):
    return stamp.isoformat().replace("+00:00", "Z")


def target(name, tier="T1", **fields):
    return {"slug": slug_for(name), "name": name, "tic": 1234, "tier": tier, **fields}


def batch(cycle, *targets, finished=NOW, **fields):
    return {"cycle": cycle, "exit_code": 0, "finished_utc": utc(finished),
            "targets": list(targets), **fields}


def progress(path, *batches):
    path.write_text(json.dumps({"schema": "cygnus.sweep_progress/1", "batches": batches}), encoding="utf-8")
    return path


def queue(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def test_recovery_recipe_matches_small_container_budget():
    recipe = yaml.safe_load(RECIPE.read_text(encoding="utf-8"))
    assert recipe == {
        "schema": "cygnus.cloud/1", "queue": "campaigns/tess-sweep-1000/target_queue.csv",
        "limit": 5, "max_tier": "T2", "allow_prior_plans": True, "source_max_age_hours": 168,
        "max_source_queries": 30, "retries": 1,
        "budget": {"scratch_mb": 1024, "min_free_mb": 512, "stage_seconds": 1200, "run_seconds": 7200},
        "null_params": {"n_null": 300, "n_inject": 100, "min_n": 100},
    }
    assert cloud.normalize_config(recipe)["allow_prior_plans"] is True


@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
def test_allow_prior_plans_requires_a_boolean(value):
    with pytest.raises(ValueError, match="allow_prior_plans"):
        cloud.normalize_config({"schema": "cygnus.cloud/1", "queue": "queue.csv", "max_tier": "T2",
                                "allow_prior_plans": value})


@pytest.mark.parametrize("allow_prior_plans", [None, False, True])
def test_planning_only_bypasses_prior_plans(tmp_path, monkeypatch, allow_prior_plans):
    monkeypatch.delenv("CYGNUS_SHARD_INDEX", raising=False)
    monkeypatch.delenv("CYGNUS_SHARD_TOTAL", raising=False)
    names = ["TOI-111.01", "TOI-111.01", "TOI-224.01", "TOI-333.01",
             "TOI-444.01", "TOI-555.01", "TOI-666.01", "TOI-777.01"]
    queue(tmp_path / "queue.csv", ("name", "tic", "rank", "ra_deg", "dec_deg", "t0_bjd"),
          [(name, i, i, 10, -20, 2459000) for i, name in enumerate(names, start=1)])
    prior = tmp_path / "state/cloud_runs/earlier/PLAN.json"
    prior.parent.mkdir(parents=True)
    prior.write_text(json.dumps({"targets": {"toi-111-01": {}}}), encoding="utf-8")
    campaign = tmp_path / "campaigns"
    for relative in ("toi-333-01.yaml", "toi-444-01/REJECTION.md", "toi-555-01.yaml", "toi-666-01/REJECTION.md"):
        path = campaign / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "campaigns/toi-555-01.yaml", "campaigns/toi-666-01/REJECTION.md"],
                   cwd=tmp_path, check=True)
    (campaign / "toi-555-01.yaml").unlink()
    (campaign / "toi-666-01/REJECTION.md").unlink()
    subprocess.run(["git", "config", "core.sparseCheckout", "true"], cwd=tmp_path, check=True)
    config = {"schema": "cygnus.cloud/1", "queue": "queue.csv", "max_tier": "T2"}
    if allow_prior_plans is not None:
        config["allow_prior_plans"] = allow_prior_plans
    refreshed = []

    def refresh(row):
        refreshed.append(row["name"])
        return {**row, "catalogue_query": "offline exact-row fixture", "catalogue_retrieved_utc": utc(NOW)}

    plan = cloud.make_plan(tmp_path, config, refresh=refresh)
    assert plan["config"]["allow_prior_plans"] is bool(allow_prior_plans)
    assert refreshed == (["TOI-111.01"] if allow_prior_plans else []) + ["TOI-777.01"]
    assert list(plan["targets"]) == [slug_for(name) for name in refreshed]
    assert [row["state"] for row in plan["selection"]] == (
        ["selected" if allow_prior_plans else "excluded"] + ["excluded"] * 6 + ["selected"])


def test_ledger_creation_roundtrip_and_atomic_replacement(tmp_path, monkeypatch):
    path = tmp_path / "state" / "recovery.json"
    ledger = load_ledger(path)
    assert ledger == {"schema": "cygnus.t1_recovery_ledger/1", "targets": {}}
    assert not path.exists()
    save_ledger(path, ledger)
    previous = path.read_text(encoding="utf-8")
    ledger["targets"]["toi-1-01"] = {"status": "pending", "attempts": 2}

    def fail_replace(source, destination):
        assert Path(source).parent == path.parent
        assert Path(source).suffix == ".tmp"
        assert Path(destination) == path
        assert path.read_text(encoding="utf-8") == previous
        assert json.loads(Path(source).read_text(encoding="utf-8")) == ledger
        raise OSError("replace failed")

    with monkeypatch.context() as patches:
        patches.setattr(fileio.os, "replace", fail_replace)
        with pytest.raises(OSError, match="replace failed"):
            save_ledger(path, ledger)
    assert path.read_text(encoding="utf-8") == previous
    assert list(path.parent.iterdir()) == [path]
    assert save_ledger(path, ledger) is None
    assert load_ledger(path) == ledger


@pytest.mark.parametrize("contents", ["{", "[]", '{"schema": "other", "targets": {}}',
                                     '{"schema": "cygnus.t1_recovery_ledger/1", "targets": []}'])
def test_invalid_ledger_fails_without_resetting_state(tmp_path, contents):
    path = tmp_path / "ledger.json"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        load_ledger(path)
    assert path.read_text(encoding="utf-8") == contents


def test_discovery_filters_progress_and_marks_frozen_and_unlisted_targets(tmp_path):
    queue_path = queue(tmp_path / "campaigns/sweep/queue.csv", ("name", "tic"),
                       [(name, 1234) for name in ("TOI 123.01", "TOI-224.01", "TOI-300.01", "TOI-400.01")])
    (tmp_path / "campaigns/toi-300-01.yaml").touch()
    rejection = tmp_path / "campaigns/toi-400-01/REJECTION.md"
    rejection.parent.mkdir()
    rejection.touch()
    good = progress(tmp_path / "progress.json",
                    batch("sweep-001", target("TOI-123.01"), target("TOI-224.01"), target("TOI-300.01"),
                          target("TOI-400.01"), target("TOI-500.01"), target("TOI-501.01", "T2"),
                          target("TOI-502.01", status="incomplete"), target("TOI-503.01"),
                          handback="docs/handbacks/source", location="Cygnus/batches/source",
                          incomplete=["toi-503-01"]),
                    batch("sweep-002", target("TOI-504.01"), exit_code=1),
                    batch("t1-recovery-001", target("TOI-505.01")))
    invalid = tmp_path / "truncated.json"
    invalid.write_text("{", encoding="utf-8")
    unrelated = tmp_path / "other.json"
    unrelated.write_text(json.dumps({"schema": "other", "batches": [batch("other", target("TOI-506.01"))]}),
                         encoding="utf-8")
    paths = [tmp_path / "missing.json", invalid, good, unrelated]
    ledger = load_ledger(tmp_path / "ledger.json")

    assert discover_t1_targets(paths, queue_path, ledger, now_utc=NOW) == 5
    assert {slug: entry["status"] for slug, entry in ledger["targets"].items()} == {
        "toi-123-01": "pending", "toi-224-01": "skipped_frozen", "toi-300-01": "skipped_frozen",
        "toi-400-01": "skipped_frozen", "toi-500-01": "skipped_missing_queue",
    }
    assert ledger["targets"]["toi-123-01"] == {
        "slug": "toi-123-01", "name": "TOI-123.01", "tic": 1234, "source_cycle": "sweep-001",
        "source_handback": "docs/handbacks/source", "source_location": "Cygnus/batches/source",
        "discovered_utc": utc(NOW), "status": "pending", "attempts": 0, "last_attempt_utc": None,
        "next_retry_utc": None, "final_tier": None, "recovery_cycle": None,
        "recovery_handback": None, "recovery_location": None, "queue_row_found": True,
    }
    assert ledger["targets"]["toi-500-01"]["queue_row_found"] is False
    assert ledger["targets"]["toi-224-01"]["queue_row_found"] is True
    assert [entry["slug"] for entry in select_due_batch(ledger, now_utc=NOW)] == ["toi-123-01"]


def test_discovery_closes_pending_retries_newly_frozen_without_new_targets(tmp_path, monkeypatch):
    names = ("TOI-123.01", "TOI-300.01", "TOI-400.01", "TOI-500.01", "TOI-600.01")
    queue_path = queue(tmp_path / "campaigns/sweep/queue.csv", ("name",), [(name,) for name in names])
    source = progress(tmp_path / "progress.json", batch("sweep-b01", *(target(name) for name in names)))
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([source], queue_path, ledger, now_utc=NOW) == 5

    entries = ledger["targets"]
    retry = utc(NOW + timedelta(hours=6))
    for entry in entries.values():
        entry.update(attempts=1, next_retry_utc=retry)
    entries["toi-500-01"].update(status="recovered", next_retry_utc=None)
    monkeypatch.setattr(cloud, "FROZEN", cloud.FROZEN | {"toi-123-01", "toi-500-01"})
    (tmp_path / "campaigns/toi-300-01.yaml").touch()
    rejection = tmp_path / "campaigns/toi-400-01/REJECTION.md"
    rejection.parent.mkdir()
    rejection.touch()

    queue_path.unlink()
    assert discover_t1_targets([source], queue_path, ledger, now_utc=NOW) == 0
    for slug in ("toi-123-01", "toi-300-01", "toi-400-01"):
        assert (entries[slug]["status"], entries[slug]["next_retry_utc"], entries[slug]["attempts"]) == (
            "skipped_frozen", None, 1,
        )
    assert entries["toi-500-01"]["status"] == "recovered"
    assert entries["toi-600-01"]["status"] == "pending"
    assert entries["toi-600-01"]["next_retry_utc"] == retry


def test_completed_batches_keep_latest_cycle_row_even_when_files_arrive_out_of_order(tmp_path):
    stale = batch("sweep-b01", target("TOI-101.01"), finished=NOW - timedelta(hours=1))
    newest = batch("sweep-b01", target("TOI-102.01"), exit_code=75, counts={"T1": 1})
    tie = batch("sweep-b02", target("TOI-103.01"))
    last_tie = batch("sweep-b02", target("TOI-104.01"))
    current = progress(tmp_path / "current.json", newest, tie)
    later_received = progress(tmp_path / "later-received.json", stale, last_tie)
    assert list(_completed_batches([current, later_received])) == [(NOW, newest), (NOW, last_tie)]

    queue_path = queue(tmp_path / "queue.csv", ("name",), [(f"TOI-{i}.01",) for i in range(101, 105)])
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([current, later_received], queue_path, ledger, now_utc=NOW) == 2
    assert set(ledger["targets"]) == {"toi-102-01", "toi-104-01"}


def test_completed_batches_admit_partial_results_and_ignore_outage_only_rows(tmp_path):
    counts = batch("sweep-b01", exit_code=75, counts={"T1": 1, "incomplete": 2})
    targets = batch("sweep-b02", target("TOI-101.01"), target("TOI-102.01"), exit_code=75,
                    incomplete=["toi-102-01"])
    handback = batch("sweep-b03", exit_code=75, handback="docs/handbacks/cloud-0123456789abcdef")
    outage = batch("sweep-b04", exit_code=75, counts={"T1": 0, "incomplete": 3})
    later_outage = batch("sweep-b02", exit_code=75, counts={"incomplete": 2}, finished=NOW + timedelta(hours=1))
    source = progress(tmp_path / "progress.json", counts, targets, handback, outage, later_outage)
    assert list(_completed_batches([source])) == [(NOW, row) for row in (counts, targets, handback)]

    queue_path = queue(tmp_path / "queue.csv", ("name",), [("TOI-101.01",), ("TOI-102.01",)])
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([source], queue_path, ledger, now_utc=NOW) == 1
    assert list(ledger["targets"]) == ["toi-101-01"]


def test_discovery_respects_sweep_timestamps_and_preserves_retry_history(tmp_path):
    names = ("TOI-111.01", "TOI-222.01", "TOI-333.01", "TOI-444.01")
    queue_path = queue(tmp_path / "queue.csv", ("name",), [(name,) for name in names])
    original = progress(tmp_path / "original.json", batch("original", *(target(name) for name in names)))
    old = progress(tmp_path / "old.json", batch("earlier", target(names[2], "T0"),
                                               finished=NOW - timedelta(hours=1)))
    new = progress(tmp_path / "new.json",
                   batch("later", target(names[0], "T2"), target(names[1], "T3"), target(names[2], tic=9999),
                         target(names[3], "closed"), finished=NOW + timedelta(hours=1)))
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([old, original], queue_path, ledger, now_utc=NOW) == 4
    entries = ledger["targets"]
    entries["toi-111-01"].update(attempts=2, next_retry_utc=utc(NOW + timedelta(days=1)))
    entries["toi-222-01"].update(status="recovered", attempts=1, final_tier="T0", recovery_cycle="retry-1")
    entries["toi-444-01"].update(status="exhausted", attempts=3, final_tier="T1")

    assert discover_t1_targets([new, original, old], queue_path, ledger, now_utc=NOW) == 0
    assert entries["toi-111-01"]["status"] == "recovered"
    assert entries["toi-111-01"]["final_tier"] == "T2"
    assert entries["toi-111-01"]["next_retry_utc"] is None
    assert entries["toi-111-01"]["attempts"] == 2
    assert entries["toi-222-01"]["final_tier"] == "T0"
    assert entries["toi-222-01"]["recovery_cycle"] == "retry-1"
    assert entries["toi-333-01"]["status"] == "pending"
    assert entries["toi-333-01"]["source_cycle"] == "original"
    assert entries["toi-333-01"]["tic"] == 1234
    assert entries["toi-444-01"]["status"] == "exhausted"
    assert entries["toi-444-01"]["attempts"] == 3

    fresh = load_ledger(tmp_path / "fresh.json")
    assert discover_t1_targets([new, old, original, original], queue_path, fresh, now_utc=NOW) == 1
    assert list(fresh["targets"]) == ["toi-333-01"]
    assert fresh["targets"]["toi-333-01"]["source_cycle"] == "original"


def test_discovery_resolves_existing_target_when_only_newer_source_is_available(tmp_path):
    name = "TOI-123.01"
    queue_path = queue(tmp_path / "queue.csv", ("name",), [(name,)])
    original = progress(tmp_path / "original.json", batch("original", target(name)))
    older = progress(tmp_path / "older.json", batch("older", target(name, "T2"),
                                                   finished=NOW - timedelta(hours=2)))
    newer = progress(tmp_path / "newer.json", batch("newer", target(name, "T2"),
                                                   finished=NOW + timedelta(hours=2)))
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([original], queue_path, ledger, now_utc=NOW) == 1
    assert discover_t1_targets([older], queue_path, ledger, now_utc=NOW) == 0
    assert ledger["targets"]["toi-123-01"]["status"] == "pending"
    assert discover_t1_targets([newer], queue_path, ledger, now_utc=NOW) == 0
    assert ledger["targets"]["toi-123-01"]["status"] == "recovered"


def test_due_order_filters_time_and_status_and_applies_limit():
    def entry(slug, attempts=0, discovered=NOW, retry=None, status="pending"):
        return {"slug": slug, "attempts": attempts, "discovered_utc": utc(discovered),
                "next_retry_utc": retry, "status": status}

    rows = [entry("last", 1, NOW - timedelta(days=2)), entry("b"), entry("a"),
            entry("earlier", discovered=NOW - timedelta(days=1)),
            entry("exactly-due", 1, retry="2026-11-29T07:00:00-05:00"),
            entry("future", retry=utc(NOW + timedelta(seconds=1))),
            *(entry(status, status=status) for status in
              ("recovered", "exhausted", "skipped_frozen", "skipped_missing_queue"))]
    ledger = {"targets": {row["slug"]: row for row in rows}}
    assert [row["slug"] for row in select_due_batch(ledger, now_utc=NOW)] == [
        "earlier", "a", "b", "last", "exactly-due"]
    assert [row["slug"] for row in select_due_batch(ledger, limit=2, now_utc=NOW)] == ["earlier", "a"]
    assert select_due_batch(ledger, limit=0, now_utc=NOW) == []


def test_staging_keeps_csv_columns_and_values_in_entry_order(tmp_path):
    header = ["rank", "name", "note, remapped", "tic", "tail"]
    rows = [["1", "TOI-123.01", "comma, and a \"quote\"", "01", ""],
            ["2", "TOI 456.01", "first\r\nsecond", "002", "α"],
            ["3", "TOI 123.01", "duplicate", "03", ""],
            ["4", "TOI-789.01", "not selected", "04", ""]]
    raw_header = b'"rank","name","note, remapped","tic","tail"\n'
    queue_path = queue(tmp_path / "queue.csv", header, rows)
    _, data = queue_path.read_bytes().split(b"\n", 1)
    queue_path.write_bytes(raw_header + data)
    base = yaml.safe_load(RECIPE.read_text(encoding="utf-8"))
    base["allow_prior_plans"] = False
    recipe_path = tmp_path / "base.yaml"
    recipe_path.write_text(yaml.safe_dump(base), encoding="utf-8")
    cycle = "t1-recovery-001"
    staged_recipe, staged_csv = stage_recovery_batch(
        tmp_path, cycle, recipe_path, queue_path,
        [{"slug": "toi-456-01"}, {"slug": "toi-missing"}, {"slug": "toi-123-01"}])

    assert staged_recipe == tmp_path / "state/t1_recovery_queues/t1-recovery-001.yaml"
    assert staged_csv == tmp_path / "state/t1_recovery_queues/t1-recovery-001.csv"
    assert staged_csv.read_bytes().startswith(raw_header)
    with staged_csv.open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == [header, rows[1], rows[0]]
    assert yaml.safe_load(staged_recipe.read_text(encoding="utf-8")) == {
        **base, "queue": "state/t1_recovery_queues/t1-recovery-001.csv", "limit": 2, "allow_prior_plans": True,
    }
    assert yaml.safe_load(recipe_path.read_text(encoding="utf-8")) == base


@pytest.mark.parametrize("header", [b'name,tic', b'"name","tic"', b'" name ","tic"'])
def test_bom_queue_discovers_targets_and_stages_planner_readable_csv(tmp_path, header):
    queue_path = tmp_path / "queue.csv"
    queue_path.write_bytes(codecs.BOM_UTF8 + header + b"\r\nTOI-123.01,42\r\n")
    source = progress(tmp_path / "progress.json", batch("sweep-b01", target("TOI-123.01")))
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([source], queue_path, ledger, now_utc=NOW) == 1
    entries = select_due_batch(ledger, now_utc=NOW)
    assert [row["slug"] for row in entries] == ["toi-123-01"]

    _, staged_csv = stage_recovery_batch(tmp_path, "t1-recovery-b01", RECIPE, queue_path, entries)
    assert not staged_csv.read_bytes().startswith(codecs.BOM_UTF8)
    assert read_queue(staged_csv) == [{"name": "TOI-123.01", "tic": "42"}]


@pytest.mark.parametrize(("cycle", "error"), [("../escape", "unsafe"), ("safe-cycle", "no matching queue rows")])
def test_staging_rejects_unsafe_ids_and_empty_matches(tmp_path, cycle, error):
    queue_path = queue(tmp_path / "queue.csv", ("name",), [("TOI-123.01",)])
    with pytest.raises(ValueError, match=error):
        stage_recovery_batch(tmp_path, cycle, RECIPE, queue_path, [{"slug": "missing"}])
    assert not (tmp_path / "state").exists()


def test_outcomes_record_tiers_provenance_and_first_retry():
    tiers = {"one": "T0", "two": "T2", "three": "T3", "closed": "closed", "still": "T1", "incomplete": "T1"}
    entries = {slug: {"attempts": 0, "status": "pending"} for slug in [*tiers, "missing", "unattempted"]}
    ledger = {"schema": LEDGER_SCHEMA, "targets": entries}
    cycle, handback, location = "t1-recovery-001", "docs/handbacks/cloud-test", "Cygnus/batches/test"
    summary = record_batch_outcome(
        ledger, cycle, [*tiers, "missing", "unknown"], [{"slug": slug, "tier": tier} for slug, tier in tiers.items()],
        ["incomplete"], handback=handback, location=location, now_utc=NOW)

    assert summary == {"recovered": 4, "still_t1": 1, "incomplete": 2, "exhausted": 0}
    assert entries["unattempted"] == {"attempts": 0, "status": "pending"}
    assert "unknown" not in entries
    for slug, entry in entries.items():
        if slug == "unattempted":
            continue
        assert entry["attempts"] == 1
        assert entry["last_attempt_utc"] == utc(NOW)
        assert entry["recovery_cycle"] == cycle
        assert entry["recovery_handback"] == handback
        assert entry["recovery_location"] == location
        if slug in {"one", "two", "three", "closed"}:
            assert entry["status"] == "recovered"
            assert entry["final_tier"] == tiers[slug]
            assert entry["next_retry_utc"] is None
        else:
            assert entry["status"] == "pending"
            assert entry["final_tier"] is None
            assert entry["next_retry_utc"] == utc(NOW + timedelta(hours=6))


def test_retry_backoff_and_default_exhaustion():
    entries = {slug: {"attempts": 0, "status": "pending"} for slug in ("still", "missing")}
    ledger = {"targets": entries}
    slugs = list(entries)
    targets = [{"slug": "still", "tier": "T1"}]
    after_first = NOW + timedelta(hours=6)
    after_second = after_first + timedelta(hours=24)
    record_batch_outcome(ledger, "first", slugs, targets, [], now_utc=NOW)
    assert all(entry["next_retry_utc"] == utc(after_first) for entry in entries.values())
    record_batch_outcome(ledger, "second", slugs, targets, [], now_utc=after_first)
    assert all(entry["next_retry_utc"] == utc(after_second) for entry in entries.values())
    assert record_batch_outcome(ledger, "third", slugs, targets, ["missing"], now_utc=after_second) == {
        "recovered": 0, "still_t1": 0, "incomplete": 0, "exhausted": 2,
    }
    for entry in entries.values():
        assert entry == {"attempts": 3, "status": "exhausted", "last_attempt_utc": utc(after_second),
                         "recovery_cycle": "third", "recovery_handback": None, "recovery_location": None,
                         "final_tier": "T1", "next_retry_utc": None}


def test_custom_retry_backoff_reuses_last_delay_and_keeps_reported_tier_on_exhaustion():
    entry = {"attempts": 2, "status": "pending"}
    ledger = {"targets": {"target": entry}}
    targets = [{"slug": "target", "tier": "ungraded"}]
    record_batch_outcome(ledger, "third", ["target"], targets, [], max_attempts=4, backoff_hours=(2,), now_utc=NOW)
    assert entry["next_retry_utc"] == utc(NOW + timedelta(hours=2))
    record_batch_outcome(ledger, "fourth", ["target"], targets, [], max_attempts=4, backoff_hours=(2,), now_utc=NOW)
    assert entry["status"] == "exhausted"
    assert entry["final_tier"] == "ungraded"


def test_discover_t1_targets_marks_sparse_checkout_tracked_campaign_frozen(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-b", "main", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    queue_path = queue(tmp_path / "campaigns/tess-sweep-1000/target_queue.csv", ("name",), [("TOI-999.01",)])
    claimed = tmp_path / "campaigns/toi-999-01.yaml"
    claimed.write_text("id: toi-999-01\n", encoding="utf-8")
    subprocess.run(["git", "add", "campaigns/"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.sparseCheckout", "true"], cwd=tmp_path, check=True)
    claimed.unlink()  # Tracked in git index, absent from sparse working tree

    source = progress(tmp_path / "progress.json", batch("sweep-1000-v7-b01", target("TOI-999.01")))
    ledger = load_ledger(tmp_path / "ledger.json")
    assert discover_t1_targets([source], queue_path, ledger, now_utc=NOW) == 1
    assert ledger["targets"]["toi-999-01"]["status"] == "skipped_frozen"
