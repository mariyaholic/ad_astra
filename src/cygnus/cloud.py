"""Evidence-gated, resumable CPU campaigns for a repository checkout.

python -m cygnus.cloud plan cloud/workflow.yaml
python -m cygnus.cloud run state/cloud_runs/<id>/PLAN.json
python -m cygnus.cloud status state/cloud_runs/<id>/PLAN.json

Science remains in cygnus.multi, campaign.vet and the native analysis tools.
Earned tiers never stand in for executed stages or astrophysical confirmation.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path, PurePosixPath
from queue import SimpleQueue

from .campaign.tiers import decide, rank
from .config import WORKTREE, scratch_dir
from .fileio import archive_previous, atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc
from .skyrecord import SCHEMA, validate

STAGES = ("screen", "T2", "T3")
CODE_ROOT = Path(__file__).resolve().parents[2]
FROZEN = {"toi-224-01", "toi-2666-01", "toi-3500-02", "toi-7610-01", "toi-6695-01"}
DEFAULT_NULL = {"n_null": 300, "n_inject": 100, "min_n": 100}
# Capsules live outside campaigns/ and reports/: each stage keeps its own sky record with the target id,
# and nesting them under reports/ would publish duplicate ids. reports/handback-<id>/ is generated on ingest.
HANDBACK_BASE = "docs/handbacks"


def _emit_worker_event(root, lane, cycle, stage, *, slug=None, row=None):
    """Update the local lane table with a 250 ms non-blocking wall-clock cap."""
    if lane is None:
        return
    try:
        worker = threading.Thread(
            target=_write_worker_event,
            args=(root, lane, cycle, stage),
            kwargs={"slug": slug, "row": row},
            daemon=True,
        )
        worker.start()
        worker.join(timeout=0.25)
    except Exception:  # noqa: BLE001, S110 - Telemetry failures are isolated from science checkpoints.
        pass


def _write_worker_event(root, lane, cycle, stage, *, slug=None, row=None):
    try:
        from .targets import _tic_id

        path = Path(root) / os.environ.get("CYGNUS_LIVE_WORKERS_PATH", "state/live_workers.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                def acquire():
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                def acquire():
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            # Concurrent lanes hold the lock only for one small JSON rewrite. Wait up
            # to 200 ms so a slow runner does not drop an event; the caller's 250 ms
            # join still bounds the science thread.
            deadline = time.monotonic() + 0.2
            while True:
                try:
                    acquire()
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        return
                    time.sleep(0.005)

            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                state = {}
            workers = [
                worker for worker in state.get("workers", [])
                if (worker["cycle"], worker["lane"]) != (cycle, lane)
                or (stage is None and worker["slug"] != slug)
            ]
            events = state.get("recent_events", [])[-16:]
            if stage is not None:
                row = row or {}
                record = {
                    "lane": lane, "target": row.get("name"), "slug": slug, "tic": _tic_id(row.get("tic")),
                    "ra_deg": _finite_coord(row.get("ra_deg"), 0, 360, include_high=False),
                    "dec_deg": _finite_coord(row.get("dec_deg"), -90, 90),
                    "stage": stage, "cycle": cycle, "updated_utc": now_utc(),
                }
                workers.append(record)
                if not any(all(w[k] == record[k] for k in ("lane", "cycle", "slug", "stage"))
                           for w in state.get("workers", [])):
                    events = (events + [record])[-16:]
            tmp = None
            try:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                                 prefix=f".{path.name}.", delete=False) as stream:
                    tmp = Path(stream.name)
                    json.dump({"workers": workers[-32:], "recent_events": events}, stream, allow_nan=False)
                tmp.replace(path)
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001, S110 - Telemetry failures are isolated from science checkpoints.
        pass


def _finite_coord(value, low, high, *, include_high=True):
    try:
        value = float(value)
        return value if low <= value <= high and (include_high or value != high) else None
    except (TypeError, ValueError, OverflowError):
        return None


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def digest_receipt(receipt):
    """SHA-256 of a checkpoint file as atomic_write_json writes it, so a shipped copy can be rechecked."""
    return hashlib.sha256((json.dumps(receipt, indent=2, allow_nan=False, ensure_ascii=False) + "\n")
                          .encode("utf-8")).hexdigest()


def inside(root, rel):
    """Repository-relative paths only; reject traversal and symlink escapes."""
    rel = str(rel)
    parts = PurePosixPath(rel)
    if not rel or parts.is_absolute() or ".." in parts.parts or "\\" in rel or ":" in rel:
        raise ValueError("unsafe relative cloud path")
    path = Path(root) / rel
    if not path.resolve().is_relative_to(Path(root).resolve()) or any(
            p.is_symlink() for p in (path, *path.parents) if p != Path(root).parent):
        raise ValueError("cloud path escapes its root or uses a symlink")
    return path


def _shard_bucket(cid: str, total: int) -> int:
    return int.from_bytes(hashlib.sha256(cid.encode("utf-8")).digest()[:4], "big") % total


def normalize_config(config):
    config = deepcopy(config)
    allowed = {"schema", "queue", "limit", "max_tier", "budget", "discriminating_question", "seed",
               "null_params", "t3", "t3_prf_resolution", "source_max_age_hours", "max_source_queries",
               "retries", "acquisition", "mode", "nss", "shard", "allow_prior_plans"}
    if set(config) - allowed or config.get("schema") != "cygnus.cloud/1":
        raise ValueError("cloud config schema/keys are invalid")
    config.setdefault("allow_prior_plans", False)
    if type(config["allow_prior_plans"]) is not bool:
        raise ValueError("allow_prior_plans must be a boolean")
    if "shard" not in config and (os.environ.get("CYGNUS_SHARD_INDEX") or os.environ.get("CYGNUS_SHARD_TOTAL")):
        try:
            idx = int(os.environ.get("CYGNUS_SHARD_INDEX", "0"))
            total = int(os.environ.get("CYGNUS_SHARD_TOTAL", "1"))
        except ValueError as exc:
            raise ValueError("CYGNUS_SHARD_INDEX and CYGNUS_SHARD_TOTAL must be integers") from exc
        if total > 1:
            config["shard"] = {"index": idx, "total": total}
        elif idx != 0 or total != 1:
            raise ValueError("shard requires 1 <= total <= 64 and 0 <= index < total")
    if "shard" in config:
        shard = config["shard"]
        if (not isinstance(shard, dict) or set(shard) != {"index", "total"}
                or type(shard["index"]) is not int or type(shard["total"]) is not int
                or not 1 <= shard["total"] <= 64 or not 0 <= shard["index"] < shard["total"]):
            raise ValueError("shard requires integer index and total with 1 <= total <= 64 and 0 <= index < total")
    mode = config.setdefault("mode", "toi")
    if mode not in ("toi", "blind_transit", "nss_companion"):
        raise ValueError("cloud mode must be toi, blind_transit or nss_companion")
    if "nss" in config and (mode != "nss_companion" or not isinstance(config["nss"], dict)):
        raise ValueError("nss must be a mapping in nss_companion mode")
    if mode == "nss_companion":
        if "acquisition" in config:
            raise ValueError("nss_companion mode does not support acquisition")
        config.setdefault("nss", {})
    if config.get("max_tier", "T3") not in ("T0", "T1", "T2", "T3"):
        raise ValueError("cloud max_tier must be T0 through T3; T4 is not enabled")
    config.setdefault("max_tier", "T3")
    config.setdefault("limit", 5)
    if type(config["limit"]) is not int or not 1 <= config["limit"] <= 100:
        raise ValueError("limit must be an integer from 1 to 100")
    config.setdefault("seed", 20261017)
    if type(config["seed"]) is not int:
        raise ValueError("seed must be an integer")
    config.setdefault("source_max_age_hours", 24)
    config.setdefault("max_source_queries", config["limit"] * 2)
    config.setdefault("retries", 1)
    if type(config["retries"]) is not int or config["retries"] not in (0, 1):
        raise ValueError("retries must be 0 or 1")
    if type(config["max_source_queries"]) is not int or config["max_source_queries"] < 1:
        raise ValueError("max_source_queries must be a positive integer")
    if not math.isfinite(config["source_max_age_hours"]) or config["source_max_age_hours"] <= 0:
        raise ValueError("source_max_age_hours must be finite and positive")
    budget = {"scratch_mb": 1024, "stage_seconds": 1800, "run_seconds": 3600, "min_free_mb": 1024,
              **config.get("budget", {})}
    if set(budget) != {"scratch_mb", "stage_seconds", "run_seconds", "min_free_mb"} or any(
            type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in budget.values()):
        raise ValueError("budget fields must be finite positive numbers")
    config["budget"] = budget
    if config["max_tier"] == "T3" and not str(config.get("discriminating_question", "")).strip():
        raise ValueError("T3 needs a discriminating_question and budget")
    config["null_params"] = {**DEFAULT_NULL, **config.get("null_params", {})}
    if set(config["null_params"]) != set(DEFAULT_NULL) or any(
            type(v) is not int or v <= 0 for v in config["null_params"].values()):
        raise ValueError("null_params must contain positive integer trial counts")
    if config["null_params"]["min_n"] < 100:
        raise ValueError("cloud null gate requires min_n >= 100")
    t3 = {"tests": ["archive_metadata", "rv_fit", "prf_source_fit"], "archives": ["koa"],
          "inputs": {}, **config.get("t3", {})}
    if set(t3) - {"tests", "archives", "inputs", "auto_build"} or not isinstance(t3["inputs"], dict):
        raise ValueError("invalid T3 configuration")
    if type(t3.get("auto_build", False)) is not bool or type(config.get("t3_prf_resolution", False)) is not bool:
        raise ValueError("T3 auto_build and t3_prf_resolution must be booleans")
    if not t3["tests"] or len(set(t3["tests"])) != len(t3["tests"]) or any(
            t not in ("archive_metadata", "rv_fit", "prf_source_fit", "independent_sky") for t in t3["tests"]):
        raise ValueError("unsupported or duplicate T3 test")
    if not t3["archives"] or any(a not in ("koa", "eso") for a in t3["archives"]):
        raise ValueError("T3 metadata archives must be koa/eso")
    config["t3"] = t3
    queue = config.setdefault("queue", None)
    if queue is not None:
        if not isinstance(queue, str):
            raise ValueError("queue must be a relative path")
        inside(Path.cwd(), queue)
    elif mode == "toi":
        raise ValueError("toi mode requires a queue")
    return config


def code_identity():
    """Bind source bytes and relevant runtime versions, including notebook helpers."""
    files = sorted((CODE_ROOT / "src/cygnus").rglob("*.py"))
    files += [CODE_ROOT / "notebooks/higher_tiers/workflow.py", CODE_ROOT / "pyproject.toml"]
    source = {p.relative_to(CODE_ROOT).as_posix(): hashlib.sha256(
        p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in files}
    versions = {}
    for name in ("numpy", "scipy", "astropy", "astroquery", "matplotlib", "requests", "PyYAML", "pyvo"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=CODE_ROOT, capture_output=True, text=True, check=False)
    return {"source_sha256": digest(source), "files": source, "git_commit": git.stdout.strip() or None,
            "python": sys.version.split()[0], "platform": sys.platform, "packages": versions}


@lru_cache(maxsize=1)
def notebook_helpers():
    # Use the reviewed pure follow-up helpers without editing/rebuilding frozen notebook artifacts.
    # The trusted checkout file is included in code_identity, never supplied by remote content.
    return runpy.run_path(str(CODE_ROOT / "notebooks/higher_tiers/workflow.py"))


def plan_path(root, plan):
    return inside(root, f"state/cloud_runs/{plan['id']}/PLAN.json")


def report_dir(root, plan):
    return inside(root, f"{HANDBACK_BASE}/{plan['id']}")


def stage_dir(root, plan, cid, stage):
    if cid not in plan["targets"] or stage not in STAGES:
        raise ValueError("target/stage is outside the cloud plan")
    return inside(root, f"{HANDBACK_BASE}/{plan['id']}/targets/{cid}/{stage}")


def checkpoint_path(root, plan, cid, stage):
    stage_dir(root, plan, cid, stage)
    return inside(root, f"state/cloud_runs/{plan['id']}/checkpoints/{cid}.{stage}.json")


def _source_files(root, config):
    queue = inside(root, config["queue"]) if config.get("queue") else None
    acquisition = config.get("acquisition")
    receipt = inside(root, acquisition["path"]) if acquisition else None
    if receipt and sha256_file(receipt) != acquisition["sha256"]:
        raise ValueError("acquisition manifest changed")
    return queue, receipt


def _source_stamp(value):
    stamp = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("source retrieval time has no time zone")
    return stamp


def _blind_target(row):
    from .multi.scaffold import target_from_row

    return target_from_row(row, row.get("position_source") or "MAST/Gaia blind transit target", allow_blind=True)


def _blind_acquisition_targets(acquisition):
    from .cloud_scout import eligible_transit_products

    rows = {}
    for entry in eligible_transit_products(acquisition):
        product = entry["product"]
        target = deepcopy(product["target"])
        query = next(iter(product.get("queries") or entry.get("queries") or ()), {})
        stamp = entry.get("retrieved_utc") or acquisition.get("retrieved_utc")
        if stamp is not None:
            target["acquisition_retrieved_utc"] = stamp
        target["catalogue_retrieved_utc"] = target.get("catalogue_retrieved_utc") or query.get("retrieved_utc") or stamp
        target["catalogue_query"] = target.get("catalogue_query") or query.get("query")
        target["catalogue_endpoint"] = target.get("catalogue_endpoint") or (
            query.get("endpoint") if not product["target"].get("catalogue_query") else None)
        target["epoch"] = target.get("epoch") or target.get("position_epoch")
        identity = tuple(target.get(key) for key in ("name", "tic", "ra_deg", "dec_deg"))
        rows.setdefault(identity, target)
    return list(rows.values())


def make_plan(root, config, *, refresh=None):
    """Select a finite queue batch and refresh its exact catalogue identities."""
    from .batch import LedgerLock
    from .multi.scaffold import read_queue, slug_for, target_from_row
    from .targets import (
        EXO_TAP,
        TOI_COLUMNS,
        _tic_id,
        bulk_refresh_rows,
        refresh_queue_target,
    )

    root = Path(root).resolve()
    config = normalize_config(config)
    mode = config["mode"]
    queue, receipt = _source_files(root, config)
    source_path = queue or receipt
    source_sha256 = sha256_file(source_path) if source_path else None
    acquisition = None
    if receipt:
        from .cloud_scout import verified_acquisition
        acquisition = verified_acquisition(root, receipt)
    if mode == "nss_companion":
        from . import nss_cloud

        rows = read_queue(queue) if queue else list(nss_cloud.fetch_nss_candidates(config["nss"]))
    elif mode == "blind_transit" and acquisition is not None:
        rows = _blind_acquisition_targets(acquisition)
    elif queue:
        rows = read_queue(queue)
    else:
        raise ValueError("blind_transit mode requires a queue or verified acquisition receipt")
    taken = {p.stem for p in (root / "campaigns").glob("*.yaml")}
    taken |= {p.parent.name for p in (root / "campaigns").glob("*/REJECTION.md")}
    sparse = subprocess.run(["git", "config", "--bool", "core.sparseCheckout"], cwd=root,
                            capture_output=True, text=True, check=False)
    if sparse.stdout.strip() == "true":
        tracked = subprocess.run(["git", "ls-files", "-z", "--", "campaigns/"], cwd=root,
                                 capture_output=True, text=True, check=True)
        for name in tracked.stdout.split("\0"):
            parts = PurePosixPath(name).parts
            if len(parts) == 2 and parts[-1].endswith(".yaml"):
                taken.add(PurePosixPath(name).stem)
            elif len(parts) == 3 and parts[-1] == "REJECTION.md":
                taken.add(parts[1])
    if queue or mode != "nss_companion":
        rows.sort(key=lambda r: (float(r.get("rank") or math.inf), r.get("name") or ""))
    selection, selected, seen = [], {}, set()
    queries = 0
    lock_path = root / "state/cloud_selection"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = LedgerLock(lock_path)
    lock.acquire()
    try:
        if not config.get("allow_prior_plans", False):
            for prior in (root / "state/cloud_runs").glob("*/PLAN.json"):
                taken.update(json.loads(prior.read_text())["targets"])
        shard = config.get("shard")
        shard_index, shard_total = (shard["index"], shard["total"]) if shard else (0, 1)
        bulk_fetch = None
        if mode == "toi" and refresh is None:
            candidates, tics, candidate_ids = [], set(), set()
            for row in rows:
                cid = slug_for(row.get("name", ""))
                if cid in FROZEN or cid in taken or cid in candidate_ids:
                    continue
                if shard_total > 1 and _shard_bucket(cid, shard_total) != shard_index:
                    continue
                candidate_ids.add(cid)
                tic = _tic_id(row.get("tic"))
                if tic is None or tic in tics:
                    continue
                tics.add(tic)
                candidates.append(row)
                if len(tics) >= config["max_source_queries"]:
                    break
            if candidates:
                try:
                    bulk_fetch = bulk_refresh_rows(candidates)
                except Exception:  # noqa: BLE001, S110 - Each bounded lookup can still query TAP directly.
                    pass
        for order, row in enumerate(rows, 1):
            cid = slug_for(row.get("name") or "")
            item = {"id": cid, "name": row.get("name"), "rank": row.get("rank", order if not queue else None),
                    "rationale": row.get("rationale", "queue ordering; not a measurement")}
            uses_query = mode == "toi" or (queue is not None and mode == "nss_companion") or (
                mode == "blind_transit" and refresh is not None)
            if not cid:
                state, reason = "excluded", "target name cannot form a campaign identifier"
            elif cid in FROZEN:
                state, reason = "excluded", "frozen/retracted specialist target"
            elif cid in taken or cid in seen:
                state, reason = "excluded", "already claimed, analysed or duplicated"
            elif shard_total > 1 and _shard_bucket(cid, shard_total) != shard_index:
                bucket = _shard_bucket(cid, shard_total)
                state, reason = "excluded", f"assigned to shard {bucket}/{shard_total} (runner handles {shard_index}/{shard_total})"
            elif len(selected) >= config["limit"]:
                state, reason = "excluded", "outside this finite batch limit"
            elif uses_query and queries >= config["max_source_queries"]:
                state, reason = "excluded", "source-query budget exhausted"
            elif mode != "toi":
                queries += int(uses_query)
                try:
                    if mode == "blind_transit":
                        current = dict(row)
                        if refresh is not None:
                            current.update(refresh(deepcopy(row)))
                        if current.get("name") != row.get("name"):
                            raise ValueError("exact source identity changed")
                        target = _blind_target(current)
                        if acquisition is not None and any(
                                target[key] != _blind_target(row)[key] for key in ("ra_deg", "dec_deg", "tic")):
                            raise ValueError("refreshed coordinates or TIC differ from the acquisition target")
                        _source_stamp(current.get("catalogue_retrieved_utc"))
                        if current.get("acquisition_retrieved_utc") is not None:
                            _source_stamp(current["acquisition_retrieved_utc"])
                        current.update(target)
                        reason = ("eligible target from the verified acquisition receipt" if acquisition is not None
                                  else "blind target selected from the coordinate queue")
                    else:
                        current = (refresh or nss_cloud.refresh_nss_target)(deepcopy(row)) if queue else row
                        if queue:
                            if not row.get("gaia_dr3_id") or str(current.get("gaia_dr3_id")) != row["gaia_dr3_id"]:
                                raise ValueError("exact Gaia source ID changed or is missing")
                            current = {**current, "name": row["name"]}
                        nss_cloud.validate_nss_target_row(current)
                        reason = "validated Gaia NSS solution selected"
                    item.update(endpoint=current.get("catalogue_endpoint"), query=current.get("catalogue_query"),
                                request_utc=current.get("catalogue_retrieved_utc"))
                    selected[cid] = current
                    state = "selected"
                except (Exception, SystemExit) as exc:  # noqa: BLE001 - Keep other target lookups running.
                    state, reason = "lookup_failed", f"{type(exc).__name__}: {exc}"
            else:
                queries += 1
                try:
                    tic = _tic_id(row.get("tic"))
                    if tic is None:
                        raise ValueError("invalid TIC identifier")
                    query, request_utc = getattr(bulk_fetch, "_provenance", {}).get(tic) or (
                        f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE tid = {tic}", now_utc())
                    item.update(endpoint=EXO_TAP, query=query, request_utc=request_utc)
                    if refresh is not None:
                        current = refresh(deepcopy(row))
                    elif bulk_fetch is not None:
                        current = refresh_queue_target(deepcopy(row), fetch=bulk_fetch)
                    else:
                        current = refresh_queue_target(deepcopy(row))
                    item["endpoint"] = current.get("catalogue_endpoint", EXO_TAP)
                    query = current.get("catalogue_query")
                    if query is not None:
                        item["query"] = query
                    if retrieved_utc := current.get("catalogue_retrieved_utc"):
                        item["request_utc"] = retrieved_utc
                    if current["name"] != row["name"] or _tic_id(current["tic"]) != tic:
                        raise ValueError("exact source identity changed")
                    if not query or not retrieved_utc:
                        raise ValueError("exact source provenance is missing")
                    stamp = datetime.fromisoformat(retrieved_utc.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError("source retrieval time has no time zone")
                    target = target_from_row(current, "NASA Exoplanet Archive TOI table")
                    if any(target.get(k) is None or not math.isfinite(target[k]) for k in ("ra_deg", "dec_deg", "t0_bjd")):
                        raise ValueError("source coordinates/epoch are unusable")
                    selected[cid] = current
                    state, reason = "selected", "exact TOI/TIC row refreshed; queue rank is a dated heuristic"
                except (Exception, SystemExit) as exc:  # noqa: BLE001 - Keep other target lookups running.
                    state, reason = "lookup_failed", f"{type(exc).__name__}: {exc}"
            seen.add(cid)
            selection.append({**item, "state": state, "reason": reason})
        body = {"schema": "cygnus.cloud_plan/1", "created_utc": now_utc(), "config": config,
                "queue_sha256": source_sha256, "code": code_identity(),
                "targets": selected, "selection": selection}
        plan = {"id": "cloud-" + digest(body)[:16], **body}
        path = plan_path(root, plan)
        if path.exists():
            raise ValueError("plan already exists; resume its exact PLAN.json")
        atomic_write_json(path, plan)
        write_report(root, plan)
        return plan
    finally:
        lock.release()


def load_plan(root, path):
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    body = {k: v for k, v in plan.items() if k != "id"}
    if plan.get("id") != "cloud-" + digest(body)[:16] or plan.get("schema") != "cygnus.cloud_plan/1":
        raise ValueError("plan lineage changed")
    if Path(path).resolve() != plan_path(root, plan).resolve():
        raise ValueError("plan path differs from its lineage")
    config = plan["config"]
    queue, receipt = _source_files(root, config)
    source = queue or receipt
    if source is None and config.get("mode", "toi") != "nss_companion":
        raise ValueError("plan is missing its source queue or acquisition receipt")
    if (sha256_file(source) if source else None) != plan["queue_sha256"]:
        raise ValueError("source queue changed; create a new plan")
    if code_identity() != plan["code"]:
        raise ValueError("source/runtime version changed; create a new plan")
    return plan


ARTIFACT_CHECKS = {"Box fit finds a dip", "Detrending alternatives", "Red-noise significance",
                   "Background / centroid / pointing", "Common mode (same camera/CCD)"}


def retain_vetting_checks(record, report):
    """Retain every native event check without inventing canonical tier passes."""
    checks = {c["name"]: c for c in record["checks"]}
    for event in report.get("events", []):
        for name, (state, note) in event.get("checks", {}).items():
            key = f"Dated follow-up T2 {event['label']}: {name}"
            checks[key] = {"name": key, "state": state, "note": note,
                           "source": "native campaign vet; vetting/vetting.json"}
    return {**record, "checks": list(checks.values())}


def _gate_spec(config):
    spec = {"budget": config["budget"], "discriminating_question": config.get("discriminating_question")}
    if "t3_prf_resolution" in config:
        spec["t3_prf_resolution"] = config["t3_prf_resolution"]
    return spec


def gate(record, config):
    decision = decide(record, spec=_gate_spec(config))
    escalation = any(c["name"].startswith("Known-signal recovery") and c["state"] == "failed"
                     for c in record.get("checks", []))
    artifacts = [c["name"] for c in record.get("checks", [])
                 if c["state"] == "failed" and c["name"].startswith("Dated follow-up T2 ") and
                 c["name"].partition(": ")[2] in ARTIFACT_CHECKS]
    return {**decision.as_dict(), "escalation": escalation or bool(artifacts), "artifact_blockers": artifacts}


class _ForbiddenStageArtifact(ValueError):
    pass


def _stage_files(out, *, hash_files=True):
    if out.is_symlink():
        raise _ForbiddenStageArtifact("checkpoint artifact symlink is forbidden")
    files = {}
    for p in sorted(out.rglob("*")):
        if p.is_symlink():
            raise _ForbiddenStageArtifact("checkpoint artifact symlink is forbidden")
        if p.is_file():
            if p.name.lower().endswith((".fits", ".fits.gz", ".sqlite", ".sqlite-wal", ".sqlite-shm")):
                raise _ForbiddenStageArtifact("bulk/ledger file in scientific artifact directory")
            if hash_files:
                files[p.relative_to(out).as_posix()] = sha256_file(p)
    return files


def _require_scoped_t3_tests(localization, tests):
    if localization == "inconclusive" and any(name != "prf_source_fit" for name in tests):
        raise ValueError("scoped T3 permits PRF resolution only until localization passes")


def _stage_decision(root, plan, cid, stage, *, upstream_localization=None):
    import yaml

    from .multi.scaffold import target_from_row
    config = plan["config"]
    mode = config.get("mode", "toi")
    if stage != "screen" and (mode == "nss_companion" or rank(stage) > rank(config["max_tier"])):
        raise ValueError("stage is outside the configured workflow or tier ceiling")
    out = stage_dir(root, plan, cid, stage)
    _stage_files(out, hash_files=False)
    record = json.loads((out / "sky_record.json").read_text())
    problems = validate(record, Path(root))
    proof = json.loads((out / "STAGE.json").read_text())
    if problems or record.get("id") != cid or record.get("status") != "completed":
        raise ValueError("checkpoint needs a valid, matching completed sky record: " + "; ".join(problems))
    row = plan["targets"][cid]

    if mode == "nss_companion":
        from . import nss_cloud

        nss_cloud.validate_nss_target_row(row)
        spec = yaml.safe_load((out / "SPEC.yaml").read_text())
        targets, positions = spec.get("targets", []), record.get("targets", [])
        if (len(targets) != 1 or len(positions) != 1 or
                positions[0].get("name") != row["name"] or
                targets[0].get("name") != row["name"] or
                str(targets[0].get("gaia_dr3_id")) != str(row["gaia_dr3_id"]) or
                str(positions[0].get("gaia_dr3_id")) != str(row["gaia_dr3_id"]) or
                any(targets[0].get(k) != row[k] for k in ("ra_deg", "dec_deg")) or
                any(positions[0].get(k) != row[k] for k in ("ra_deg", "dec_deg"))):
            raise ValueError("checkpoint target/source identity differs from the exact row")
        source_row_path = out / "SOURCE_ROW.json"
        if source_row_path.is_file():
            saved_row = json.loads(source_row_path.read_text())
            if (str(saved_row.get("gaia_dr3_id")) != str(row["gaia_dr3_id"]) or
                    any(saved_row.get(k) != row[k] for k in ("name", "ra_deg", "dec_deg"))):
                raise ValueError("checkpoint source row identity differs from the exact row")
    else:
        blind = mode == "blind_transit"
        expected = _blind_target(row) if blind else target_from_row(row, "exact source")
        spec = yaml.safe_load((out / "SPEC.yaml").read_text())
        targets, positions = spec.get("targets", []), record.get("targets", [])
        keys = ("name", "tic", "ra_deg", "dec_deg")
        if not blind:
            keys += ("t0_bjd", "period_days")
        if (len(targets) != 1 or len(positions) != 1 or positions[0].get("name") != expected["name"] or
                any(targets[0].get(k) != expected[k] for k in keys) or
                (blind and (spec.get("veto") or
                            any(positions[0].get(k) != expected[k] for k in ("ra_deg", "dec_deg"))))):
            raise ValueError("checkpoint target/source identity or ephemeris differs from the exact row")
    if proof.get("stage") != stage or proof.get("complete") is not True:
        raise ValueError("checkpoint has no completed stage execution proof")
    decision = gate(record, plan["config"])
    if stage == "screen":
        summary_path = out / "runner/RUN_SUMMARY.json"
        screen_step = "nss_screen" if mode == "nss_companion" else "native_screen"
        if mode == "nss_companion" and not summary_path.is_file():
            summary_path = out / "RUN_SUMMARY.json"
        summary = json.loads(summary_path.read_text())
        if summary.get("complete") is not True or screen_step not in proof.get("executed", []):
            raise ValueError("screen checkpoint is incomplete")
    elif stage == "T2":
        if not all((out / rel).is_file() for rel in ("SOURCE_RECORD.json", "period_aliases.json", "vetting/vetting.json")):
            raise ValueError("T2 checkpoint lacks defining-event source/vet artifacts")
        helpers = notebook_helpers()
        source = json.loads((out / "SOURCE_RECORD.json").read_text())
        aliases = json.loads((out / "period_aliases.json").read_text())
        vet = json.loads((out / "vetting/vetting.json").read_text())
        if not helpers["fitted_defining_events"](source, vet, aliases):
            raise ValueError("T2 checkpoint lacks a measurable defining vet event")
        if decision["tier"] != "closed":
            products = {c["product"] for c in aliases["candidates"]}
            rows = json.loads((out / "event_null.json").read_text())["events"]
            if not any(r.get("product") in products and r.get("observed", {}).get("state") == "measured" and
                       type(r.get("observed", {}).get("depth_ppm")) in (int, float) and
                       math.isfinite(r["observed"]["depth_ppm"]) for r in rows):
                raise ValueError("T2 checkpoint lacks a measured/covered defining event null")
    else:
        tests = json.loads((out / "diagnostics.json").read_text())["tests"]
        loc = upstream_localization if upstream_localization is not None else decision["localization"]
        _require_scoped_t3_tests(loc, (*tests, *proof.get("executed", ())))
        if set(tests) != set(plan["config"]["t3"]["tests"]) or not all(r.get("ran") for r in tests.values()):
            raise ValueError("T3 checkpoint has missing/unexecuted diagnostics")
    return {"earned": decision["tier"], "run_at": stage, "decision": decision,
            "evidence": record.get("evidence"), "status": "completed"}


def save_stage(root, plan, cid, stage):
    out = stage_dir(root, plan, cid, stage)
    upstream = None if stage == "screen" else STAGES[STAGES.index(stage) - 1]
    previous = verify_stage(root, plan, cid, upstream) if upstream else None
    if upstream and previous is None:
        raise ValueError("checkpoint lacks verified upstream stage")
    if previous and (previous["decision"]["escalation"] or previous["earned"] == "closed" or
                     rank(previous["earned"]) < rank(stage)):
        raise ValueError("checkpoint upstream tier gate is not satisfied")
    decision = _stage_decision(root, plan, cid, stage,
                               upstream_localization=previous["decision"]["localization"] if previous else None)
    payload = {"lineage_sha256": digest(plan), "artifacts": _stage_files(out), "decision": decision,
               "decision_sha256": digest(decision),
               "upstream_sha256": sha256_file(checkpoint_path(root, plan, cid, upstream)) if upstream else None}
    atomic_write_json(checkpoint_path(root, plan, cid, stage), payload)
    return decision


def verify_stage(root, plan, cid, stage):
    path = checkpoint_path(root, plan, cid, stage)
    if not path.exists():
        return None
    try:
        receipt = json.loads(path.read_text())
        if receipt["lineage_sha256"] != digest(plan) or receipt["artifacts"] != _stage_files(stage_dir(root, plan, cid, stage)):
            raise ValueError("checkpoint artifact set or hash changed")
        prior = None
        if stage != "screen":
            previous = STAGES[STAGES.index(stage) - 1]
            prior = verify_stage(root, plan, cid, previous)
            if prior is None or receipt["upstream_sha256"] != sha256_file(
                    checkpoint_path(root, plan, cid, previous)):
                raise ValueError("checkpoint upstream changed")
            if prior["decision"]["escalation"] or prior["earned"] == "closed" or rank(prior["earned"]) < rank(stage):
                raise ValueError("checkpoint upstream tier gate is not satisfied")
        decision = _stage_decision(root, plan, cid, stage,
                                   upstream_localization=prior["decision"]["localization"] if prior else None)
        if receipt["decision"] != decision or receipt["decision_sha256"] != digest(decision):
            raise ValueError("checkpoint decision changed")
        return decision
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {cid}/{stage} checkpoint: {exc}") from exc


def read_attempts(path):
    """Only an incomplete final append is recoverable; corrupt complete/interior rows fail closed."""
    if not path.exists():
        return [], False
    raw = path.read_text(encoding="utf-8")
    lines, entries = raw.splitlines(), []
    for index, line in enumerate(lines):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            if index == len(lines) - 1 and not raw.endswith("\n"):
                return entries, True
            raise ValueError("cloud attempt journal has a corrupt complete/interior row")
    return entries, False


def _target_board_row(root, plan, cid):
    completed = {}
    for stage in STAGES:
        found = verify_stage(root, plan, cid, stage)
        if found:
            completed[stage] = found
    latest = next(reversed(completed.values()), None)
    nxt, reason = "screen", "not screened"
    if latest:
        earned, current = latest["earned"], latest["run_at"]
        if earned == "closed":
            nxt, reason = None, latest["decision"]["reason"]
        elif latest["decision"]["escalation"]:
            nxt = None
            reason = ("failed native artifact checks; review required: " +
                      "; ".join(latest["decision"]["artifact_blockers"]) if
                      latest["decision"]["artifact_blockers"] else "covered positive control failed; review required")
        elif current == "T3":
            nxt, reason = None, "requested T3 diagnostics executed; evidence unchanged"
        elif plan["config"].get("mode") == "nss_companion":
            nxt, reason = None, "Gaia NSS screening completed"
        elif current == "T2":
            nxt = "T3" if rank(earned) >= 3 and rank(plan["config"]["max_tier"]) >= 3 else None
            reason = ("T2 gates passed; T3 budget/question supplied" if nxt else
                      "; ".join(latest["decision"]["blockers"]) or "configured tier ceiling")
        else:
            nxt = "T2" if rank(earned) >= 2 and rank(plan["config"]["max_tier"]) >= 2 else None
            reason = ("T1 gates passed and the target qualifies for T2 vetting" if nxt else
                      "; ".join(latest["decision"]["blockers"]) or "configured tier ceiling")
    return {"earned": latest["earned"] if latest else None,
            "run_at": latest["run_at"] if latest else None,
            "evidence": latest["evidence"] if latest else None,
            "completed_stages": list(completed), "next_stage": nxt, "reason": reason}


_PRIVATE_PATH_RE = re.compile(r"(/home/[^/\s\"']+/|/Users/[^/\s\"']+/|[A-Za-z]:\\Users\\[^\\\s\"']+\\)")


def _sanitize_error_text(text, root):
    if not isinstance(text, str) or not text:
        return text
    out = text.replace(str(Path(root).resolve()), "<repo>")
    try:
        out = out.replace(str(Path.home().resolve()), "<home>")
    except RuntimeError:
        pass
    return _PRIVATE_PATH_RE.sub("<home>/", out)


def board(root, plan):
    rows = {cid: _target_board_row(root, plan, cid) for cid in plan["targets"]}
    journal = plan_path(root, plan).parent / "ATTEMPTS.jsonl"
    attempts, interrupted = read_attempts(journal)
    for attempt in attempts:
        if attempt.get("target") in rows:
            clean = dict(attempt)
            if clean.get("error"):
                clean["error"] = _sanitize_error_text(clean["error"], root)
            rows[attempt["target"]]["last_attempt"] = clean
    if interrupted:
        for row in rows.values():
            row["journal_warning"] = "interrupted final attempt-log append; verified checkpoints retained"
    return rows


def write_report(root, plan):
    from .colab import build_manifest
    from .multi.scaffold import position_epoch

    config = plan["config"]
    mode = config.get("mode", "toi")
    out = report_dir(root, plan)
    out.mkdir(parents=True, exist_ok=True)
    rows = board(root, plan)
    atomic_write_json(out / "tier_board.json", {"schema": "cygnus.cloud_board/1", "run": plan["id"], "targets": rows})
    lines = ["# Cloud campaign readout", "", "<!-- cygnus:generated-draft -->", "",
             "Earned tiers are derived from verified sky records; run_at records executed stages.",
             "No automatic scientific evidence promotion. Missing tests are not passes.", "",
             "| Target | Queue rank | Earned | Executed | Next | Reason |",
             "| --- | --- | --- | --- | --- | --- |"]
    for cid, row in rows.items():
        last = row.get("last_attempt", {})
        if last.get("state") not in (None, "ok"):
            lines.append(f"<!-- Last attempt for {cid}: {last['state']}; {last.get('reason') or 'see attempt log'} -->")
        lines.append(f"| {plan['targets'][cid]['name']} | {plan['targets'][cid].get('rank', '')} | {row['earned']} | "
                     f"{row['run_at']} | {row['next_stage']} | "
                     f"{(last.get('reason') or row['reason']).replace('|', '/')} |")
    for cid, row in rows.items():
        source = plan["targets"][cid]
        ra, dec = float(source["ra_deg"]), float(source["dec_deg"])
        position = (f"Catalogue position: {ra:.8f}, {dec:.8f} deg; ICRS, epoch J2015.5." if mode == "toi" else
                    f"Catalogue position {ra:.8f}, {dec:.8f} deg in ICRS at epoch {position_epoch(source)}.")
        lines += ["", f"## {source['name']}", "", position,
                  f"Ranking rationale: {str(source.get('rationale') or 'dated queue heuristic').replace(chr(10), ' ')}."]
        if row["run_at"]:
            leaf = stage_dir(root, plan, cid, row["run_at"])
            rec = json.loads((leaf / "sky_record.json").read_text())
            lines += [(f"Evidence: {rec.get('evidence') or 'no candidate evidence level'}. "
                       f"[Stage report](targets/{cid}/{row['run_at']}/REPORT.md)."),
                      "Product IDs: " + ", ".join(p["id"] for p in rec.get("products", [])) + "."]
            null_path = leaf / "event_null.json"
            if null_path.exists():
                for item in json.loads(null_path.read_text()).get("events", []):
                    observed, null = item.get("observed", {}), item.get("null", {})
                    if observed.get("state") == "measured":
                        lines.append(f"Measured event BJD: {item['event_bjd']}; depth {observed['depth_ppm']:.3f} ppm. "
                                     f"Empirical null exceedances: {null.get('n_exceed', 'unavailable')}/"
                                     f"{null.get('n_covered', 'unavailable')} covered trials; finite resolution, not Gaussian significance.")
            severity = {"failed": 3, "inconclusive": 2, "not_tested": 1, "passed": 0}
            concern = max(rec.get("checks", []), key=lambda c: severity[c["state"]], default=None)
            if concern:
                lines.append(f"Strongest recorded concern: {concern['name']} — {concern['state']}; {concern.get('note', '')}.")
        lines.append("Next test/action: " + (row.get("last_attempt", {}).get("reason") or row["reason"]) + ".")
    lines += ["", "Read each target's stage REPORT.md, sky_record.json, source receipts and diagnostics.",
              "Queue order is a dated heuristic. Empirical k/N nulls are selection-touched, not search-wide FAP.",
              "A same-pixel reduction is not independent sky support. T4 and publication are not executed."]
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    atomic_write_json(out / "SELECTION.json", {"queue_sha256": plan["queue_sha256"], "rows": plan["selection"]})
    atomic_write_json(out / "ENVIRONMENT.json", plan["code"])
    atomic_write_json(out / "LINEAGE.json", plan)
    receipts = {}
    for cid in plan["targets"]:
        for stage in STAGES:
            path = checkpoint_path(root, plan, cid, stage)
            if path.exists():
                receipts[f"{cid}.{stage}"] = json.loads(path.read_text())
    atomic_write_json(out / "CHECKPOINTS.json", receipts)
    source = config.get("queue") or (config.get("acquisition") or {}).get("path") or "Live Gaia NSS selection"
    source_hash = f" with SHA-256 `{plan['queue_sha256']}`" if plan["queue_sha256"] else ""
    atomic_write_text(out / "SEARCH_LOG.md", "# Cloud search log\n\n" +
                      f"Plan `{plan['id']}` used `{source}`{source_hash}.\n" +
                      f"Rows accounted: {len(plan['selection'])}; selected: {len(rows)}; " +
                      f"excluded/lookup failed: {len(plan['selection']) - len(rows)}.\n" +
                      "SELECTION.json retains every exclusion and ranking rationale. Exact refreshed rows/config are in LINEAGE.json.\n" +
                      "Per-stage logs and records identify actual products, queries, epochs, thresholds and failures.\n")
    rel = out.relative_to(Path(root)).as_posix()
    active = bool(rows) and any(r["next_stage"] for r in rows.values())
    source_errors = any(r["state"] == "lookup_failed" for r in plan["selection"])
    targets = [{"name": row["name"], "ra_deg": float(row["ra_deg"]), "dec_deg": float(row["dec_deg"]),
                "frame": "ICRS", "epoch": "J2015.5" if mode == "toi" else position_epoch(row),
                "position_source": ("NASA Exoplanet Archive exact TOI row" if mode == "toi" else
                                    row.get("position_source") or "Gaia DR3 NSS solution")}
               for row in plan["targets"].values()]
    atomic_write_json(out / "sky_record.json", {"schema": SCHEMA, "id": plan["id"],
        "title": "Cloud campaign execution audit", "kind": "workflow audit",
        "status": "draft" if not targets else "running" if active else "completed",
        "outcome": "pipeline_check" if targets else "not_run", "evidence": None, "date": now_utc()[:10],
        "summary": "Operational audit only. Read per-target scientific records; no discovery or evidence promotion is claimed.",
        "report": rel + "/REPORT.md", "search_log": rel + "/SEARCH_LOG.md", "targets": targets, "products": [],
        "checks": [{"name": "Dated follow-up cloud execution", "state": "inconclusive" if active or source_errors else "passed",
                    "note": "Execution state only; scientific checks are in per-target records.", "source": "verified stage checkpoints"}]})
    entries = build_manifest(out, [p.name for p in out.iterdir()
                                   if p.name not in ("MANIFEST.sha256", "HANDBACK.json", "IMPORTED.sha256")])
    atomic_write_text(out / "MANIFEST.sha256", "# Cloud capsule: every retained file except this manifest\n" +
                      "".join(f"{value}  {name}\n" for name, value in entries.items()))
    return out / "REPORT.md"


def _stop_child(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=30, check=False)
    else:
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name != "nt":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=5)


def _scratch_files(scratch):
    for path in scratch.rglob("*"):
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISREG(info.st_mode):
            yield path, info.st_size


def _scratch_size(scratch):
    return sum(size for _, size in _scratch_files(scratch))


def supervise(argv, cwd, log, scratch, *, timeout_s, max_bytes, min_free_bytes, env=None,
              budget_root=None, budget_lock=None, worker_max_bytes=None):
    """Bound an owned worker. Scratch is sampled, so a single response can overshoot the cap."""
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    started, peak, reason = time.monotonic(), 0, None
    scratch_resolved = scratch.resolve()
    budget_root = Path(budget_root).resolve() if budget_root is not None else scratch_resolved

    def space():
        with budget_lock if budget_lock is not None else nullcontext():
            worker_size = peer_size = 0
            for path, file_size in _scratch_files(budget_root):
                if path.is_relative_to(scratch_resolved):
                    worker_size += file_size
                else:
                    peer_size += file_size
            size = worker_size + peer_size
            if worker_max_bytes is not None:
                if worker_size > worker_max_bytes:
                    return size, "worker scratch byte budget exceeded"
            elif size > max_bytes:
                return size, "managed scratch byte budget exceeded"
            if shutil.disk_usage(budget_root).free < min_free_bytes:
                return size, "minimum free scratch space breached"
            return size, None

    options = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == "nt" else {"start_new_session": True})
    with Path(log).open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, **options)
        try:
            while process.poll() is None:
                if time.monotonic() - started >= timeout_s:
                    reason = "stage/run wall-clock budget exceeded"
                    _stop_child(process)
                    break
                size, reason = space()
                peak = max(peak, size)
                if reason:
                    _stop_child(process)
                    break
                time.sleep(min(0.25, max(0.0, timeout_s - (time.monotonic() - started))))
        finally:
            _stop_child(process)
    final_size, final_reason = space()
    peak = max(peak, final_size)
    if reason is None and final_reason:
        reason = f"{final_reason} at worker completion"
    return {"state": "budget_stopped" if reason else "ok" if process.returncode == 0 else "failed",
            "returncode": process.returncode, "seconds": round(time.monotonic() - started, 3),
            "scratch_bytes_peak": peak, "reason": reason}


def run_diagnostics(root, record, inputs, requested, **kwargs):
    from .cloud_diagnostics import run_diagnostics as run
    return run(root, record, inputs, requested, **kwargs)


def _paths(spec, out, root):
    """Only change execution/output paths, retaining exact measured/source parameters."""
    spec = deepcopy(spec)
    rel = out.relative_to(root).as_posix()
    spec["outputs"] = rel
    spec.setdefault("record", {}).update(path=rel + "/sky_record.json", report=rel + "/REPORT.md",
                                         search_log=rel + "/SEARCH_LOG.md")
    spec["_path"] = out / "SPEC.yaml"
    return spec


def _write_spec(spec):
    import yaml
    atomic_write_text(spec["_path"], yaml.safe_dump({k: v for k, v in spec.items() if k != "_path"}, sort_keys=False))


def _record_paths(record, spec):
    record = deepcopy(record)
    record.update(spec=spec["outputs"] + "/SPEC.yaml", report=spec["record"]["report"],
                  search_log=spec["record"]["search_log"], generated_by="cygnus.cloud", generated_utc=now_utc())
    return record


def _draft_files(out, spec, root, source=None):
    from .ledger import Ledger
    from .multi.runner import Context, write_record

    for name in ("REPORT.md", "SEARCH_LOG.md"):
        atomic_write_text(out / name, "<!-- cygnus:generated-draft -->\n\n# Incomplete cloud attempt\n\nNo completed stage is claimed.\n")
    if source:
        rec = _record_paths(source, spec)
        rec.update(status="draft", outcome="not_run", evidence=None,
                   summary="This stage is incomplete. The completed upstream evidence is retained in SOURCE_RECORD.json.")
        atomic_write_json(out / "sky_record.json", rec)
    else:
        # A valid draft remains even if a native call raises before its final record write.
        led = Ledger(":memory:")
        try:
            write_record(Context(spec, led, root), False)
        finally:
            led.close()


def _followup_report(out, record, stage, notes):
    lines = ["<!-- cygnus:generated-draft -->", "", f"# {stage} follow-up: {record['id']}", "",
             f"Evidence remains **{record.get('evidence')}**. No automatic promotion.", "", *notes, "",
             "| Check | State | Note |", "| --- | --- | --- |"]
    lines += [f"| {c['name']} | {c['state']} | {c.get('note', '').replace('|', '/')} |" for c in record["checks"]]
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    atomic_write_text(out / "SEARCH_LOG.md", "# Follow-up search log\n\n" + "\n".join(notes) +
                      "\nSource inputs and exact methods are retained in SOURCE_RECORD.json, SOURCE_SPEC.yaml and runner receipts.\n")


def _archive_stage(root, plan, cid, stage, out):
    history = inside(root, f"state/cloud_runs/{plan['id']}/history/{cid}")
    history.mkdir(parents=True, exist_ok=True)
    dest = history / stage
    archive_previous(dest, "previous_attempt")
    os.replace(out, dest)


def _record_blind_events(out):
    """Carry measured screen epochs into the native vet and null input format."""
    from .priorart import review_event_time_prior_art

    screen_path = out / "runner/residual_screen.json"
    products = json.loads(screen_path.read_text())["result"]["per_product"] if screen_path.is_file() else {}
    events = []
    for pid, product in products.items():
        for event in product["distinct_events_outside_veto"]:
            time_bjd, residual = event["mid_time_BJD_like"], event["deepest_median_residual"]
            if event["persistent"] and time_bjd is not None and residual is not None and residual < 0:
                events.append({"product": pid, "event_bjd": time_bjd, "depth_ppm": -residual * 1e6,
                               "n_allowed": 0, "allowed_periods_days": []})
    if not events:
        return
    prior_path = out / "runner/prior_art.json"
    catalogues = json.loads(prior_path.read_text())["result"]["targets"] if prior_path.is_file() else {}
    timing, state, note = review_event_time_prior_art(catalogues, events)
    if not catalogues:
        state, note = "not_tested", "Published ephemerides were unavailable for the measured epochs."
    atomic_write_json(out / "period_aliases.json", {"reference_epoch_bjd": None, "candidates": events,
                                                   "event_time_screen": timing})
    path = out / "sky_record.json"
    record = json.loads(path.read_text())
    record.update(outcome="lead", evidence="Unverified lead")
    checks = {c["name"]: c for c in record["checks"]}
    fetch_path = out / "runner/fetch_products.json"
    fetched = json.loads(fetch_path.read_text())["result"]["products"] if fetch_path.is_file() else {}
    native_vet_supported = all(
        p.get("archive", "MAST") == "MAST" and p.get("format", "spoc_lc") in ("spoc_lc", "tess_lc")
        for p in fetched.values())
    for name, check_state, check_note in (
            ("Period aliases (blind transit events)", "inconclusive" if native_vet_supported else "not_tested",
             "Persistent dips supply measured epochs. Their recurrence and orbital period remain undetermined."
             if native_vet_supported else "Native T2 vetting requires TESS SPOC light curves."),
            ("Event-time prior art", state, note)):
        checks[name] = {"name": name, "state": check_state, "note": check_note, "source": "period_aliases.json"}
    record["checks"] = list(checks.values())
    atomic_write_json(path, record)


def _blind_blend_check(out, record, report, aliases, target):
    """Compare the saved Gaia neighbour fluxes with the fitted blind-event depths."""
    from .multi.measure_steps import CHECK_BLEND, CHECK_IDENT_PM

    path = out / "stellar_context.json"
    if not path.is_file() or not any(c["name"] == CHECK_IDENT_PM and c["state"] == "passed" for c in record["checks"]):
        return
    source = json.loads(path.read_text()).get(target["name"], {})
    census = source.get("dilution", {})
    neighbours = census.get("neighbours", [])
    match = source.get("match") or {}
    fits = notebook_helpers()["fitted_defining_events"](record, report, aliases)
    if (not fits or not census.get("computed") or len(neighbours) != census.get("n_neighbours") or
            census.get("neighbours_without_g") or source.get("n_rows", 500) >= 500 or
            (target.get("gaia_dr3_id") and str(match.get("source_id")) != str(target["gaia_dr3_id"]))):
        return
    depth = min(event["fit"]["depth_ppm"] - 3 * event["fit"]["depth_err_ppm"] for event in fits)
    brightest = max((n["max_depth_ppm_if_fully_eclipsed"] for n in neighbours), default=0)
    state = "passed" if depth > brightest else "inconclusive"
    note = (f"The lowest fitted depth after subtracting three reported uncertainties is {depth:.1f} ppm. "
            f"The largest possible dip from the listed Gaia neighbours is {brightest:.1f} ppm "
            "under full eclipse and the recorded Gaia G flux and aperture assumptions.")
    checks = {c["name"]: c for c in record["checks"]}
    checks[CHECK_BLEND] = {"name": CHECK_BLEND, "state": state, "note": note,
                           "source": "stellar_context.json and vetting/vetting.json"}
    record["checks"] = list(checks.values())


def run_stage(root, plan, cid, stage):
    """One in-process worker body. CLI run supervises it in a bounded child process."""
    import yaml

    from .campaign import steps
    from .campaign import vet as vet_module
    from .campaign.runner import Context
    from .campaign.tiers import require_tier, unmapped_checks
    from .cloud_diagnostics import render_t3_dossier, synthesize_t3_verdict
    from .ledger import Ledger
    from .multi import runner as multi_runner
    from .multi import scaffold as multi_scaffold

    root = Path(root).resolve()
    if cid in FROZEN:
        raise PermissionError("routine cloud execution cannot reopen a frozen/retracted specialist target")
    state = _target_board_row(root, plan, cid)
    if state["next_stage"] != stage:
        raise ValueError(f"stage gate: {cid} next stage is {state['next_stage']}, not {stage}")
    config = plan["config"]
    mode = config.get("mode", "toi")
    row = plan["targets"][cid]
    lane_env = os.environ.get("CYGNUS_LIVE_LANE", "")
    lane = int(lane_env) if lane_env in ("0", "1", "2", "3", "4", "5", "6", "7") else None

    def emit(stage_name):
        _emit_worker_event(root, lane, os.environ.get("CYGNUS_LIVE_CYCLE", plan["id"]),
                           stage_name, slug=cid, row=row)

    def screen_echo(message):
        if message.startswith(("[fetch_products] completed", "[fetch_products] reused ")):
            emit("screen")
        print(message)

    if stage == "screen" and (mode != "nss_companion" or row.get("catalogue_retrieved_utc")):
        stamp = _source_stamp(row.get("catalogue_retrieved_utc"))
        if (datetime.now(timezone.utc) - stamp).total_seconds() > config["source_max_age_hours"] * 3600:
            raise ValueError("exact source row is too old; generate a fresh plan")
    out = stage_dir(root, plan, cid, stage)
    if out.exists():
        _archive_stage(root, plan, cid, stage, out)
    out.mkdir(parents=True, exist_ok=True)
    ledger_path = plan_path(root, plan).parent / "ledger.sqlite"
    led = Ledger(ledger_path)
    upstream_localization = None
    try:
        if stage == "screen" and mode == "nss_companion":
            from . import nss_cloud

            emit("screen")
            nss_cloud.validate_nss_target_row(row)
            nss_cloud.run_nss_screen(root, out, row, config, ledger=led, cid=cid)
            executed, complete = ["nss_screen"], True
        elif stage == "screen":
            if mode == "blind_transit":
                target = _blind_target(row)
                target.update(t0_bjd=None, period_days=None)
                source = f"blind target selection retrieved {row['catalogue_retrieved_utc']}"
            else:
                target = multi_scaffold.target_from_row(row, "NASA Exoplanet Archive TOI table")
                source = f"exact TOI/TIC refresh {row['catalogue_retrieved_utc']}; {row['catalogue_query']}"
            spec = _paths(yaml.safe_load(multi_scaffold.spec_for(target, parent=None, origin=source,
                                                               seed=plan["config"]["seed"])), out, root)
            if plan["config"].get("acquisition"):
                from .cloud_scout import pinned_inputs
                spec["input"] = {"products": pinned_inputs(root, plan, cid)}
                for item in spec["steps"]:
                    if "fetch_products" in item:
                        item["fetch_products"].pop("from_targets", None)
            for item in spec["steps"]:
                if "fetch_products" in item:
                    item["fetch_products"]["max_product_bytes"] = int(plan["config"]["budget"]["scratch_mb"] * 1024**2)
            _write_spec(spec)
            atomic_write_json(out / "SOURCE_ROW.json", row)
            _draft_files(out, spec, root)
            emit("fetch")
            progress_hook = {"echo": screen_echo} if lane is not None else {}
            multi_runner.run(spec["_path"], ledger=led, root=root, **progress_hook)
            if mode == "blind_transit":
                _record_blind_events(out)
            multi_scaffold.draft_report(spec, root)
            executed, complete = ["native_screen"], True
        else:
            previous = STAGES[STAGES.index(stage) - 1]
            src = stage_dir(root, plan, cid, previous)
            base = json.loads((src / "sky_record.json").read_text())
            spec = _paths(yaml.safe_load((src / "SPEC.yaml").read_text()), out, root)
            gate_spec = _gate_spec(plan["config"])
            require_tier(base, stage, spec=gate_spec)
            if stage == "T3":
                upstream_localization = decide(base, spec=gate_spec).localization
                _require_scoped_t3_tests(upstream_localization, plan["config"]["t3"]["tests"])
            # Keep receipts/context available for native vet. Original stage stays byte-identical.
            shutil.copytree(src, out, dirs_exist_ok=True)
            atomic_write_text(out / "SOURCE_SPEC.yaml", (src / "SPEC.yaml").read_text())
            atomic_write_json(out / "SOURCE_RECORD.json", base)
            _write_spec(spec)
            _draft_files(out, spec, root, base)
            if stage == "T2":
                products = json.loads((src / "runner/fetch_products.json").read_text())["result"]["products"]
                aliases = json.loads((src / "period_aliases.json").read_text())
                helpers = notebook_helpers()
                spec.update(runner="cygnus.campaign", input={"products": helpers["pinned_source_products"](
                    base, products, spec["targets"][0])}, steps=[{"fetch_products": {}}, {"event_null": plan["config"]["null_params"]}])
                _write_spec(spec)
                ctx = Context(spec, led, root)
                ctx.step = "fetch_products"
                emit("fetch")
                with led.recorded_run(f"cygnus.campaign:{cid}:cloud-T2:fetch_products", seed=ctx.seed) as receipt:
                    ctx.run_id = receipt.id
                    got = steps.step_fetch_products(ctx, {})
                    ctx._results["fetch_products"] = got
                    atomic_write_json(out / "runner/fetch_products.json", {"result": got, "run_id": receipt.id})
                emit("t2_vet")
                with led.recorded_run(f"cygnus.campaign:{cid}:cloud-T2:vet", seed=ctx.seed):
                    if mode == "blind_transit" and not spec["targets"][0].get("tic"):
                        vet_target = {"tic": None, **spec["targets"][0]}
                        report = vet_module.vet({**spec, "targets": [vet_target]}, root, neighbours=False)
                    else:
                        report = vet_module.vet(spec, root)
                    if not helpers["fitted_defining_events"](base, report, aliases):
                        raise ValueError("T2 native vet has no measurable defining event")
                base = helpers["merge_vetting"](base, report)
                base = retain_vetting_checks(base, report)
                if mode == "blind_transit":
                    _blind_blend_check(out, base, report, aliases, spec["targets"][0])
                executed = ["fetch_products", "vet"]
                if decide(base, spec={}).tier == "closed":
                    null = {"events": [], "skipped_closed": True}
                    for name in ("Event-epoch null exceedance (k/N)", "Event-depth injection-recovery"):
                        ctx.check(name, "not_tested", "fresh vet closed the route; event-identity review required")
                    atomic_write_json(out / "event_null.json", null)
                else:
                    ctx.step = "event_null"
                    ctx._results["period_aliases"] = aliases
                    emit("null")
                    with led.recorded_run(f"cygnus.campaign:{cid}:cloud-T2:event_null", seed=ctx.seed) as receipt:
                        ctx.run_id = receipt.id
                        null = steps.step_event_null(ctx, plan["config"]["null_params"])
                        if not any(e.get("product") in products and e.get("observed", {}).get("state") == "measured"
                                   for e in null.get("events", [])):
                            raise ValueError("T2 native null has no covered/measured defining event")
                        executed.append("event_null")
                emit("t2_vet")
                atomic_write_json(out / "runner/event_null.json", {"result": null, "checks": ctx.checks})
                checks = {c["name"]: c for c in base["checks"]}
                for name, check in ctx.checks.items():
                    checks[name] = {"name": name, "state": check["state"], "note": check["note"], "source": "native T2 tool"}
                base["checks"] = list(checks.values())
                # Native vet can retrieve target pixels and neighbour light curves outside the
                # initial fetch step. Preserve their actual hashes without exporting FITS.
                known = {p["id"] for p in base.get("products", [])}
                ancillary = []
                for path in sorted(scratch_dir(f"campaign_{cid}").rglob("*.fits")):
                    if path.name not in known:
                        ancillary.append({"id": path.name, "archive": "MAST", "sha256": sha256_file(path),
                                          "bytes": path.stat().st_size,
                                          "format": "tess_tpf" if path.name.endswith("_tp.fits") else
                                                    "spoc_lc" if path.name.endswith("_lc.fits") else "fits"})
                base["products"] = base.get("products", []) + ancillary
                atomic_write_json(out / "FOLLOWUP_PRODUCTS.json", {"ancillary": ancillary})
                complete = True
                notes = ["Exact source products/events reused without rescreening.",
                         f"Native vet groups: {len(report['events'])}; null rows: {len(null['events'])}.",
                         f"Random seed: {ctx.seed}; null parameters: {json.dumps(plan['config']['null_params'])}.",
                         "Local empirical nulls are selection-touched diagnostics, not original-search FAP."]
            else:
                target = dict(spec["targets"][0])
                aliases = json.loads((src / "period_aliases.json").read_text())
                report = json.loads((src / "vetting/vetting.json").read_text())
                target["defining_events"] = {e["label"]: e["fit"]["mid_bjd"] for e in notebook_helpers()[
                    "fitted_defining_events"](base, report, aliases)}
                t3 = plan["config"]["t3"]
                spec.update(schema="cygnus.cloud_stage/1", runner="cygnus.cloud", stage="T3", steps=[],
                            t3=t3, targets=[target], **gate_spec)
                _write_spec(spec)
                inputs = t3["inputs"].get(cid, {})
                with led.recorded_run(f"cygnus.campaign:{cid}:cloud-T3:diagnostics", seed=spec["random_seed"]):
                    result = run_diagnostics(root, base, inputs, t3["tests"], target=target, archives=t3["archives"],
                                             stage_dir=src, out_dir=out, auto_build=t3.get("auto_build", False))
                atomic_write_json(out / "diagnostics.json", result)
                complete = result["complete"]
                executed = [name for name, row in result["tests"].items() if row["ran"]]
                checks = {c["name"]: c for c in base["checks"]}
                for name, test in result["tests"].items():
                    key = f"Dated follow-up T3 {name}"
                    checks[key] = {"name": key, "state": test["state"], "note": test["note"],
                                   "source": "diagnostics.json"}
                sky = result["tests"].get("independent_sky", {})
                if sky.get("ran") and sky.get("state") in ("passed", "failed", "inconclusive", "not_tested"):
                    key = "Independent-epoch confirmation (T3)"
                    checks[key] = {"name": key, "state": sky["state"], "note": sky["note"], "source": "diagnostics.json"}
                base["checks"] = list(checks.values())
                verdict = synthesize_t3_verdict(base, result, target)
                atomic_write_json(out / "INPUTS.json", {**inputs, **result.get("packets", {})})
                atomic_write_json(out / "T3_VERDICT.json", verdict)
                atomic_write_text(out / "T3_DOSSIER.md", render_t3_dossier(base, result, verdict, target))
                notes = ["Diagnostic results and input provenance are in diagnostics.json.",
                         "T3_VERDICT.json and T3_DOSSIER.md record the recommendation for human review."]
            rec = _record_paths(base, spec)
            if unmapped_checks([rec]):
                raise ValueError("follow-up emitted an unmapped scientific check")
            rec["status"] = "completed" if complete else "running"
            atomic_write_json(out / "sky_record.json", rec)
            _followup_report(out, rec, stage, notes)
        record = json.loads((out / "sky_record.json").read_text())
        if record.get("evidence") not in (None, "Unverified lead"):
            raise ValueError("automated cloud evidence exceeds the Unverified lead cap")
        atomic_write_json(out / "STAGE.json", {"stage": stage, "complete": complete, "executed": executed,
                                                "finished_utc": now_utc()})
        if complete:
            # The supervisor alone commits a checkpoint after final resource checks. A worker
            # that exits between samples cannot certify its own over-budget completion.
            return _stage_decision(root, plan, cid, stage, upstream_localization=upstream_localization)
        return {"status": "blocked", "reason": "requested diagnostics lack usable inputs or archive access"}
    finally:
        led.close()


def run_plan(root, plan, *, max_workers: int = 1):
    from .batch import TRANSIENT, LedgerLock, close_orphan_runs

    root = Path(root).resolve()
    state = plan_path(root, plan).parent
    managed = scratch_dir(f"cloud/{plan['id']}")
    budget = plan["config"]["budget"]
    max_workers = min(8, max(1, max_workers))
    parallel = max_workers > 1
    lock = LedgerLock(state / "ledger.sqlite")
    guard = threading.Lock()
    space_lock = threading.Lock()
    lock.acquire()
    deadline = time.monotonic() + budget["run_seconds"]
    journal = state / "ATTEMPTS.jsonl"
    max_bytes = int(budget["scratch_mb"] * 1024**2)
    min_free = int(budget["min_free_mb"] * 1024**2)
    worker_max_bytes = max_bytes // max_workers if parallel else None
    resource_options = ({"budget_root": managed, "budget_lock": space_lock, "worker_max_bytes": worker_max_bytes}
                        if parallel else {})

    def append_attempt(result):
        with journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(result, allow_nan=False) + "\n")

    def failed_target(cid, result):
        append_attempt(result)
        close_orphan_runs(state / "ledger.sqlite", cid, "cloud attempt incomplete/failed")
        if not parallel:
            write_report(root, plan)
        return False

    def archive_forbidden_stage(cid, stage):
        out = inside(report_dir(root, plan), f"targets/{cid}") / stage
        try:
            _stage_files(out, hash_files=False)
        except _ForbiddenStageArtifact as exc:
            _archive_stage(root, plan, cid, stage, out)
            return str(exc)
        return None

    cycle = os.environ.get("CYGNUS_LIVE_CYCLE", plan["id"])
    workers_path = os.environ.get("CYGNUS_LIVE_WORKERS_PATH", str(root / "state/live_workers.json"))
    shared_ratelimit = os.environ.get("CYGNUS_RATELIMIT_DIR", "").strip() or str(scratch_dir("ratelimit"))
    shared_spoc_db = os.environ.get("CYGNUS_SPOC_DB", "").strip()
    if not shared_spoc_db:
        candidate_spoc_db = scratch_dir() / "indexes" / "spoc_lc.sqlite"
        if candidate_spoc_db.is_file():
            shared_spoc_db = str(candidate_spoc_db)
    lanes = SimpleQueue()
    for lane in range(max_workers):
        lanes.put(lane)

    def run_target(cid, lane):
        scratch = inside(managed, f"targets/{cid}") if parallel else managed
        for stage in STAGES:
            current = _target_board_row(root, plan, cid)
            if current["next_stage"] != stage:
                continue
            if time.monotonic() >= deadline:
                return False
            print(f"{cid}: {stage}; earned={current['earned']}", flush=True)
            if stage == "screen" and plan["config"].get("acquisition"):
                from .cloud_scout import seed_products
                _emit_worker_event(root, lane, cycle, "fetch", slug=cid, row=plan["targets"][cid])
                with guard:
                    try:
                        if parallel:
                            seed_products(root, plan, cid, scratch, budget_root=managed,
                                          worker_max_bytes=worker_max_bytes)
                        else:
                            seed_products(root, plan, cid, scratch)
                    except Exception as exc:  # noqa: BLE001 - Other targets can finish after a seed failure.
                        return failed_target(cid, {
                            "target": cid, "stage": stage, "attempt": 1, "utc": now_utc(), "state": "failed",
                            "returncode": None, "reason": "could not seed acquired products",
                            "error": f"{type(exc).__name__}: {exc}",
                        })
            result = None
            for attempt in range(plan["config"]["retries"] + 1):
                with guard:
                    if time.monotonic() >= deadline:
                        break
                    close_orphan_runs(state / "ledger.sqlite", cid, "exclusive cloud worker resume")
                log = state / "logs" / f"{cid}.{stage}.{time.time_ns()}.log"
                env = {**os.environ, "CYGNUS_SCRATCH": str(scratch), "CYGNUS_RATELIMIT_DIR": shared_ratelimit,
                       "MPLBACKEND": "Agg", "PYTHONUNBUFFERED": "1", "OMP_NUM_THREADS": "1",
                       "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
                if shared_spoc_db:
                    env["CYGNUS_SPOC_DB"] = shared_spoc_db
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if stage != "T3":
                    start = "screen" if plan["config"].get("mode") == "nss_companion" else "fetch"
                    _emit_worker_event(root, lane, cycle, start, slug=cid, row=plan["targets"][cid])
                env.update(CYGNUS_LIVE_WORKERS_PATH=workers_path, CYGNUS_LIVE_LANE=str(lane),
                           CYGNUS_LIVE_CYCLE=cycle)
                result = supervise([sys.executable, "-m", "cygnus.cloud", "--root", str(root), "_worker",
                                    str(plan_path(root, plan)), cid, stage], root, log, scratch,
                                   timeout_s=min(budget["stage_seconds"], remaining), max_bytes=max_bytes,
                                   min_free_bytes=min_free, env=env, **resource_options)
                if parallel and result["state"] == "ok" and time.monotonic() >= deadline:
                    result.update(state="budget_stopped", reason="stage/run wall-clock budget exceeded")
                if result["returncode"] == 2 and result["state"] == "failed":
                    result.update(state="blocked", reason="requested diagnostics lack usable inputs or archive access")
                tail = " / ".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-4:])
                result.update(target=cid, stage=stage, attempt=attempt + 1, utc=now_utc(),
                              log=log.relative_to(root).as_posix(),
                              error=_sanitize_error_text(tail, root) if result["returncode"] else None)
                with guard:
                    if result["state"] == "ok":
                        try:
                            save_stage(root, plan, cid, stage)
                        except Exception as exc:  # noqa: BLE001 - Journal the checkpoint failure for this target.
                            archive_forbidden_stage(cid, stage)
                            result.update(state="failed", reason="could not save stage checkpoint",
                                          error=_sanitize_error_text(f"{type(exc).__name__}: {exc}", root))
                            return failed_target(cid, result)
                    else:
                        forbidden = archive_forbidden_stage(cid, stage)
                        if forbidden:
                            result["reason"] = result["reason"] or forbidden
                    append_attempt(result)
                    if not parallel:
                        write_report(root, plan)
                if result["state"] == "ok":
                    break
                if result["state"] in ("budget_stopped", "blocked") or not any(s.lower() in tail.lower() for s in TRANSIENT):
                    break
            if result is None or result["state"] != "ok":
                with guard:
                    close_orphan_runs(state / "ledger.sqlite", cid, "cloud attempt incomplete/failed")
                return False
        return True

    def run_lane(cid):
        lane = lanes.get()
        try:
            return run_target(cid, lane)
        finally:
            _emit_worker_event(root, lane, cycle, None, slug=cid)
            lanes.put(lane)

    try:
        attempts, interrupted = read_attempts(journal)
        if interrupted:
            archive_previous(journal, "interrupted_append")
            atomic_write_text(journal, "".join(json.dumps(row) + "\n" for row in attempts))
        if parallel:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                results = list(executor.map(run_lane, plan["targets"]))
        else:
            results = [run_lane(cid) for cid in plan["targets"]]
    finally:
        try:
            # Build the manifest after the workers exit and while the writer lock is held.
            with guard:
                write_report(root, plan)
        finally:
            lock.release()
    source_failed = not plan["targets"] and any(r["state"] == "lookup_failed" for r in plan["selection"])
    return 1 if source_failed or not all(results) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(WORKTREE), help="repository root (default: current Cygnus checkout)")
    sub = parser.add_subparsers(dest="command", required=True)
    plan_parser = sub.add_parser("plan", help="refresh exact rows and freeze a bounded target plan")
    plan_parser.add_argument("config")
    plan_parser.add_argument("--acquisition", help="use a verified scout ACQUISITION.json and acquired transit queue")
    sub.add_parser("sources", help="show actual archive scouting/download capabilities")
    scout_parser = sub.add_parser("scout", help="discover a finite target/product sample or resume its PLAN.json")
    scout_parser.add_argument("config")
    acquire_parser = sub.add_parser("acquire", help="download a verified SCOUT.json within its budget")
    acquire_parser.add_argument("scout")
    for command in (scout_parser, acquire_parser):
        command.add_argument("--workers", type=int, default=1, help="concurrent workers (1 through 8)")
    for name in ("run", "status", "report"):
        command = sub.add_parser(name)
        command.add_argument("plan")
        if name == "run":
            command.add_argument("--workers", type=int, default=1, help="concurrent targets (1 through 8)")
    worker = sub.add_parser("_worker", help="internal supervised stage; use run")
    worker.add_argument("plan")
    worker.add_argument("target")
    worker.add_argument("stage", choices=STAGES)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    max_workers = min(8, max(1, getattr(args, "workers", 1)))
    if args.command in ("sources", "scout", "acquire"):
        from . import cloud_scout
        if args.command == "sources":
            print(json.dumps(cloud_scout.inventory(), indent=2))
            return 0
        if args.command == "scout":
            import yaml
            path = inside(root, args.config)
            value = path if path.suffix == ".json" else yaml.safe_load(path.read_text())
            result = cloud_scout.scout(root, value, max_workers=max_workers)
            print((cloud_scout.capsule(root, result) / "SCOUT.json").relative_to(root).as_posix())
        else:
            result = cloud_scout.acquire(root, args.scout, max_workers=max_workers)
            print((cloud_scout.capsule(root, result) / "ACQUISITION.json").relative_to(root).as_posix())
        if args.command == "acquire":
            return 0 if any(r.get("state") == "downloaded" for r in result["products"]) else 1
        return 0 if result.get("targets") else 1
    if args.command == "plan":
        import yaml
        config = yaml.safe_load(inside(root, args.config).read_text(encoding="utf-8"))
        if args.acquisition:
            from .cloud_scout import bridge_config
            config = bridge_config(root, config, args.acquisition)
        plan = make_plan(root, config)
        print(plan_path(root, plan).relative_to(root).as_posix())
        print(f"Selected {len(plan['targets'])}; accounted {len(plan['selection'])} queue rows; no science run.")
        return 0
    plan = load_plan(root, Path(args.plan) if Path(args.plan).is_absolute() else inside(root, args.plan))
    if args.command == "run":
        return run_plan(root, plan, max_workers=max_workers)
    if args.command == "_worker":
        result = run_stage(root, plan, args.target, args.stage)
        print(json.dumps(result, indent=2), flush=True)
        return 0 if result.get("status") == "completed" else 2
    if args.command == "report":
        from .batch import LedgerLock
        lock = LedgerLock(plan_path(root, plan).parent / "ledger.sqlite")
        lock.acquire()
        try:
            path = write_report(root, plan)
        finally:
            lock.release()
    else:  # status is read-only and can inspect completed checkpoints while a worker runs
        path = report_dir(root, plan) / "REPORT.md"
    print(json.dumps(board(root, plan), indent=2))
    print(path.relative_to(root).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
