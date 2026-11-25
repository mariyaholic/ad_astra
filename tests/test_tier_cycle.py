"""One-command tier cycles: ledgered, resumable, retried only when a failure is transient.

Synthetic stages stand in for native science; the archive and git boundaries are replaced.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_cloud_workflow import config, pool, refreshed, seed_stage


@pytest.mark.parametrize("marker", ["CI", "CODEX_CLOUD", "ANTIGRAVITY_ENV", "KUBERNETES_SERVICE_HOST", "CYGNUS_CLOUD"])
def test_detect_env_honors_colab_and_cloud_markers(marker, tmp_path, monkeypatch):
    from cygnus import tier

    is_dir = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda path: path != Path("/opt/antigravity") and is_dir(path))
    mount = tmp_path / "drive"
    assert tier.detect_env({}, colab_drive=mount) == "local"
    assert tier.detect_env({marker: "1"}, colab_drive=mount) == "cloud-agent"
    assert tier.detect_env({"COLAB_RELEASE_TAG": "runtime", marker: "1"}, colab_drive=mount) == "colab"
    mount.mkdir()
    assert tier.detect_env({marker: "1"}, colab_drive=mount) == "colab"
    monkeypatch.setattr(Path, "is_dir", lambda path: path == Path("/opt/antigravity"))
    assert tier.detect_env({}, colab_drive=tmp_path / "absent") == "cloud-agent"


def test_workers_respect_cpu_and_override(monkeypatch):
    from cygnus import tier

    monkeypatch.setattr(tier.os, "cpu_count", lambda: 64)
    assert tier.default_workers({}) == 4
    assert tier.default_workers({"CYGNUS_WORKERS": "bad"}) == 4
    assert tier.default_workers({"CYGNUS_WORKERS": "32"}) == 8
    assert tier.default_workers({"CYGNUS_WORKERS": "-1"}) == 1
    monkeypatch.setattr(tier.os, "cpu_count", lambda: 6)
    assert tier.resolve_workers(None, {}) == 3
    assert tier.resolve_workers("auto", {"CYGNUS_WORKERS": "7"}) == 7
    assert tier.resolve_workers("0") == 1
    assert tier.resolve_workers(99) == 8
    monkeypatch.setattr(tier.os, "cpu_count", lambda: None)
    assert tier.default_workers({}) == 1


def test_env_summary_is_available_offline(tmp_path, monkeypatch, capsys):
    import cygnus
    from cygnus import storage, tier

    python = tmp_path / ".venv" / ("Scripts/python.exe" if tier.os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setenv("CYGNUS_WORKERS", "6")
    monkeypatch.setattr(tier, "detect_env", lambda: "cloud-agent")
    monkeypatch.setattr(storage, "resolve_route", lambda: SimpleNamespace(label="test route"))
    monkeypatch.setattr(cygnus, "cache", SimpleNamespace(stats=lambda: {"entries": 2}), raising=False)
    assert tier.main(["--root", str(tmp_path), "env"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["detected_env"] == "cloud-agent"
    assert summary["python"] and "cpu_count" in summary
    assert summary["recommended_workers"] == 6 and summary["venv_ready"] is True
    assert summary["scratch"] == str(tmp_path / "scratch")
    assert summary["storage_route"] == "test route"
    assert summary["cache"] == {"entries": 2}

    def offline():
        raise OSError("offline")

    monkeypatch.setattr(storage, "resolve_route", offline)
    assert tier.env_summary(tmp_path)["storage_route"] is None
    assert tier.env_summary(tmp_path / "absent")["venv_ready"] is False


@pytest.fixture
def env(tmp_path, monkeypatch):
    from cygnus import cloud, handback, storage, targets, tier
    pool(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/STATUS.md").write_text("# Status\n")
    (tmp_path / "recipe.yaml").write_text(yaml.safe_dump(config(limit=1, max_tier="T0")))
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setattr(targets, "refresh_queue_target", lambda row, **kwargs: refreshed(row))
    monkeypatch.setattr(targets, "bulk_refresh_rows", lambda rows: lambda query: [], raising=False)
    monkeypatch.setattr(handback, "git_code_check", lambda repo: lambda commit, files=None: [])
    monkeypatch.setattr(storage, "resolve_route", lambda *a, **k: None)
    monkeypatch.setattr(tier, "preflight", lambda root, env: ([], [], {"checks": []}))
    calls = {"run": 0}

    def run_plan(root, plan):
        calls["run"] += 1
        out = seed_stage(cloud, root, plan, plan_cid(plan))
        from cygnus.fileio import atomic_write_json
        atomic_write_json(out / "SOURCE_ROW.json", plan["targets"][plan_cid(plan)])
        cloud.save_stage(root, plan, plan_cid(plan), "screen")
        return 0
    monkeypatch.setattr(cloud, "run_plan", run_plan)
    return tmp_path, tier, cloud, handback, calls


def plan_cid(plan):
    return next(iter(plan["targets"]))


def test_local_cycle_goes_from_recipe_to_verified_ingest_and_resumes(env, monkeypatch):
    root, tier, cloud, handback, calls = env
    assert tier.cycle(root, "recipe.yaml", env="local", name="pilot") == 0
    state = json.loads((root / "state/tier_cycles/pilot/CYCLE.json").read_text())
    assert all(state["steps"][s]["state"] in ("done", "skipped") for s in tier.STEPS)
    plan = state["steps"]["plan"]["plan"]
    hid = plan.split("/")[2]
    assert (root / "reports" / handback.report_slug(hid) / "sky_record.json").is_file()
    assert handback.check_imported(root) == []
    assert state["steps"]["cleanup"]["state"] == "skipped"       # local default keeps scratch
    monkeypatch.setattr(cloud, "make_plan", lambda *a, **k: pytest.fail("resume must reuse PLAN.json"))
    monkeypatch.setattr(cloud, "write_report", lambda *a, **k: pytest.fail("report was already written"))
    monkeypatch.setattr(handback, "pack", lambda *a, **k: pytest.fail("handback was already packed"))
    monkeypatch.setattr(tier, "deliver_handback", lambda *a, **k: pytest.fail("handback was already delivered"))
    assert tier.cycle(root, "recipe.yaml", env="local", name="pilot") == 0
    assert calls["run"] == 1
    journal = (root / "state/tier_cycles/pilot/JOURNAL.jsonl").read_text().splitlines()
    assert [json.loads(row)["step"] for row in journal].count("plan") == 1


@pytest.mark.parametrize("remove_handback", [False, True])
def test_drive_resume_rejects_a_handback_when_delivered_bytes_differ(env, monkeypatch, remove_handback):
    from cygnus import storage

    root, tier, _, handback, calls = env
    drive = root / "mounted/Cygnus"
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda: route)
    options = {"env": "local", "name": "repack", "deliver": "drive"}
    assert tier.cycle(root, "recipe.yaml", **options) == 0
    state = tier.Cycle(root, "repack")
    packed = root / state.step("report")["capsule"] / handback.HANDBACK_FILE
    delivery = state.step("deliver")
    remote = drive / delivery["location"] / handback.HANDBACK_FILE
    original_digest = delivery["handback_sha256"]
    assert tier.sha256_file(packed) == tier.sha256_file(remote) == original_digest

    packed_utc = "2099-01-01T00:00:00Z"
    if remove_handback:
        packed.unlink()
        monkeypatch.setattr(handback, "now_utc", lambda: packed_utc)
    else:
        claims = json.loads(packed.read_text())
        tier.atomic_write_json(packed, {**claims, "packed_utc": packed_utc})
        monkeypatch.setattr(handback, "pack", lambda *a, **k: pytest.fail("resume should reuse the verified handback"))
    assert tier.cycle(root, "recipe.yaml", **options) == 1

    assert calls["run"] == 1
    assert tier.sha256_file(packed) != original_digest
    assert tier.sha256_file(remote) == original_digest
    delivery = tier.Cycle(root, "repack").step("deliver")
    assert delivery["state"] == "blocked"
    assert "immutable upload refused" in delivery["error"]


def test_cloud_agent_without_a_drive_route_delivers_through_the_checkout_and_cleans_scratch(env):
    root, tier, _, _, _ = env
    assert tier.cycle(root, "recipe.yaml", env="cloud-agent", name="agent") == 0
    state = json.loads((root / "state/tier_cycles/agent/CYCLE.json").read_text())
    assert state["steps"]["deliver"]["mode"] == "git"
    assert state["steps"]["cleanup"]["state"] == "done"
    claims = json.loads((root / state["steps"]["report"]["capsule"] / "HANDBACK.json").read_text())
    assert claims["environment"] == "cloud-agent"
    assert not (root / "scratch/cloud" / claims["id"]).exists()


def test_drive_delivery_resumes_after_location_write_fails(env, monkeypatch):
    from cygnus import storage

    root, tier, cloud, handback, calls = env
    drive = root / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda **kwargs: route)
    copyfile = shutil.copyfile

    def fail_location_write(source, dest, **kwargs):
        if Path(source).name == "LOCATION.json" and Path(dest).is_relative_to(drive):
            raise OSError("could not write LOCATION.json")
        return copyfile(source, dest, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", fail_location_write)
    assert tier.cycle(root, "recipe.yaml", env="local", name="drive-retry", deliver="drive") == 1
    steps = tier.Cycle(root, "drive-retry").state["steps"]
    assert steps["pack"]["state"] == "done" and steps["deliver"]["state"] == "blocked"
    assert "LOCATION.json" in steps["deliver"]["error"]
    capsule = root / steps["report"]["capsule"]
    remote = drive / "colab_runs" / capsule.name
    packed = tier.sha256_file(capsule / handback.HANDBACK_FILE)
    assert tier.sha256_file(remote / handback.HANDBACK_FILE) == packed

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    monkeypatch.setattr(cloud, "write_report", lambda *a, **k: pytest.fail("report was already written"))
    monkeypatch.setattr(handback, "pack", lambda *a, **k: pytest.fail("handback was already packed"))
    assert tier.cycle(root, "recipe.yaml", env="local", name="drive-retry", deliver="drive") == 0
    assert calls["run"] == 1
    assert tier.sha256_file(capsule / handback.HANDBACK_FILE) == packed
    assert tier.sha256_file(remote / handback.HANDBACK_FILE) == packed
    assert (remote / "LOCATION.json").is_file()
    delivery = tier.Cycle(root, "drive-retry").step("deliver")
    assert delivery["state"] == "done" and "error" not in delivery


def test_transient_run_failure_is_retried_then_left_for_a_rerun(env, monkeypatch):
    from cygnus import storage

    root, tier, cloud, _, calls = env
    drive = root / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda **kwargs: route)
    sleeps = []

    def failing(root_, plan):
        calls["run"] += 1
        (tier.scratch_dir(f"cloud/{plan['id']}") / "input.csv").write_text("downloaded input\n")
        journal = cloud.plan_path(root_, plan).parent / "ATTEMPTS.jsonl"
        journal.parent.mkdir(parents=True, exist_ok=True)
        with journal.open("a") as stream:
            stream.write(json.dumps({"state": "failed", "error": "ReadTimeout: MAST timed out"}) + "\n")
        return 1
    good = cloud.run_plan
    monkeypatch.setattr(cloud, "run_plan", failing)
    assert tier.cycle(root, "recipe.yaml", env="cloud-agent", name="flaky", sleep=sleeps.append) == 75
    assert calls["run"] == 2 and sleeps == [30]
    state = tier.Cycle(root, "flaky")
    hid = Path(state.step("report")["capsule"]).name
    managed = root / "scratch/cloud" / hid
    assert managed.is_dir() and (managed / "input.csv").is_file()
    assert state.step("cleanup")["state"] == "skipped"
    partial = f"colab_runs/{hid}-partial-a2"
    assert state.step("deliver")["location"] == partial
    assert (drive / partial / "HANDBACK.json").is_file()
    assert not (drive / "colab_runs" / hid).exists()
    review = root / "review"
    assert tier._pull_location(review, partial, None, ingest=True)["ingest"]["id"] == hid

    monkeypatch.setattr(cloud, "run_plan", good)
    assert tier.cycle(root, "recipe.yaml", env="cloud-agent", name="flaky") == 0
    assert (drive / "colab_runs" / hid / "HANDBACK.json").is_file()
    assert not managed.exists()


def test_coverage_guard_is_not_retried_and_still_hands_back_an_honest_incomplete(env, monkeypatch):
    root, tier, cloud, _, calls = env

    def guarded(root_, plan):
        calls["run"] += 1
        journal = cloud.plan_path(root_, plan).parent / "ATTEMPTS.jsonl"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(json.dumps({"state": "failed", "error":
                                       "ValueError: T2 native null has no covered/measured defining event"}) + "\n")
        return 1
    monkeypatch.setattr(cloud, "run_plan", guarded)
    assert tier.cycle(root, "recipe.yaml", env="local", name="guard", sleep=lambda s: pytest.fail("retried")) == 0
    state = json.loads((root / "state/tier_cycles/guard/CYCLE.json").read_text())
    assert state["steps"]["run"]["state"] == "partial"
    assert state["steps"]["run"]["failure"]["class"] == "coverage_guard"
    capsule = root / state["steps"]["report"]["capsule"]
    claims = json.loads((capsule / "HANDBACK.json").read_text())
    assert {row["status"] for row in claims["targets"].values()} == {"incomplete"}


def test_cloud_agents_require_a_clean_preflight_but_local_tolerates_pip_check(tmp_path, monkeypatch):
    from cygnus import tier
    receipt = {"checks": [{"name": "pip_check", "passed": False, "detail": "gradio pin"},
                          {"name": "import:numpy", "passed": True, "detail": "imported"}]}
    monkeypatch.setattr(tier.runpy, "run_path", lambda path: {"preflight": lambda root: receipt})
    assert tier.preflight(tmp_path, "local")[:2] == ([], ["pip_check"])
    assert tier.preflight(tmp_path, "cloud-agent")[:2] == (["pip_check"], [])


def test_changed_recipe_under_the_same_cycle_name_is_refused(env):
    root, tier, _, _, _ = env
    assert tier.cycle(root, "recipe.yaml", env="local", name="fixed") == 0
    (root / "recipe.yaml").write_text(yaml.safe_dump(config(limit=2, max_tier="T0")))
    with pytest.raises(SystemExit, match="different recipe"):
        tier.cycle(root, "recipe.yaml", env="local", name="fixed")


@pytest.mark.parametrize("change", ["path", "content", "added", "dropped"])
def test_cycle_resume_requires_the_same_acquisition(env, monkeypatch, change):
    from cygnus import cloud_scout

    root, tier, _, _, _ = env
    (root / "A.json").write_text("{}\n")
    (root / "B.json").write_text("{}\n")
    monkeypatch.setattr(cloud_scout, "bridge_config", lambda root, config, path: config)
    cmd = ["--root", str(root), "cycle", "recipe.yaml", "--env", "local", "--name", "acquired"]
    original = [] if change == "added" else ["--acquisition", "./A.json"]
    assert tier.main(cmd + original) == 0
    state = tier.Cycle(root, "acquired").state
    if original:
        assert state["acquisition"] == "A.json"
        assert state["acquisition_sha256"] == tier.sha256_file(root / "A.json")
    else:
        assert "acquisition" not in state and "acquisition_sha256" not in state
    if change == "content":
        (root / "A.json").write_text('{"changed": true}\n')
    replacement = {"path": "B.json", "content": "A.json", "added": "A.json", "dropped": None}[change]
    resumed = cmd + ["--acquisition", replacement] if replacement else cmd
    with pytest.raises(SystemExit, match="different acquisition"):
        tier.main(resumed)


def test_cli_lists_contracts(capsys):
    from cygnus import tier
    assert tier.main(["contracts"]) == 0
    assert "colab_T2" in json.loads(capsys.readouterr().out)


def stub_scout(env, monkeypatch, events, *, eligible=True, has_products=True, route="transit"):
    from cygnus import cloud_scout

    root, _, _, _, _ = env
    (root / "scout.yaml").write_text("schema: cygnus.scout/1\n")
    scout_id = {"id": "scout-fixture"}

    def write_receipt(filename, result):
        path = cloud_scout.capsule(root, result) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result))

    def scout(root_, value, *, max_workers):
        assert root_ == root and value == {"schema": "cygnus.scout/1"}
        events.append(("scout", max_workers))
        result = {**scout_id, "targets": [{"name": "test target"}],
                  "products": [{"ref": "test product"}] if has_products else []}
        write_receipt("SCOUT.json", result)
        return result

    def acquire(root_, path):
        assert root_ == root and json.loads(path.read_text())["id"] == scout_id["id"]
        events.append("acquire")
        result = {**scout_id, "products": [{"route": route, "eligible": eligible}]}
        write_receipt("ACQUISITION.json", result)
        return result

    def bridge(root_, config_, path):
        assert root_ == root and path == "reports/cloud-scout/scout-fixture/ACQUISITION.json"
        events.append("bridge")
        return config_

    monkeypatch.setattr(cloud_scout, "scout", scout)
    monkeypatch.setattr(cloud_scout, "acquire", acquire)
    monkeypatch.setattr(cloud_scout, "bridge_config", bridge)
    return cloud_scout


@pytest.mark.parametrize(("mode", "accepts_blind"), [("blind_transit", True), ("toi", False)])
def test_cycle_routes_blind_transit_acquisition_by_recipe_mode(env, monkeypatch, mode, accepts_blind):
    root, tier, cloud, _, _ = env
    events = []
    stub_scout(env, monkeypatch, events, route="blind_transit")
    (root / "recipe.yaml").write_text(yaml.safe_dump(config(mode=mode, max_tier="T0")))

    def make_plan(root_, recipe):
        assert root_ == root and recipe["mode"] == mode
        events.append("plan")
        return {"id": "scout-fixture", "targets": {}, "selection": []}

    monkeypatch.setattr(cloud, "make_plan", make_plan)
    assert tier.cycle(root, "recipe.yaml", env="local", name="scouted", scout_config="scout.yaml") == 1
    steps = tier.Cycle(root, "scouted").state["steps"]
    assert steps["acquire"]["state"] == ("done" if accepts_blind else "blocked")
    assert events == ([("scout", 1), "acquire", "bridge", "plan"] if accepts_blind else [("scout", 1), "acquire"])


@pytest.mark.parametrize("flag", ["--scout", "--acquisition"])
def test_nss_cycle_rejects_transit_input_flags_before_accessing_paths(env, flag):
    root, tier, _, _, _ = env
    (root / "recipe.yaml").write_text(yaml.safe_dump(config(mode="nss_companion", max_tier="T0", queue=None)))
    with pytest.raises(SystemExit, match="nss_companion mode does not support --scout or --acquisition"):
        tier.main(["--root", str(root), "cycle", "recipe.yaml", "--env", "local", flag, "missing"])
    assert not (root / "state/tier_cycles").exists()


def test_auto_chains_scout_and_acquire_and_verifies_resume(env, monkeypatch):
    root, tier, cloud, _, _ = env
    events = []
    cloud_scout = stub_scout(env, monkeypatch, events)
    original_acquire = cloud_scout.acquire
    make_plan, run_plan, deliver = cloud.make_plan, cloud.run_plan, tier.deliver_handback

    def acquire(root_, path, *, max_workers):
        events.append(("acquire workers", max_workers))
        return original_acquire(root_, path)

    def plan(root_, config_):
        events.append("plan")
        return make_plan(root_, config_)

    def run(root_, plan_, *, max_workers):
        events.append(("run", max_workers))
        return run_plan(root_, plan_)

    def delivered(*args, **kwargs):
        events.append("deliver")
        return deliver(*args, **kwargs)

    monkeypatch.setattr(tier, "detect_env", lambda: "local")
    monkeypatch.setenv("CYGNUS_WORKERS", "3")
    monkeypatch.setattr(cloud_scout, "acquire", acquire)
    monkeypatch.setattr(cloud, "make_plan", plan)
    monkeypatch.setattr(cloud, "run_plan", run)
    monkeypatch.setattr(tier, "deliver_handback", delivered)
    recipe = root / "cloud/workflow.yaml"
    recipe.parent.mkdir()
    shutil.copyfile(root / "recipe.yaml", recipe)
    cmd = ["--root", str(root), "auto", "--name", "scouted", "--scout", "scout.yaml"]
    assert tier.main(cmd) == 0
    assert events == [("scout", 3), ("acquire workers", 3), "acquire", "bridge", "plan", ("run", 3), "deliver"]
    cycle = tier.Cycle(root, "scouted")
    assert cycle.state["env"] == "local"
    assert cycle.state["scout_config"] == "scout.yaml"
    assert cycle.state["scout_config_sha256"] == tier.sha256_file(root / "scout.yaml")
    assert cycle.state["steps"]["scout"]["targets"] == 1
    assert cycle.state["steps"]["acquire"]["path"].endswith("/ACQUISITION.json")
    for step in ("scout", "acquire"):
        monkeypatch.setattr(cloud_scout, step, lambda *a, **k: pytest.fail("completed work was repeated"))
    monkeypatch.setattr(tier, "_scout_acquisition", lambda *a, **k: pytest.fail("plan was already recorded"))
    assert tier.cycle(root, "cloud/workflow.yaml", name="scouted", env="local", scout_config="scout.yaml") == 0
    assert events.count("deliver") == 1
    (root / cycle.state["steps"]["acquire"]["path"]).write_text("{}")
    assert tier.main(cmd) == 1
    assert events.count("deliver") == 1


@pytest.mark.parametrize(("has_products", "blocked"), [(False, "scout"), (True, "acquire")])
def test_cycle_blocks_before_plan_without_eligible_inputs(env, monkeypatch, has_products, blocked):
    root, tier, cloud, _, _ = env
    events = []
    stub_scout(env, monkeypatch, events, eligible=False, has_products=has_products)
    monkeypatch.setattr(cloud, "make_plan", lambda *a, **k: pytest.fail("no eligible input"))
    assert tier.main(["--root", str(root), "cycle", "recipe.yaml", "--name", "empty", "--env", "local",
                      "--scout", "scout.yaml", "--workers", "10"]) == 1
    steps = tier.Cycle(root, "empty").state["steps"]
    assert steps[blocked]["state"] == "blocked" and "plan" not in steps
    assert events[0] == ("scout", 8)
    if has_products:
        assert steps["acquire"]["reason"] == "no acquired target met transit input requirements"
        assert tier.cycle(root, "recipe.yaml", name="empty", env="local", scout_config="scout.yaml") == 1
        assert events == [("scout", 8), "acquire", "acquire"]
    else:
        assert events == [("scout", 8)]
    (root / "scout.yaml").write_text("schema: changed\n")
    with pytest.raises(SystemExit, match="different scout configuration"):
        tier.cycle(root, "recipe.yaml", name="empty", env="local", scout_config="scout.yaml")


@pytest.mark.parametrize("accepts_index", [False, True])
def test_cache_transfers_are_best_effort_and_ordered(env, monkeypatch, accepts_index):
    import cygnus
    from cygnus import storage

    root, tier, cloud, _, _ = env
    events = []
    run_plan, deliver = cloud.run_plan, tier.deliver_handback
    route = SimpleNamespace(label="test route")
    monkeypatch.setattr(storage, "resolve_route", lambda: route)

    def hydrate(path, *, route):
        events.append(("pull", path, route.label))
        raise OSError("cache unavailable")

    def push(path):
        events.append(("push", path))

    def indexed_push(path, *, index):
        assert index == root / "storage/locations.jsonl"
        push(path)

    def run(*args):
        events.append("run")
        return run_plan(*args)

    def delivered(*args, **kwargs):
        events.append("deliver")
        return deliver(*args, **kwargs)

    cache = SimpleNamespace(hydrate_from_drive=hydrate, sync_to_drive=indexed_push if accepts_index else push)
    monkeypatch.setattr(cygnus, "cache", cache, raising=False)
    monkeypatch.setattr(cloud, "run_plan", run)
    monkeypatch.setattr(tier, "deliver_handback", delivered)
    assert tier.cycle(root, "recipe.yaml", name="cache", env="local",
                      pull_cache="data/products-in", push_cache="data/products-out") == 0
    assert events == [("pull", "data/products-in", "test route"), "run", "deliver", ("push", "data/products-out")]
    steps = tier.Cycle(root, "cache").state["steps"]
    assert steps["pull_cache"]["state"] == "failed" and steps["push_cache"]["state"] == "done"
    assert "scout_config" not in tier.Cycle(root, "cache").state


@pytest.mark.parametrize("folder_exists", [False, True], ids=["missing-folder", "empty-folder"])
def test_first_cache_pull_skips_when_remote_snapshot_is_absent(env, monkeypatch, folder_exists):
    from cygnus import storage

    root, tier, _, _, _ = env
    drive = root / "Cygnus"
    drive.mkdir()
    path = "data/products-in"
    if folder_exists:
        (drive / path).mkdir(parents=True)
    monkeypatch.setenv("CYGNUS_CACHE", str(root / "scratch/product_cache"))
    monkeypatch.setattr(storage, "resolve_route", lambda: storage.Route("path", str(drive), "test"))

    assert tier.cycle(root, "recipe.yaml", name="first-pull", env="local", pull_cache=path) == 0
    cycle = tier.Cycle(root, "first-pull")
    events = [json.loads(line) for line in cycle.journal.read_text(encoding="utf-8").splitlines()]
    event, = [event for event in events if event["step"] == "pull_cache"]
    assert event["state"] == "skipped"
    assert event["path"] == path
    assert event["reason"] == "no remote cache snapshot yet"


@pytest.mark.parametrize(("env", "mode", "route_kind", "area", "kind"), [
    ("cloud-agent", "auto", "rclone", "handbacks", "handback"),
    ("cloud-agent", "auto", "gdrive", "cloud_runs", "cloud_run"),
    ("colab", "auto", "path", "colab_runs", "colab_run"),
    ("local", "drive", "path", "colab_runs", "colab_run"),
])
def test_deliver_handback_uses_matching_writer(tmp_path, monkeypatch, env, mode, route_kind, area, kind):
    from cygnus import handback, storage, tier

    capsule = tmp_path / "cloud-fixture"
    capsule.mkdir()
    route = SimpleNamespace(kind=route_kind, label="test Drive route")
    monkeypatch.setitem(storage.AREA_WRITER, "cloud_runs", "gdrive")
    monkeypatch.setattr(storage, "resolve_route", lambda: route)
    events = []

    def upload(local, path, **kwargs):
        assert local == capsule and path == f"{area}/{capsule.name}"
        assert kwargs["route"] is route and kwargs["kind"] == kind
        events.append("upload")
        return {"id": path}

    def ingest(source, root, **kwargs):
        assert source == capsule and root == tmp_path
        events.append("ingest")
        return {"id": capsule.name, "imported": {}}

    monkeypatch.setattr(storage, "upload", upload)
    monkeypatch.setattr(handback, "ingest", ingest)
    result = tier.deliver_handback(tmp_path, capsule, env=env, mode=mode)
    assert result["ok"] and result["mode"] == "drive"
    assert result["location"] == f"{area}/{capsule.name}" and result["route"] == route.label
    assert events == ["upload", "ingest"]


def test_explicit_drive_delivery_requires_a_compatible_route(tmp_path, monkeypatch):
    from cygnus import handback, storage, tier

    monkeypatch.setattr(storage, "resolve_route", lambda: None)
    monkeypatch.setattr(handback, "ingest", lambda *a, **k: pytest.fail("Drive delivery is required"))
    result = tier.deliver_handback(tmp_path, tmp_path, env="local", mode="drive")
    assert not result["ok"]
    assert all(word in result["error"] for word in ("CYGNUS_DRIVE", "rclone", "gdrive CLI", "Colab"))


@pytest.mark.parametrize("ingest", [False, True])
def test_tier_pull_cli_downloads_capsule_and_optionally_ingests(env, monkeypatch, capsys, ingest):
    from cygnus import colab, colab_sync, storage

    root, tier, _, handback, _ = env
    assert tier.cycle(root, "recipe.yaml", env="local", name="source") == 0
    capsys.readouterr()
    source = root / tier.Cycle(root, "source").state["steps"]["report"]["capsule"]
    rel = f"cloud_runs/{source.name}"
    receipt = storage.make_entry(rel, kind="other", writer="fixture", producer="fixture")
    (source / "LOCATION.json").write_text(json.dumps(receipt))
    route = SimpleNamespace(kind="gdrive", label="gdrive fixture")
    monkeypatch.setattr(storage, "require_route", lambda **kwargs: route)
    monkeypatch.setattr(storage, "list_children", lambda *args, **kwargs: [
        {"Name": p.name, "IsDir": p.is_dir()} for p in source.iterdir()
    ], raising=False)
    calls = []

    def pull(path, dest, *, files=None, verify=True, route, run):
        assert path == rel and route.kind == "gdrive" and run is colab_sync._background_run
        calls.append((verify, files))
        for name in files or colab.read_manifest(source / "MANIFEST.sha256"):
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, dest / name)
        return {"id": rel, "dest": str(dest), "manifest_sha256": tier.sha256_file(source / "MANIFEST.sha256")}

    monkeypatch.setattr(storage, "pull", pull, raising=False)
    review = root / "review"
    cmd = ["--root", str(review), "pull", f"Cygnus/{rel}"]
    if ingest:
        dest = root / "custom-destination"
        cmd += ["--dest", str(dest), "--ingest"]
    else:
        dest = root / "scratch/tier_pull" / rel
    assert tier.main(cmd) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["dest"] == str(dest)
    assert (dest / "HANDBACK.json").is_file()
    assert calls == [(True, None), (False, ["HANDBACK.json", "LOCATION.json", "MANIFEST.sha256"])]
    assert (review / "docs/handbacks" / source.name).is_dir() == ingest
    if ingest:
        assert result["ingest"]["id"] == source.name
        assert handback.check_imported(review) == []


def test_pull_ingest_preserves_completed_handback_when_remote_is_incomplete(env, monkeypatch):
    from cygnus import storage

    root, tier, cloud, handback, _ = env
    assert tier.cycle(root, "recipe.yaml", env="local", name="finished") == 0
    steps = tier.Cycle(root, "finished").state["steps"]
    completed = root / steps["report"]["capsule"]
    before = {name: file.read_bytes() for name, file in handback._files(completed).items()}

    plan = cloud.load_plan(root, root / steps["plan"]["plan"])
    remote_checkout = root / "remote-checkout"
    cloud.write_report(remote_checkout, plan)
    incomplete = cloud.report_dir(remote_checkout, plan)
    claims = handback.pack(incomplete, environment="local", repo=root)
    assert {row["status"] for row in claims["targets"].values()} == {"incomplete"}

    drive = root / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda **kwargs: route)
    rel = f"colab_runs/{completed.name}"
    storage.upload(incomplete, rel, kind="colab_run", producer="fixture", route=route,
                   index=remote_checkout / "storage/locations.jsonl")

    with pytest.raises(handback.HandbackError, match="does not supersede"):
        tier._pull_location(root, rel, completed, ingest=True)
    assert {name: file.read_bytes() for name, file in handback._files(completed).items()} == before
    assert handback.check_imported(root) == []


def test_tier_pull_cli_supports_legacy_mounted_routes(tmp_path, monkeypatch):
    from cygnus import storage, tier

    drive = tmp_path / "Cygnus"
    source = drive / "data" / "fixture.txt"
    source.parent.mkdir(parents=True)
    source.write_text("public bytes\n")
    monkeypatch.delattr(storage, "pull", raising=False)
    monkeypatch.setattr(storage, "require_route", lambda **kwargs: storage.Route("path", str(drive), "test"))
    dest = tmp_path / "download"
    assert tier.main(["pull", "data", "--dest", str(dest)]) == 0
    assert (dest / source.name).read_bytes() == source.read_bytes()


def test_colab_cycle_round_trips_a_mounted_handback(env, monkeypatch, capsys):
    from cygnus import storage

    root, tier, _, handback, _ = env
    drive = root / "mounted/Cygnus"
    drive.mkdir(parents=True)
    route = storage.Route("path", str(drive), "test")
    monkeypatch.setattr(storage, "resolve_route", lambda **kwargs: route)
    assert tier.cycle(root, "recipe.yaml", env="colab", name="mounted") == 0
    delivery = tier.Cycle(root, "mounted").state["steps"]["deliver"]
    assert delivery["mode"] == "drive" and delivery["location"].startswith("colab_runs/")
    saved = drive / delivery["location"]
    assert (saved / "MANIFEST.sha256").is_file() and (saved / "LOCATION.json").is_file()
    assert storage.read_index(root / "storage/locations.jsonl")[0]["id"] == delivery["location"]

    capsys.readouterr()
    review = root / "review"
    assert tier.main(["--root", str(review), "pull", delivery["location"], "--ingest"]) == 0
    assert json.loads(capsys.readouterr().out)["ingest"]["id"] == saved.name
    assert handback.check_imported(review) == []


@pytest.fixture
def autopilot_kit(tmp_path, monkeypatch):
    from cygnus import storage

    root = tmp_path / "repo"
    notebook = root / "notebooks/cygnus_autopilot_colab.ipynb"
    doc = root / "docs/COLAB_AUTOPILOT.md"
    notebook.parent.mkdir(parents=True)
    doc.parent.mkdir()
    notebook.write_text(json.dumps({"metadata": {"cygnus": {"revision": "v1"}}}), encoding="utf-8")
    doc.write_text("# Autopilot\n", encoding="utf-8")
    drive = tmp_path / "Cygnus"
    drive.mkdir()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setitem(storage.AREA_WRITER, "batches", "path")
    return root, notebook, doc, drive, storage.Route("path", str(drive), "test")


def test_colab_stage_uploads_and_verifies_autopilot_kit(autopilot_kit):
    from cygnus import colab, storage, tier
    from cygnus.fileio import sha256_file

    root, notebook, doc, drive, route = autopilot_kit
    result = tier.colab_stage(root, route=route, notebook="autopilot")
    assert result["id"] == "autopilot-v1" and result["state"] == "staged"
    entry = result["entry"]
    assert entry["id"] == "batches/autopilot-v1"
    assert entry["visible_via"][route.label]["note"] == "3 file(s) read back, SHA-256 identical"
    assert storage.read_index(root / "storage/locations.jsonl") == [entry]
    remote = drive / entry["id"]
    assert (remote / notebook.name).read_bytes() == notebook.read_bytes()
    assert (remote / doc.name).read_bytes() == doc.read_bytes()
    assert json.loads((remote / "KIT.json").read_text(encoding="utf-8")) == {
        "notebook": "autopilot",
        "notebook_sha256": sha256_file(notebook),
        "doc_sha256": sha256_file(doc),
        "revision": "v1",
        "instructions": "Open in Colab (CPU), Run all; locally run python -m cygnus.tier pull colab_runs/<id> --ingest",
    }
    assert colab.read_manifest(remote / "MANIFEST.sha256") == {
        name: sha256_file(remote / name) for name in (notebook.name, doc.name, "KIT.json")
    }
    assert tier.colab_stage(root, route=route, notebook="autopilot") == {
        "id": "autopilot-v1", "state": "already staged", "entry": entry,
    }


@pytest.mark.parametrize("revision", ["autopilot-v1-3cf289de1d78", "", 123])
def test_colab_stage_uses_valid_revision_with_one_prefix(autopilot_kit, revision):
    from cygnus import tier
    from cygnus.fileio import sha256_file

    root, notebook, _, _, route = autopilot_kit
    notebook.write_text(json.dumps({"metadata": {"cygnus": {"revision": revision}}}), encoding="utf-8")
    expected = revision if revision == "autopilot-v1-3cf289de1d78" else f"autopilot-{sha256_file(notebook)[:12]}"

    result = tier.colab_stage(root, route=route, notebook="autopilot")
    assert result["id"] == expected
    assert result["entry"]["id"] == f"batches/{expected}"


def test_colab_stage_uses_one_prefix_for_the_repository_notebook(autopilot_kit):
    from cygnus import tier

    root, notebook, doc, drive, route = autopilot_kit
    shutil.copyfile(tier.WORKTREE / "notebooks" / notebook.name, notebook)
    shutil.copyfile(tier.WORKTREE / "docs" / doc.name, doc)
    revision = json.loads(notebook.read_bytes())["metadata"]["cygnus"]["revision"]

    result = tier.colab_stage(root, route=route, notebook="autopilot")
    assert revision.startswith("autopilot-v1-")
    assert result["id"] == revision
    assert (drive / "batches" / revision / notebook.name).read_bytes() == notebook.read_bytes()


@pytest.mark.parametrize(("manifest", "state", "note"), [
    (None, "visible", "Verification blocked by Drive permissions"),
    ("a" * 64, "not_visible", None),
    ("a" * 64, "visible", "Verification BLOCKED by Drive permissions"),
    ("", "visible", None),
    (123, "visible", None),
], ids=["missing-manifest-and-blocked", "not-visible", "blocked", "empty-manifest", "invalid-manifest"])
def test_colab_stage_uploads_kits_without_verified_index_entries(autopilot_kit, manifest, state, note):
    from cygnus import storage, tier
    from cygnus.fileio import sha256_file

    root, notebook, _, drive, route = autopilot_kit
    location = "batches/autopilot-v1"
    index = root / "storage/locations.jsonl"
    entry = storage.make_entry(location, kind="batch", writer=route.label, producer="fixture",
                               manifest_sha256=manifest)
    storage.write_index([entry], index)
    storage.record_visibility(location, route.label, state == "visible", index=index, note=note)

    result = tier.colab_stage(root, route=route, notebook="autopilot")
    assert result["state"] == "staged"
    remote = drive / location
    assert (remote / notebook.name).read_bytes() == notebook.read_bytes()
    assert result["entry"]["manifest_sha256"] == sha256_file(remote / "MANIFEST.sha256")
    assert result["entry"]["visible_via"][route.label]["note"] == "3 file(s) read back, SHA-256 identical"
    assert storage.read_index(index) == [result["entry"]]


def test_colab_stage_force_reuploads_a_visible_kit(autopilot_kit, tmp_path):
    from cygnus import colab, tier

    root, notebook, _, drive, route = autopilot_kit
    initial = tier.colab_stage(root, route=route, notebook="autopilot")
    assert initial["entry"]["visible_via"][route.label]["state"] == "visible"
    remote = drive / initial["entry"]["id"]
    (remote / notebook.name).unlink()
    scratch_kit = tmp_path / "scratch/colab_kits/autopilot-v1"
    stale = scratch_kit / "obsolete.txt"
    stale.write_text("obsolete\n", encoding="utf-8")

    result = tier.colab_stage(root, route=route, notebook="autopilot", force=True)
    assert result["id"] == initial["id"] and result["state"] == "staged"
    assert result["entry"]["visible_via"][route.label]["note"] == "3 file(s) read back, SHA-256 identical"
    assert (remote / notebook.name).read_bytes() == notebook.read_bytes()
    assert not stale.exists() and not (remote / stale.name).exists()
    assert stale.name not in colab.read_manifest(remote / "MANIFEST.sha256")


def test_colab_stage_defaults_to_higher_tiers_and_uses_hash_without_revision(autopilot_kit):
    from cygnus import tier
    from cygnus.fileio import sha256_file

    root, notebook, doc, drive, route = autopilot_kit
    notebook = notebook.rename(notebook.with_name("cygnus_higher_tiers_colab.ipynb"))
    notebook.write_text('{"metadata": {}}', encoding="utf-8")
    doc.rename(doc.with_name("HIGHER_TIERS_COLAB.md"))
    revision = sha256_file(notebook)[:12]

    result = tier.colab_stage(root, route=route)
    assert result["id"] == f"higher-tiers-{revision}"
    kit = json.loads((drive / "batches" / result["id"] / "KIT.json").read_text(encoding="utf-8"))
    assert kit["notebook"] == "higher-tiers" and kit["revision"] == revision
    assert kit["instructions"].endswith("python -m cygnus.tier colab ingest --latest")


def test_colab_stage_rejects_unknown_notebook(tmp_path):
    from cygnus import tier

    with pytest.raises(ValueError, match="Unknown Colab notebook 'unknown'"):
        tier.colab_stage(tmp_path, notebook="unknown")


@pytest.mark.parametrize("file_index", [1, 2], ids=["notebook", "doc"])
def test_colab_stage_cli_reports_missing_kit_file(autopilot_kit, capsys, file_index):
    from cygnus import tier

    root, *_ = autopilot_kit
    missing = autopilot_kit[file_index]
    missing.unlink()
    assert tier.main(["--root", str(root), "colab", "stage", "--notebook", "autopilot"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and missing.name in result["error"]


def test_colab_stage_cli_reports_storage_error(autopilot_kit, monkeypatch, capsys):
    from cygnus import storage, tier

    root, *_ = autopilot_kit
    message = "Drive route unavailable"

    def require_route(**kwargs):
        raise storage.StorageError(message)

    monkeypatch.setattr(storage, "require_route", require_route)
    assert tier.main(["--root", str(root), "colab", "stage", "--notebook", "autopilot"]) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": message}


def test_colab_stage_cli_passes_notebook_and_force(tmp_path, monkeypatch, capsys):
    from cygnus import tier

    def stage(root, *, notebook, force):
        assert root == tmp_path
        assert notebook == "autopilot" and force is True
        return {"id": "autopilot-v1", "state": "staged"}

    monkeypatch.setattr(tier, "colab_stage", stage)
    assert tier.main(["--root", str(tmp_path), "colab", "stage", "--notebook", "autopilot", "--force"]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": "autopilot-v1", "state": "staged"}


def test_autopilot_recipe_is_bounded():
    from cygnus import cloud, tier

    recipe = tier.WORKTREE / "cloud/autopilot.yaml"
    normalized = cloud.normalize_config(yaml.safe_load(recipe.read_text()))
    assert normalized["limit"] == 5 and normalized["max_tier"] == "T3"
    assert normalized["discriminating_question"]


def test_t3_independent_epoch_check_maps_to_independent_sky():
    from cygnus.campaign import tiers

    assert tiers.classify("Independent-epoch confirmation (T3)") == ("independent_sky", None)


@pytest.mark.parametrize("flag", [None, False, "true", 1, True])
def test_crowded_field_scope_requires_explicit_opt_in_and_blocks_t4(flag):
    from cygnus.campaign import tiers
    from test_cloud_workflow import record

    source = record(tier="T3")
    source["evidence"] = "Vetted candidate"
    localization = next(c for c in source["checks"] if c["name"].startswith("Vetting difference-image"))
    localization["state"] = "inconclusive"
    source["checks"] += [{"name": name, "state": "passed"} for name in
                         ("Independent-epoch confirmation (T3)", "Event-depth injection-recovery")]
    spec = {"budget": {"scratch_mb": 10}, "discriminating_question": "Which source dimmed?"}
    if flag is not None:
        spec["t3_prf_resolution"] = flag
    decision = tiers.decide(source, spec=spec)
    assert tiers.decide(source).tier == "T2"
    if flag is True:
        assert decision.tier == "T3"
        assert "scoped T3 PRF resolution for inconclusive crowded-field localization" in decision.reason
        assert "localization must pass before T4" in decision.blockers
        assert tiers.gate_step("prf_source_fit", source, spec=spec)[0]
        assert not tiers.gate_step("rv_fit", source, spec=spec)[0]
        assert not tiers.gate_step("spectra_extract", source, spec=spec)[0]
        localization["state"] = "passed"
        assert tiers.decide(source, spec=spec).tier == "T4"
    else:
        assert decision.tier == "T2"


@pytest.mark.parametrize("blocker", ["localization", "blend", "null", "event_null", "question", "budget"])
def test_crowded_field_scope_keeps_other_t3_gates(blocker):
    from cygnus.campaign import tiers
    from test_cloud_workflow import record

    source = record(tier="T3")
    spec = {"budget": {"scratch_mb": 10}, "discriminating_question": "Which source dimmed?",
            "t3_prf_resolution": True}
    for check in source["checks"]:
        role, _ = tiers.classify(check["name"])
        if role == "loc_event":
            check["state"] = "failed" if blocker == "localization" else "inconclusive"
        if (role, blocker) in (("blend", "blend"), ("null", "null"), ("null_event", "event_null")):
            check["state"] = "inconclusive"
    if blocker == "question":
        del spec["discriminating_question"]
    if blocker == "budget":
        del spec["budget"]
    assert tiers.decide(source, spec=spec).tier == "T2"
    override = {"tier": "T4", "reason": "Review", "approved_by": "Human"}
    assert not tiers.gate_step("spectra_extract", source, override, spec=spec)[0]


def test_scoped_prf_capsule_uses_plan_gate_for_verification_and_ingest(tmp_path):
    from cygnus import handback
    from cygnus.fileio import atomic_write_json
    from test_cloud_workflow import plan_fixture
    from test_handback import no_git

    cloud, plan = plan_fixture(tmp_path, limit=1, t3_prf_resolution=True, t3={"tests": ["prf_source_fit"]})
    cid = plan_cid(plan)
    stage = seed_stage(cloud, tmp_path, plan, cid, tier="T3", checkpoint=False)
    source = json.loads((stage / "sky_record.json").read_text())
    loc = next(check for check in source["checks"] if check["name"] == "Vetting difference-image localization (E1)")
    loc["state"] = "inconclusive"
    atomic_write_json(stage / "sky_record.json", source)
    atomic_write_json(stage / "SOURCE_ROW.json", plan["targets"][cid])
    decision = cloud.save_stage(tmp_path, plan, cid, "screen")
    assert decision["earned"] == "T3"
    cloud.write_report(tmp_path, plan)
    capsule = cloud.report_dir(tmp_path, plan)
    handback.pack(capsule, environment="local", code_check=no_git)

    found = handback.verify(capsule, code_check=no_git)
    assert found["ok"], found["problems"]
    row = found["targets"][cid]
    assert row["earned"] == "T3"
    assert row["blockers"] == decision["decision"]["blockers"]
    assert "localization must pass before T4" in row["blockers"]

    handback.ingest(capsule, tmp_path, code_check=no_git)
    report = (tmp_path / "reports" / handback.report_slug(plan["id"]) / "REPORT.md").read_text()
    assert "localization must pass before T4" in report
    assert "spec lacks budget and discriminating_question" not in report


def test_automated_handback_refuses_review_and_t4_outputs_even_when_manifested(tmp_path):
    from cygnus import handback
    from test_handback import no_git, remanifest, seed_capsule

    cloud, plan, directory = seed_capsule(tmp_path)
    filenames = ("REVIEW_SIGN_OFF.json", "T4_RECEIPT.json", "T4_EXTRA.json", "REJECTION.md")
    for filename in filenames:
        (directory / filename).write_text("{}")
    remanifest(cloud, plan, tmp_path)
    result = handback.verify(directory, code_check=no_git)
    assert not result["ok"]
    for filename in filenames:
        assert f"human review or T4 output in automated handback: {filename}" in result["problems"]
