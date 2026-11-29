"""Run a tier batch to a verified handback, with optional scouting and acquisition."""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path

from . import handback
from .config import WORKTREE, scratch_dir
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc
from .throttle import file_lock

STEPS = ("preflight", "plan", "run", "report", "pack", "deliver", "cleanup")
DELIVERY_SPOOL = Path("state/delivery_spool")
EXIT_RETRY = 75   # EX_TEMPFAIL: rerun the same command later
# Checks that may fail on a shared workstation interpreter without making the run unverifiable:
# the 2026-10-17 preflight failed only `pip check` (an unrelated Gradio pin). Cloud agents get none.
LOCAL_TOLERATED = {"pip_check"}
DRIVE_ROUTE_HELP = ("Set CYGNUS_DRIVE to a Cygnus/ route, configure an rclone remote or the gdrive CLI, "
                    "or mount Drive in Colab.")
COLAB_NOTEBOOKS = {
    "higher-tiers": (
        "notebooks/cygnus_higher_tiers_colab.ipynb",
        "docs/HIGHER_TIERS_COLAB.md",
        "higher-tiers",
        "Open in Colab (CPU), Run all; locally run python -m cygnus.tier colab ingest --latest",
    ),
    "autopilot": (
        "notebooks/cygnus_autopilot_colab.ipynb",
        "docs/COLAB_AUTOPILOT.md",
        "autopilot",
        "Open in Colab (CPU), Run all; locally run python -m cygnus.tier pull colab_runs/<id> --ingest",
    ),
}


def detect_env(env: dict | None = None, *, colab_drive: Path = Path("/content/drive")) -> str:
    env = os.environ if env is None else env
    if env.get("COLAB_RELEASE_TAG") or colab_drive.is_dir():
        return "colab"
    if any(env.get(key) for key in ("CI", "CODEX_CLOUD", "ANTIGRAVITY_ENV", "KUBERNETES_SERVICE_HOST",
                                    "CYGNUS_CLOUD")) or Path("/opt/antigravity").is_dir():
        return "cloud-agent"
    return "local"


def default_workers(env: dict | None = None) -> int:
    env = os.environ if env is None else env
    try:
        return max(1, min(8, int(env.get("CYGNUS_WORKERS", ""))))
    except (TypeError, ValueError):
        return max(1, min(4, (os.cpu_count() or 2) // 2))


def resolve_workers(value: int | str | None, env: dict | None = None) -> int:
    return default_workers(env) if value in (None, "auto") else max(1, min(8, int(value)))


def env_summary(root: Path) -> dict:
    from . import storage

    try:
        route = storage.resolve_route()
    except Exception:  # noqa: BLE001
        route = None
    try:
        scratch = str(scratch_dir())
    except OSError:
        scratch = None
    python = Path(root) / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    summary = {"detected_env": detect_env(), "python": sys.version.split()[0], "cpu_count": os.cpu_count(),
               "recommended_workers": default_workers(), "venv_ready": python.is_file(),
               "storage_route": route.label if route else None, "scratch": scratch}
    try:
        from . import cache
    except ImportError:
        return summary
    try:
        summary["cache"] = cache.stats()
    except Exception as exc:  # noqa: BLE001
        summary["cache"] = {"error": type(exc).__name__}
    return summary


def _optional_keywords(function, **options):
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return options
    return {key: value for key, value in options.items() if key in parameters and
            parameters[key].kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Cycle:
    """Ledgered step state for one named cycle; one writer at a time."""

    def __init__(self, root, name):
        self.root = Path(root)
        self.name = handback.safe_id(name)
        self.dir = self.root / "state/tier_cycles" / self.name
        self.path = self.dir / "CYCLE.json"
        self.journal = self.dir / "JOURNAL.jsonl"
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else None

    def open(self, recipe, env, recipe_sha256, *, scout_config=None, scout_config_sha256=None,
             acquisition=None, acquisition_sha256=None):
        fresh = {"schema": "cygnus.tier_cycle/1", "name": self.name, "env": env, "recipe": recipe,
                 "recipe_sha256": recipe_sha256, "created_utc": now_utc(), "steps": {}}
        if scout_config is not None:
            fresh.update(scout_config=scout_config, scout_config_sha256=scout_config_sha256)
        if acquisition is not None:
            fresh.update(acquisition=acquisition, acquisition_sha256=acquisition_sha256)
        if self.state is None:
            self.state = fresh
            self.save()
        elif (self.state["recipe"], self.state["recipe_sha256"], self.state["env"]) != (recipe, recipe_sha256, env):
            raise SystemExit(f"cycle {self.name} was started with a different recipe or environment; "
                             "use --name for a new cycle (recipes are never edited under a running cycle)")
        elif (self.state.get("scout_config"), self.state.get("scout_config_sha256")) != (scout_config,
                                                                                       scout_config_sha256):
            raise SystemExit(f"cycle {self.name} was started with a different scout configuration; use --name")
        elif (self.state.get("acquisition"), self.state.get("acquisition_sha256")) != (acquisition,
                                                                                     acquisition_sha256):
            raise SystemExit(f"Use a new --name because cycle {self.name} started with a different acquisition.")
        return self

    def save(self):
        atomic_write_json(self.path, self.state)

    def step(self, name):
        return self.state["steps"].setdefault(name, {"state": "pending", "attempts": 0})

    def log(self, step, state, **detail):
        row = self.step(step)
        row.update(state=state, utc=now_utc(), **detail)
        self.save()
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"step": step, "state": state, "utc": row["utc"], **detail}) + "\n")

    def done(self, step):
        return self.step(step)["state"] in ("done", "skipped")


def preflight(root, env):
    tool = runpy.run_path(str(Path(root) / "tools/setup_cloud.py"))
    receipt = tool["preflight"](Path(root))
    tolerated = LOCAL_TOLERATED if env == "local" else set()
    failed = [c["name"] for c in receipt["checks"] if not c["passed"] and c["name"] not in tolerated]
    warned = [c["name"] for c in receipt["checks"] if not c["passed"] and c["name"] in tolerated]
    return failed, warned, receipt


def _last_failure(state_dir):
    from .cloud import read_attempts
    rows, _ = read_attempts(Path(state_dir) / "ATTEMPTS.jsonl")
    bad = [r for r in rows if r.get("state") != "ok"]
    return bad[-1] if bad else None


def _saved_scout_path(root, state, step):
    from .cloud import inside

    row = state.step(step)
    path = inside(root, row["path"])
    if not path.is_file() or sha256_file(path) != row["sha256"]:
        raise ValueError(f"saved {step} receipt is missing or changed at {row['path']}")
    return path


def _scout_acquisition(root, state, config, workers, *, mode):
    from . import cloud_scout

    if state.done("scout"):
        scout_path = _saved_scout_path(root, state, "scout")
    else:
        scout = cloud_scout.scout
        found = scout(root, config, **_optional_keywords(scout, max_workers=workers))
        targets = found.get("targets") or found.get("retrieval_targets") or []
        if not targets or not found.get("products"):
            reason = "scout returned no targets or products"
            state.log("scout", "blocked", reason=reason, targets=len(targets))
            print(reason)
            return None
        scout_path = cloud_scout.capsule(root, found) / "SCOUT.json"
        state.log("scout", "done", path=scout_path.relative_to(root).as_posix(),
                  sha256=sha256_file(scout_path), targets=len(targets))
    if state.done("acquire"):
        return _saved_scout_path(root, state, "acquire").relative_to(root).as_posix()

    acquire = cloud_scout.acquire
    acquired = acquire(root, scout_path, **_optional_keywords(acquire, max_workers=workers))
    output = cloud_scout.capsule(root, acquired) / "ACQUISITION.json"
    path = output.relative_to(root).as_posix()
    routes = ("transit", "blind_transit") if mode == "blind_transit" else ("transit",)
    if not any(row.get("eligible") and row.get("route") in routes for row in acquired.get("products", [])):
        reason = "no acquired target met transit input requirements"
        state.log("acquire", "blocked", reason=reason, path=path)
        print(reason)
        return None
    state.log("acquire", "done", path=path, sha256=sha256_file(output))
    return path


def _cache_transfer(state, step, logical_path):
    from . import storage

    try:
        from . import cache
    except ImportError:
        state.log(step, "skipped", path=logical_path, reason="product cache unavailable")
        return
    try:
        route = storage.resolve_route()
        if route is None:
            state.log(step, "skipped", path=logical_path, reason="Drive route unavailable")
            return
        options = {"route": route, "verify": True}
        if step == "pull_cache":
            transfer = cache.hydrate_from_drive
        else:
            transfer = cache.sync_to_drive
            options["index"] = state.root / "storage/locations.jsonl"
        try:
            result = transfer(storage.logical(logical_path), **_optional_keywords(transfer, **options))
        except (FileNotFoundError, storage._MissingPath):
            if step != "pull_cache":
                raise
            state.log(step, "skipped", path=logical_path, reason="no remote cache snapshot yet")
            return
        if isinstance(result, dict) and result.get("ok") is False:
            state.log(step, "failed", path=logical_path, reason="cache transfer did not verify")
            return
    except Exception as exc:  # noqa: BLE001
        state.log(step, "failed", path=logical_path, reason=f"cache transfer failed ({type(exc).__name__})")
        return
    state.log(step, "done", path=logical_path, route=route.label)


def cycle(root, recipe, *, env, name=None, deliver="auto", run_attempts=2, cleanup=None, acquisition=None,
          sleep=time.sleep, harness=None, scout_config=None, workers=1, pull_cache=None, push_cache=None,
          spool_deliver=False):
    """Run every unfinished step and deliver or enqueue the verified handback."""
    import yaml

    from . import cloud, storage
    from .batch import LedgerLock

    root = Path(root).resolve()
    env = detect_env() if env == "auto" else env
    workers = resolve_workers(workers)
    recipe_path = cloud.inside(root, recipe)
    raw = recipe_path.read_bytes()
    config = yaml.safe_load(raw.decode("utf-8"))
    mode = config.get("mode", "toi")
    if mode == "nss_companion" and (scout_config is not None or acquisition is not None):
        raise SystemExit("nss_companion mode does not support --scout or --acquisition")
    name = name or f"{recipe_path.stem}-{_digest(raw)[:10]}"
    scout_lineage = {}
    if scout_config is not None:
        scout_path = cloud.inside(root, scout_config)
        scout_raw = scout_path.read_bytes()
        scout_lineage = {"scout_config": scout_path.relative_to(root).as_posix(),
                         "scout_config_sha256": _digest(scout_raw)}
    cycle_dir = root / "state/tier_cycles" / handback.safe_id(name)
    cycle_dir.mkdir(parents=True, exist_ok=True)
    lock = LedgerLock(cycle_dir / "cycle")
    lock.acquire()
    spool_locks = ExitStack()
    try:
        acquisition_sha256 = None
        if acquisition is not None:
            try:
                acquisition_path = cloud.inside(root, acquisition)
                acquisition = acquisition_path.relative_to(root).as_posix()
                acquisition_sha256 = sha256_file(acquisition_path)
            except (OSError, ValueError) as exc:
                raise SystemExit(f"cycle {name} cannot read its acquisition: {exc}") from exc
        state = Cycle(root, name).open(recipe_path.relative_to(root).as_posix(), env, _digest(raw), **scout_lineage,
                                       acquisition=acquisition, acquisition_sha256=acquisition_sha256)
        if not state.done("preflight"):
            failed, warned, receipt = preflight(root, env)
            atomic_write_json(state.dir / "PREFLIGHT.json", receipt)
            if failed:
                state.log("preflight", "blocked", failed=failed,
                          action="fix the isolated environment with python3.12 tools/setup_cloud.py --ensure")
                print(f"preflight failed: {failed}; see {state.dir.relative_to(root).as_posix()}/PREFLIGHT.json")
                return 1
            state.log("preflight", "done", warnings=warned)
        plan_row = state.state["steps"].get("plan", {})
        if scout_config is not None and acquisition is None:
            try:
                if not plan_row.get("plan"):
                    acquisition = _scout_acquisition(root, state, yaml.safe_load(scout_raw), workers, mode=mode)
                    if acquisition is None:
                        return 1
                elif state.done("acquire"):
                    _saved_scout_path(root, state, "scout")
                    _saved_scout_path(root, state, "acquire")
            except (OSError, ValueError, yaml.YAMLError) as exc:
                print(f"scout or acquisition failed for cycle {name}: {exc}")
                return 1
        if plan_row.get("plan"):
            plan = cloud.load_plan(root, cloud.inside(root, plan_row["plan"]))
        else:
            if acquisition:
                from .cloud_scout import bridge_config
                config = bridge_config(root, config, acquisition)
            plan = cloud.make_plan(root, config)
            state.log("plan", "done", plan=cloud.plan_path(root, plan).relative_to(root).as_posix(),
                      selected=len(plan["targets"]), accounted=len(plan["selection"]))
        if not plan["targets"]:
            selection_rel = (cloud.report_dir(root, plan) / "SELECTION.json").relative_to(root).as_posix()
            state.log("run", "blocked", action="no target selected; read SELECTION.json")
            print(f"no target selected for cycle {name}; read {selection_rel}", file=sys.stderr)
            return 1
        capsule = cloud.report_dir(root, plan)
        if spool_deliver:
            spool_locks.enter_context(_spool_capsule_lock(root, capsule.name))
        run = state.step("run")
        ran_now = run["state"] != "done"
        if ran_now:
            # Clear saved results before the run so an interrupted resume can rebuild them.
            for step in ("report", "pack", "deliver"):
                state.state["steps"].pop(step, None)
            state.save()
            # The runner includes existing files when it builds the manifest.
            (capsule / storage.LOCATION_FILE).unlink(missing_ok=True)
            if pull_cache:
                _cache_transfer(state, "pull_cache", pull_cache)
            code = 1
            for attempt in range(run_attempts):
                run_plan = cloud.run_plan
                code = run_plan(root, plan, **_optional_keywords(run_plan, max_workers=workers))
                failure = _last_failure(cloud.plan_path(root, plan).parent) if code else None
                kind = handback.classify_failure(" ".join(str(failure.get(k) or "") for k in ("reason", "error"))
                                                 if failure else None)
                state.log("run", "running" if code else "done", attempts=run["attempts"] + 1, exit=code,
                          failure=kind if code else None)
                if not code or not kind["retryable"] or attempt + 1 == run_attempts:
                    break
                sleep(min(600, 30 * 4 ** attempt))
            if code:
                # A blocked or failed target is still an honest result: pack what verifies, mark the step.
                state.log("run", "partial", exit=code,
                          action="incomplete targets are reported; rerun this command to resume them")
        if ran_now or not state.done("report") or not (capsule / "REPORT.md").is_file():
            lock_plan = LedgerLock(cloud.plan_path(root, plan).parent / "ledger.sqlite")
            lock_plan.acquire()
            try:
                (capsule / storage.LOCATION_FILE).unlink(missing_ok=True)
                cloud.write_report(root, plan)
            finally:
                lock_plan.release()
            state.log("report", "done", capsule=capsule.relative_to(root).as_posix())
        claims = None
        repacked = False
        packed = capsule / handback.HANDBACK_FILE
        if not ran_now and state.done("pack") and packed.is_file():
            try:
                saved = json.loads(packed.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and handback.verify(capsule, repo=root)["ok"]:
                    claims = saved
            except (OSError, ValueError):
                claims = None
        if claims is None:
            repacked = True
            try:
                claims = handback.pack(capsule, environment=env, harness=harness, repo=root)
            except handback.HandbackError as exc:
                state.log("pack", "blocked", error=str(exc)[-2000:], failure=handback.classify_failure(str(exc)))
                print(exc)
                return 1
            state.log("pack", "done", manifest_sha256=claims["manifest_sha256"], counts=claims["counts"])
        partial = run["state"] == "partial"
        deliver_row = state.step("deliver")
        handback_sha256 = sha256_file(packed)
        if (not ran_now and not repacked and state.done("deliver")
                and deliver_row.get("handback_sha256") == handback_sha256):
            result = {k: v for k, v in deliver_row.items() if k not in ("state", "attempts", "utc")}
        else:
            delivery_options = {"partial_attempts": run["attempts"]} if partial else {}
            delivery_step = "done"
            if spool_deliver:
                try:
                    queued = spool_capsule(root, capsule, env=env, mode=deliver, **delivery_options)
                except (OSError, ValueError) as exc:
                    result = {"ok": False, "mode": "spool", "error": str(exc)}
                else:
                    result = queued.get("delivery") or {k: v for k, v in queued.items() if k != "state"}
                    delivery_step = "done" if "delivery" in queued else "spooled"
            else:
                result = deliver_handback(root, capsule, env=env, mode=deliver, **delivery_options)
            if result["ok"]:
                result["handback_sha256"] = handback_sha256
            state.state["steps"].pop("deliver", None)
            state.log("deliver", delivery_step if result["ok"] else "blocked", **result)
        spool_locks.close()
        if not result["ok"]:
            print(json.dumps(result, indent=2))
            return 1
        if push_cache:
            _cache_transfer(state, "push_cache", push_cache)
        retryable = partial and (run.get("failure") or {}).get("retryable") is True
        cleanup = (env == "cloud-agent" and not retryable) if cleanup is None else cleanup
        if cleanup:
            managed = scratch_dir(f"cloud/{plan['id']}")
            freed = sum(p.stat().st_size for p in managed.rglob("*") if p.is_file())
            shutil.rmtree(managed, ignore_errors=True)
            state.log("cleanup", "done", freed_bytes=freed, path=f"scratch:cloud/{plan['id']}")
        else:
            state.log("cleanup", "skipped", note="scratch kept for retry" if retryable else "scratch kept")
        incomplete = [cid for cid, row in claims["targets"].items() if row["status"] != "completed"]
        print(json.dumps({"cycle": name, "handback": capsule.relative_to(root).as_posix(),
                          "counts": claims["counts"], "delivery": result, "incomplete": incomplete}, indent=2))
        return EXIT_RETRY if retryable else 0
    finally:
        spool_locks.close()
        lock.release()


def _ingest_handback(capsule, root, *, origin):
    receipt = handback.ingest(capsule, root, origin=origin)
    return {"id": receipt["id"], "imported": len(receipt["imported"]),
            "report": f"reports/{handback.report_slug(receipt['id'])}/REPORT.md"}


def deliver_handback(root, capsule, *, env, mode="auto", partial_attempts=None, _ingest=_ingest_handback):
    """Upload through the configured Drive writer when requested, and ingest in the checkout."""
    from . import storage
    root, capsule = Path(root), Path(capsule)
    large = sorted(rel for rel, p in handback._files(capsule).items()
                   if p is not None and p.stat().st_size > handback.IMPORT_MAX_BYTES)
    out = {"ok": True, "mode": mode, "large_files": large}
    if mode == "drive" or (mode == "auto" and env in ("cloud-agent", "colab")):
        try:
            route = storage.resolve_route()
        except (storage.StorageError, OSError, subprocess.SubprocessError) as exc:
            if mode == "drive":
                return {**out, "ok": False, "error": f"{exc}. {DRIVE_ROUTE_HELP}"}
            route = None
        areas = {"rclone": ("handbacks", "handback"), "gdrive": ("cloud_runs", "cloud_run"),
                 "path": ("colab_runs", "colab_run")}
        area, kind = (getattr(storage, "default_area_for", areas.get)(route.kind)
                      or (None, None)) if route else (None, None)
        if route is not None and storage.AREA_WRITER.get(area) == route.kind:
            log = []
            folder = capsule.name if partial_attempts is None else f"{capsule.name}-partial-a{partial_attempts}"

            def upload():
                (capsule / storage.LOCATION_FILE).unlink(missing_ok=True)
                return storage.upload(capsule, f"{area}/{folder}", kind=kind, producer="cygnus.tier cycle",
                                      route=route, index=root / "storage/locations.jsonl")

            try:
                # storage.upload returns only after the manifest payload has been read back.
                entry = handback.with_retries(upload, log=log)
                out.update(mode="drive", location=entry["id"], route=route.label)
            except Exception as exc:  # noqa: BLE001
                return {**out, "ok": False, "mode": "drive", "error": str(exc)[-500:], "attempts": log,
                        **handback.classify_failure(str(exc))}
        elif mode == "drive":
            return {**out, "ok": False,
                    "error": f"Drive delivery requires a route with write access to its Cygnus/ area. {DRIVE_ROUTE_HELP}"}
        else:
            out["mode"] = "git"
            if large:
                out["warning"] = ("files over the git import limit; a person must transfer them or configure a "
                                  "Drive route (CYGNUS_DRIVE)")
    out["ingest"] = _ingest(capsule, root, origin=f"{env} cycle ({out['mode']})")
    return out


def _spool_capsule_lock(root, capsule_id):
    return file_lock(root / DELIVERY_SPOOL / "locks" / f"{handback.safe_id(capsule_id)}.lock")


def _verify_spool_capsule(capsule, root):
    if capsule.is_symlink():
        raise handback.HandbackError("spool capsule must be a regular directory")
    found = handback.verify(capsule, repo=root)
    if not found["ok"]:
        raise handback.HandbackError("spool verification failed: " + "; ".join(found["problems"][:8]))
    if found["format"] != handback.CAPSULE:
        raise handback.HandbackError("the delivery spool accepts packed cloud capsules")
    return found


def _capsule_hashes(capsule):
    return {"manifest_sha256": sha256_file(capsule / "MANIFEST.sha256"),
            "handback_sha256": sha256_file(capsule / handback.HANDBACK_FILE)}


def _spool_id(job):
    return _digest(json.dumps(job, sort_keys=True).encode("utf-8"))


def spool_capsule(root, capsule, *, env=None, mode="auto", partial_attempts=None):
    """Verify a capsule and atomically enqueue a local copy for later delivery."""
    from .cloud import HANDBACK_BASE

    root, capsule = Path(root).resolve(), Path(capsule).absolute()
    spool = root / DELIVERY_SPOOL
    found = _verify_spool_capsule(capsule, root)
    job = {"capsule": found["id"], "env": env or found["handback"]["environment"], "mode": mode,
           "partial_attempts": partial_attempts, **_capsule_hashes(capsule)}
    if job["env"] not in handback.ENVIRONMENTS or mode not in ("auto", "git", "drive"):
        raise ValueError("invalid spool environment or delivery mode")
    job_id = _spool_id(job)
    pending = spool / "jobs" / job_id
    receipt = spool / "delivered" / f"{job_id}.json"
    result = {"ok": True, "mode": "spool", "state": "spooled", "id": job["capsule"], "spool_id": job_id,
              "manifest_sha256": job["manifest_sha256"], "handback_sha256": job["handback_sha256"]}
    if receipt.is_file():
        return {**result, "state": "delivered", "delivery": json.loads(receipt.read_text(encoding="utf-8"))}
    if pending.is_dir():
        return result
    pending.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=spool) as temp:
        staging = Path(temp) / "job"
        saved = staging / HANDBACK_BASE / job["capsule"]
        for name in [*found["manifest"], "MANIFEST.sha256", handback.HANDBACK_FILE]:
            dest = saved / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(capsule / name, dest)
        _verify_spool_capsule(saved, root)
        if any(job[k] != v for k, v in _capsule_hashes(saved).items()):
            raise handback.HandbackError("capsule changed while it was being spooled")
        atomic_write_json(staging / "JOB.json", job)
        with file_lock(spool / "enqueue.lock"):
            if receipt.is_file():
                return {**result, "state": "delivered", "delivery": json.loads(receipt.read_text(encoding="utf-8"))}
            if not pending.exists():
                staging.rename(pending)
    return result


def _ingest_spooled(capsule, root, *, origin, job, found):
    from .cloud import HANDBACK_BASE
    from .storage import LOCATION_FILE

    current = root / HANDBACK_BASE / capsule.name
    with _spool_capsule_lock(root, capsule.name):
        if current.is_symlink():
            raise handback.HandbackError("checkout capsule must be a regular directory")
        if not current.exists():
            return _ingest_handback(capsule, root, origin=origin)
        if all(job[k] == v for k, v in _capsule_hashes(current).items()):
            result = _ingest_handback(current, root, origin=origin)
            location = capsule / LOCATION_FILE
            if location.is_file():
                atomic_write_text(current / LOCATION_FILE, location.read_text(encoding="utf-8"))
            return result
        if job["partial_attempts"] is not None:
            newer = _verify_spool_capsule(current, root)["handback"]["targets"]
            previous = found["handback"]["targets"]
            if all(row["status"] != "completed" or (newer.get(cid, {}).get("status") == "completed"
                   and newer[cid]["stages"][:len(row["stages"])] == row["stages"])
                   for cid, row in previous.items()):
                return {"id": capsule.name, "state": "superseded"}
        raise handback.HandbackError("the queued capsule differs from the current checkout capsule")


def drain_spool(root):
    """Deliver queued capsules serially and keep entries that fail for a later retry."""
    from . import storage
    from .cloud import HANDBACK_BASE

    root = Path(root).resolve()
    spool = root / DELIVERY_SPOOL
    results = []
    with file_lock(spool / "drain.lock"):
        jobs = sorted((spool / "jobs").glob("*"), key=lambda path: path.stat().st_mtime_ns)
        for pending in jobs:
            receipt = spool / "delivered" / f"{pending.name}.json"
            if receipt.is_file():
                continue
            try:
                job = json.loads((pending / "JOB.json").read_text(encoding="utf-8"))
                if _spool_id(job) != pending.name:
                    raise handback.HandbackError("queued delivery metadata has changed")
                capsule = pending / HANDBACK_BASE / handback.safe_id(job["capsule"])
                if any(job[k] != v for k, v in _capsule_hashes(capsule).items()):
                    raise handback.HandbackError("queued manifest or handback checksum has changed")
                found = _verify_spool_capsule(capsule, root)

                result = deliver_handback(root, capsule, env=job["env"], mode=job["mode"],
                                          partial_attempts=job["partial_attempts"],
                                          _ingest=partial(_ingest_spooled, job=job, found=found))
                if result["ok"]:
                    if result["mode"] != "drive" and result["large_files"]:
                        result["retained_capsule"] = capsule.relative_to(root).as_posix()
                    with file_lock(spool / "enqueue.lock"):
                        atomic_write_json(receipt, result)
                    if "retained_capsule" not in result:
                        shutil.rmtree(pending, ignore_errors=True)
            except (OSError, ValueError, KeyError, TypeError, storage.StorageError, subprocess.SubprocessError) as exc:
                result = {"ok": False, "error": str(exc)}
            results.append({"spool_id": pending.name, **result})
    return {"ok": all(row["ok"] for row in results), "entries": results}


# --------------------------------------------------------------------------- Colab
def _fetch(route, rel, dest, names):
    """Copy named files of Cygnus/<rel> into dest through this harness's route."""
    from . import colab_sync, storage
    from .cloud import inside

    pull = getattr(storage, "pull", None)
    if pull is not None:
        result = pull(rel, dest, files=names, verify=False, route=route, run=colab_sync._background_run)
        if result.get("ok") is False:
            raise storage.StorageError(f"retrieval of Cygnus/{rel} failed")
        return
    for name in names:
        inside(dest, name)
    dest.mkdir(parents=True, exist_ok=True)
    if route.kind == "path":
        base = Path(route.join(rel))
        for name in names:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(inside(base, name), target)
        return
    if route.kind != "rclone":
        raise storage.StorageError(f"the {route.kind} route requires cygnus.storage.pull()")
    listing = dest.parent / f"{dest.name}.files.txt"
    listing.write_text("\n".join(names) + "\n", encoding="utf-8")
    # --no-traverse is one Drive lookup per file: fast for a few names, very slow for a whole export
    # (observed 2026-10-25: 515 files). Larger lists let rclone list the folder once instead.
    traverse = ["--no-traverse"] if len(names) <= 50 else []
    p = colab_sync._background_run(["rclone", "copy", route.join(rel), str(dest), "--files-from-raw", str(listing),
                                    *traverse, "--ignore-times", "--transfers", "8", "--checkers", "8",
                                    "--timeout", "60s", "--retries", "1"], capture_output=True, text=True, timeout=1800)
    if p.returncode:
        raise storage.StorageError(f"rclone retrieval of Cygnus/{rel} failed: {p.stderr[-800:]}")


def colab_exports(route):
    """T2 export folders under Cygnus/colab_runs/ that this route can see, oldest export first.

    Order comes from each LOCATION.json's created_utc, not folder names; a folder without a readable
    LOCATION.json is still an unfinished export and sorts first (it will be rejected, not skipped)."""
    from . import colab_sync, storage

    list_children = getattr(storage, "list_children", None)
    read_bytes = getattr(storage, "read_bytes", None)
    rows = (list_children(route, "colab_runs", run=colab_sync._background_run) if list_children else
            colab_sync._children(route, "colab_runs"))
    found = []
    for row in rows:
        if not (row["IsDir"] and row["Name"].startswith("t2-")):
            continue
        try:
            path = f"colab_runs/{row['Name']}/LOCATION.json"
            location = (json.loads(read_bytes(route, path, run=colab_sync._background_run)) if read_bytes else
                        colab_sync._location(route, path))
            created = location.get("created_utc") or ""
        except (storage.StorageError, OSError, ValueError, AttributeError, subprocess.SubprocessError):
            created = ""
        found.append((created, row["Name"]))
    return [name for _, name in sorted(found)]


def colab_ingest(root, run, *, route=None, local=None, sleep=time.sleep):
    """Fetch a whole Colab T2 export (except its companion ledger), verify and ingest it."""
    from . import colab_sync, storage
    from .colab import read_manifest
    root = Path(root).resolve()
    run = handback.safe_id(run)
    if local:
        source, label, origin = Path(local), None, f"local copy {Path(local).name}"
        if source.name != run:
            inbox = scratch_dir(f"handback_inbox/{run}") / run
            shutil.rmtree(inbox, ignore_errors=True)
            shutil.copytree(source, inbox)
            source = inbox
    else:
        route = route or storage.require_route(run=colab_sync._background_run)
        label, origin = route.label, f"Drive Cygnus/colab_runs/{run} via {route.label}"
        source = scratch_dir(f"handback_inbox/{run}") / run
        rel = f"colab_runs/{run}"
        log = []
        handback.with_retries(lambda: _fetch(route, rel, source, ["LOCATION.json", "MANIFEST.sha256"]),
                              sleep=sleep, log=log)
        names = [n for n in read_manifest(source / "MANIFEST.sha256") if Path(n).name not in handback.COMPANION]
        needed = [n for n in names if not (source / n).is_file()
                  or sha256_file(source / n) != read_manifest(source / "MANIFEST.sha256")[n]]
        if needed:
            handback.with_retries(lambda: _fetch(route, rel, source, needed), sleep=sleep, log=log)
    marks = root / "docs/handbacks" / run / handback.HANDBACK_FILE
    if marks.is_file() and json.loads(marks.read_text(encoding="utf-8")).get("manifest_sha256") == \
            sha256_file(source / "MANIFEST.sha256"):
        return {"id": run, "state": "unchanged"}
    receipt = handback.ingest(source, root, origin=origin, route_label=label)
    return {"id": run, "state": "ingested", "imported": len(receipt["imported"]),
            "retained_elsewhere": len(receipt["retained_elsewhere"])}


def colab_stage(root, *, route=None, notebook="higher-tiers", force=False):
    """Stage a Colab notebook kit and verify it by reading it back from storage."""
    from . import storage

    if notebook not in COLAB_NOTEBOOKS:
        raise ValueError(f"Unknown Colab notebook {notebook!r}. Choose from {', '.join(COLAB_NOTEBOOKS)}.")
    root = Path(root)
    notebook_rel, doc_rel, prefix, instructions = COLAB_NOTEBOOKS[notebook]
    notebook_path, doc_path = root / notebook_rel, root / doc_rel
    for source in (notebook_path, doc_path):
        if not source.is_file():
            raise FileNotFoundError(f"Colab staging requires the file {source}.")
    notebook_bytes = notebook_path.read_bytes()
    digest = _digest(notebook_bytes)
    try:
        revision = json.loads(notebook_bytes).get("metadata", {}).get("cygnus", {}).get("revision")
    except AttributeError as exc:
        raise ValueError(f"Invalid Colab notebook metadata in {notebook_path}.") from exc
    if not isinstance(revision, str) or not revision:
        revision = digest[:12]
    kit_id = revision if revision.startswith(f"{prefix}-") else f"{prefix}-{revision}"
    if not handback.SAFE_ID.fullmatch(kit_id):
        raise ValueError(f"Invalid Colab notebook revision {revision!r} in {notebook_path}.")
    location = f"batches/{kit_id}"
    index = root / "storage/locations.jsonl"
    if not force:
        existing = {entry["id"]: entry for entry in storage.read_index(index)}
        entry = existing.get(location, {})
        manifest = entry.get("manifest_sha256")
        if isinstance(manifest, str) and manifest and any(
            obs.get("state") == "visible" and "blocked" not in (obs.get("note") or "").lower()
            for obs in (entry.get("visible_via") or {}).values()
        ):
            return {"id": kit_id, "state": "already staged", "entry": entry}
    kit = scratch_dir("colab_kits") / kit_id
    if kit.exists():
        shutil.rmtree(kit)
    kit.mkdir()
    (kit / notebook_path.name).write_bytes(notebook_bytes)
    staged_doc = kit / doc_path.name
    shutil.copyfile(doc_path, staged_doc)
    atomic_write_json(kit / "KIT.json", {"notebook": notebook, "notebook_sha256": digest,
                                         "doc_sha256": sha256_file(staged_doc), "revision": revision,
                                         "instructions": instructions})
    log = []
    entry = handback.with_retries(lambda: storage.upload(kit, location, kind="batch",
                                                         producer="cygnus.tier colab stage", route=route,
                                                         index=index), log=log)
    return {"id": kit_id, "state": "staged", "entry": entry, "attempts": log}


def _pull_location(root, path, dest, *, ingest=False, verify=True):
    from . import colab_sync, storage
    from .cloud import HANDBACK_BASE, inside

    rel = storage.logical(path)
    dest = Path(dest).resolve() if dest else scratch_dir() / "tier_pull" / rel
    run = colab_sync._background_run
    route = storage.require_route(run=run)
    if not ingest:
        return _download_location(rel, dest, route=route, run=run, verify=verify)

    folder = rel.rsplit("/", 1)[-1]
    partial = re.fullmatch(r"(cloud-[0-9a-f]{16})-partial-a[0-9]+", folder)
    hid = handback.safe_id(partial[1] if partial else folder)
    base = Path(root).resolve() / HANDBACK_BASE
    origin = f"Drive Cygnus/{rel} via {route.label}"
    with tempfile.TemporaryDirectory(dir=scratch_dir()) as temp:
        source = Path(temp) / HANDBACK_BASE / hid
        result = _download_location(rel, source, route=route, run=run, verify=verify, ingest=True)
        if result.get("ok") is False:
            result["dest"] = str(dest)
            return result
        receipt = handback.ingest(source, root, origin=origin, route_label=route.label)
        if dest.resolve().is_relative_to(base.resolve()):
            dest = base / hid
        elif not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(source, dest)
        else:
            for name, file in handback._files(source).items():
                target = inside(dest, name)
                if not target.is_file() or sha256_file(target) != sha256_file(file):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, target)
    result["dest"] = str(dest)
    result["ingest"] = {"id": receipt["id"], "imported": len(receipt["imported"]),
                        "retained_elsewhere": len(receipt["retained_elsewhere"])}
    return result


def _download_location(rel, dest, *, route, run, verify, ingest=False):
    from . import storage
    from .cloud import inside

    pull = getattr(storage, "pull", None)
    if pull is not None:
        result = pull(rel, dest, verify=verify, route=route, run=run)
        if result.get("ok") is False:
            return result
        list_children = getattr(storage, "list_children", None)
        if list_children and (ingest or result.get("manifest_sha256")):
            metadata = {"MANIFEST.sha256", "LOCATION.json", handback.HANDBACK_FILE}
            names = sorted(row["Name"] for row in list_children(route, rel, run=run)
                           if row["Name"] in metadata and not row["IsDir"])
            if names:
                _fetch(route, rel, dest, names)
        manifest_sha256 = result.get("manifest_sha256")
        if verify and manifest_sha256 and sha256_file(dest / "MANIFEST.sha256") != manifest_sha256:
            raise storage.StorageError(f"manifest changed while downloading Cygnus/{rel}")
    else:
        if route.kind == "path":
            base = inside(Path(route.base), rel)
            hashes = {}
            for item in base.rglob("*"):
                name = item.relative_to(base).as_posix()
                file = inside(base, name)
                if file.is_file():
                    hashes[name] = sha256_file(file)
        elif route.kind == "rclone":
            hashes = storage.remote_hashes(route, rel, run=run)
        else:
            raise storage.StorageError(f"the {route.kind} route requires cygnus.storage.pull()")
        if not hashes and not storage.visible(route, rel, run=run):
            raise storage.StorageError(f"Cygnus/{rel} is unavailable via {route.label}")
        dest.mkdir(parents=True, exist_ok=True)
        if hashes:
            _fetch(route, rel, dest, sorted(hashes))
        if verify and any(sha256_file(dest / name) != digest for name, digest in hashes.items()):
            raise storage.StorageError(f"downloaded files differ from Cygnus/{rel}")
        result = {"id": rel, "dest": str(dest), "route": route.label, "files": len(hashes)}

    return result


# --------------------------------------------------------------------------- CLI
def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m cygnus.tier", description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", default=str(WORKTREE))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("contracts", help="print the tier contracts (inputs, outputs, gates, evidence)")
    sub.add_parser("env", help="show the runtime, worker count, scratch and Drive route")
    sub.add_parser("spool-drain", help="deliver queued capsules and retry incomplete deliveries")
    from . import t4

    review = sub.add_parser("review", help="record a human decision on a target")
    review.add_argument("directory")
    review.add_argument("--decision", choices=t4.DECISIONS, required=True)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--rationale", required=True)
    review.add_argument("--candidate-id")
    confirm = sub.add_parser("t4", help="run T4 for a signed and eligible target")
    confirm.add_argument("directory")
    confirm.add_argument("--spectra-packet", metavar="JSON", help="path to the spectra packet")
    confirm.add_argument("--after-utc")
    confirm.add_argument("--windows", type=int, default=5)
    p = sub.add_parser("pull", help="download a location inside Cygnus/")
    p.add_argument("path", help="logical path inside Cygnus/")
    p.add_argument("--dest", type=Path, help="download directory (defaults to scratch)")
    p.add_argument("--ingest", action="store_true", help="verify and import a downloaded handback")
    p.add_argument("--no-verify", action="store_true", help="allow pulls without a storage manifest")
    for command in ("cycle", "auto"):
        automatic = command == "auto"
        c = sub.add_parser(command, help="run a resumable tier cycle" if not automatic else
                           "detect the runtime and run a resumable tier cycle")
        c.add_argument("recipe", **({"nargs": "?", "default": "cloud/workflow.yaml"} if automatic else {}))
        c.add_argument("--env", required=not automatic, default="auto",
                       choices=("auto", "local", "cloud-agent", "colab"))
        c.add_argument("--name", help="cycle name (default: recipe name + digest)")
        c.add_argument("--deliver", default="auto", choices=("auto", "drive", "git"))
        c.add_argument("--spool-deliver", action="store_true", help="queue the verified handback for spool-drain")
        c.add_argument("--acquisition", help="verified scout ACQUISITION.json for plan --acquisition")
        c.add_argument("--scout", help="scout recipe to run before planning")
        c.add_argument("--workers", type=lambda value: value if value == "auto" else int(value),
                       default="auto" if automatic else 1)
        c.add_argument("--pull-cache", help="Drive cache location to hydrate before running science")
        c.add_argument("--push-cache", help="Drive cache location to sync after delivery")
        c.add_argument("--run-attempts", type=int, default=2)
        c.add_argument("--harness", help="free-text harness label for the handback (no host names)")
        c.add_argument("--cleanup", action=argparse.BooleanOptionalAction, default=None)
    for name in ("verify", "ingest"):
        p = sub.add_parser(name, help=f"{name} a handback directory")
        p.add_argument("directory")
    sub.add_parser("check", help="check handbacks already imported into the repository")
    s = sub.add_parser("status", help="show a cycle's step journal")
    s.add_argument("name")
    colab = sub.add_parser("colab", help="stage the notebook kit or ingest Colab T2 exports")
    csub = colab.add_subparsers(dest="colab_command", required=True)
    stage = csub.add_parser("stage")
    stage.add_argument("--notebook", choices=tuple(COLAB_NOTEBOOKS), default="higher-tiers")
    stage.add_argument("--force", action="store_true", help="upload and verify a kit again")
    ci = csub.add_parser("ingest")
    which = ci.add_mutually_exclusive_group(required=True)
    which.add_argument("--run")
    which.add_argument("--latest", action="store_true")
    which.add_argument("--all", action="store_true")
    ci.add_argument("--local", help="an already downloaded export folder (for routes that cannot see it)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.command == "contracts":
        print(json.dumps(handback.contracts(), indent=2))
        return 0
    if args.command == "env":
        print(json.dumps(env_summary(root), indent=2, default=str))
        return 0
    if args.command == "spool-drain":
        try:
            result = drain_spool(root)
        except OSError as exc:
            result = {"ok": False, "error": str(exc)}
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    if args.command in ("review", "t4"):
        try:
            directory = t4.confined_path(root, args.directory)
            if args.command == "review":
                result = t4.record_review(root, directory, decision=args.decision,
                                          reviewer=args.reviewer, rationale=args.rationale,
                                          candidate_id=args.candidate_id)
            else:
                packet = (t4.confined_path(root, args.spectra_packet) if args.spectra_packet is not None else None)
                result = t4.run_t4(root, directory, spectra_packet=packet,
                                   after_utc=args.after_utc, n_windows=args.windows)
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            return 1
        print(json.dumps(result, indent=2))
        return 0
    if args.command == "pull":
        from . import storage

        try:
            result = _pull_location(root, args.path, args.dest, ingest=args.ingest, verify=not args.no_verify)
        except (storage.StorageError, handback.HandbackError, OSError, ValueError,
                subprocess.SubprocessError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            return 1
        print(json.dumps(result, indent=2, default=str))
        return 1 if result.get("ok") is False else 0
    if args.command in ("cycle", "auto"):
        return cycle(root, args.recipe, env=args.env, name=args.name, deliver=args.deliver,
                     run_attempts=max(1, args.run_attempts), cleanup=args.cleanup,
                     acquisition=args.acquisition, harness=args.harness, scout_config=args.scout,
                     workers=args.workers, pull_cache=args.pull_cache, push_cache=args.push_cache,
                     **({"spool_deliver": True} if args.spool_deliver else {}))
    if args.command == "verify":
        found = handback.verify(Path(args.directory), repo=root)
        print(json.dumps({k: found.get(k) for k in ("id", "format", "ok", "problems", "warnings")}, indent=2))
        return 0 if found["ok"] else 1
    if args.command == "ingest":
        try:
            receipt = handback.ingest(Path(args.directory), root)
        except handback.HandbackError as exc:
            print(exc)
            return 1
        print(json.dumps({k: receipt[k] for k in ("id", "format", "manifest_sha256")} |
                         {"imported": len(receipt["imported"]), "retained_elsewhere": len(receipt["retained_elsewhere"])},
                         indent=2))
        return 0
    if args.command == "check":
        problems = handback.check_imported(root)
        print("\n".join(problems) or "all imported handbacks match their ingest receipts")
        return 1 if problems else 0
    if args.command == "status":
        state = Cycle(root, args.name)
        print(json.dumps(state.state, indent=2) if state.state else f"no cycle named {args.name}")
        return 0 if state.state else 1
    if args.colab_command == "stage":
        from . import storage

        try:
            result = colab_stage(root, notebook=args.notebook, force=args.force)
        except (storage.StorageError, OSError, ValueError, subprocess.SubprocessError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            return 1
        print(json.dumps(result, indent=2, default=str))
        return 0
    from . import colab_sync, storage
    route = None if args.local else storage.require_route(run=colab_sync._background_run)
    if args.local:
        runs = [args.run or Path(args.local).name]
    elif args.run:
        runs = [args.run]
    else:
        found = colab_exports(route)
        runs = found if args.all else found[-1:]
    results, failed = [], False
    for run in runs:
        try:
            results.append(colab_ingest(root, run, route=route, local=args.local))
        except Exception as exc:  # noqa: BLE001
            failed = True
            results.append({"id": run, "state": "rejected" if isinstance(exc, handback.HandbackError) else "error",
                            "error": str(exc)[-800:], **handback.classify_failure(str(exc))})
    print(json.dumps(results, indent=2))
    if failed and all(r.get("retryable") for r in results if r.get("state") == "error"):
        return EXIT_RETRY if any(r.get("state") == "error" for r in results) else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
