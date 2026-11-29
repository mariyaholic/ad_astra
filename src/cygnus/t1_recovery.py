"""Stage and track bounded retries for completed T1 sweep targets."""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

from . import cloud, handback
from .fileio import atomic_write_json, atomic_write_text
from .multi.scaffold import slug_for

LEDGER_SCHEMA = "cygnus.t1_recovery_ledger/1"
_RESOLVED_TIERS = {"T0", "T2", "T3", "closed"}
_EARLIEST = datetime.min.replace(tzinfo=timezone.utc)


def load_ledger(path: Path) -> dict:
    """Load saved retry state or initialize an empty ledger on first use."""
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": LEDGER_SCHEMA, "targets": {}}
    if (not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA
            or not isinstance(ledger.get("targets"), dict)):
        raise ValueError(f"invalid T1 recovery ledger: {path}")
    return ledger


def save_ledger(path: Path, ledger: dict) -> None:
    atomic_write_json(path, ledger)


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_utc(value: str) -> datetime:
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _format_utc(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _queue_rows(path: Path) -> tuple[str, dict[str, list[str]]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, [])
        bom_in_header = bool(header and header[0].startswith("\ufeff"))
        if bom_in_header:
            header[0] = header[0].lstrip("\ufeff")
        # Read the original header again to retain its quoting and line endings.
        stream.seek(0)
        header_text = "".join(islice(stream, reader.line_num)).lstrip("\ufeff")
        try:
            column = [h.strip() for h in header].index("name")
        except ValueError:
            return header_text, {}
        if bom_in_header or header[column] != "name":
            # The tier planner reads column names verbatim.
            header[column] = "name"
            output = io.StringIO(newline="")
            csv.writer(output).writerow(header)
            header_text = output.getvalue().lstrip("\ufeff")
        rows = {}
        for row in reader:
            if len(row) > column and (slug := slug_for(row[column])):
                rows.setdefault(slug, row)
    return header_text, rows


def _completed_batches(progress_paths: Sequence[Path]) -> Iterator[tuple[datetime | None, dict]]:
    completed = {}
    for path in progress_paths:
        try:
            progress = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(progress, dict) or progress.get("schema") != "cygnus.sweep_progress/1":
            continue
        for batch in progress.get("batches", []):
            if not isinstance(batch, dict) or batch.get("exit_code") not in (0, 75):
                continue
            cycle = batch.get("cycle")
            if not isinstance(cycle, str) or cycle.startswith("t1-recovery-"):
                continue
            if batch["exit_code"] == 75 and not (batch.get("targets") or batch.get("handback")):
                counts = batch.get("counts")
                if not isinstance(counts, dict) or not any(
                    key != "incomplete" and isinstance(value, (int, float)) and value > 0
                    for key, value in counts.items()
                ):
                    continue
            stamp = batch.get("finished_utc")
            try:
                finished = _parse_utc(stamp) if isinstance(stamp, str) else None
            except ValueError:
                finished = None
            previous = completed.get(cycle)
            if previous is None or (finished or _EARLIEST) >= (previous[0] or _EARLIEST):
                completed.pop(cycle, None)
                completed[cycle] = finished, batch
    yield from completed.values()


def discover_t1_targets(progress_paths: Sequence[Path], queue_path: Path, ledger: dict, *,
                        now_utc: datetime | None = None) -> int:
    """Add completed sweep targets and update pending retries against current exclusions and results."""
    targets = ledger["targets"]
    campaigns = next((parent / "campaigns" for parent in queue_path.resolve().parents
                      if (parent / "campaigns").is_dir()), queue_path.parent / "campaigns")
    repo_root = campaigns.parent
    frozen = cloud.FROZEN | {p.stem for p in campaigns.glob("*.yaml")}
    frozen |= {p.parent.name for p in campaigns.glob("*/REJECTION.md")}
    if (repo_root / ".git").exists():
        import subprocess
        from pathlib import PurePosixPath

        sparse = subprocess.run(["git", "config", "--bool", "core.sparseCheckout"], cwd=repo_root,
                                capture_output=True, text=True, check=False)
        if sparse.stdout.strip() == "true":
            tracked = subprocess.run(["git", "ls-files", "-z", "--", "campaigns/"], cwd=repo_root,
                                     capture_output=True, text=True, check=False)
            if tracked.returncode == 0:
                for rel in tracked.stdout.split("\0"):
                    parts = PurePosixPath(rel).parts
                    if len(parts) == 2 and parts[-1].endswith(".yaml"):
                        frozen.add(PurePosixPath(rel).stem)
                    elif len(parts) == 3 and parts[-1] == "REJECTION.md":
                        frozen.add(parts[1])
    for entry in targets.values():
        if entry["status"] == "pending" and entry["slug"] in frozen:
            entry.update(status="skipped_frozen", next_retry_utc=None)

    sources, source_order, resolutions = {}, {}, {}
    batches = sorted(_completed_batches(progress_paths), key=lambda item: item[0] or _EARLIEST)
    for order, (finished, batch) in enumerate(batches):
        incomplete = set(batch.get("incomplete", []))
        for target in batch.get("targets", []):
            slug, tier = target.get("slug"), target.get("tier")
            if not slug or slug in incomplete or target.get("status", "completed") != "completed":
                continue
            if tier == "T1":
                sources.setdefault(slug, (order, batch, target))
                if slug in targets and batch["cycle"] == targets[slug]["source_cycle"]:
                    source_order.setdefault(slug, order)
            elif tier in _RESOLVED_TIERS:
                resolutions[slug] = order, finished, tier

    for slug, (order, finished, tier) in resolutions.items():
        entry = targets.get(slug)
        if entry is None or entry["status"] != "pending":
            continue
        if slug in source_order:
            newer = order > source_order[slug]
        else:
            newer = finished is not None and finished > _parse_utc(entry["discovered_utc"])
        if newer:
            entry.update(status="recovered", final_tier=tier, next_retry_utc=None)

    new_targets = [
        (slug, batch, target) for slug, (order, batch, target) in sources.items()
        if slug not in targets and (slug not in resolutions or resolutions[slug][0] <= order)
    ]
    if not new_targets:
        return 0

    _, queue_rows = _queue_rows(queue_path)
    stamp = _format_utc(_utc(now_utc or datetime.now(timezone.utc)))
    for slug, batch, target in new_targets:
        queue_row_found = slug in queue_rows
        status = "pending"
        if slug in frozen:
            status = "skipped_frozen"
        elif not queue_row_found:
            status = "skipped_missing_queue"
        targets[slug] = {
            "slug": slug, "name": target.get("name"), "tic": target.get("tic"),
            "source_cycle": batch["cycle"], "source_handback": batch.get("handback"),
            "source_location": batch.get("location"), "discovered_utc": stamp,
            "status": status, "attempts": 0, "last_attempt_utc": None, "next_retry_utc": None,
            "final_tier": None, "recovery_cycle": None, "recovery_handback": None, "recovery_location": None,
            "queue_row_found": queue_row_found,
        }
    return len(new_targets)


def select_due_batch(ledger: dict, *, limit: int = 5, now_utc: datetime | None = None) -> list[dict]:
    """Choose eligible targets by fewest attempts, oldest discovery, then slug."""
    now = _utc(now_utc or datetime.now(timezone.utc))
    due = [entry for entry in ledger["targets"].values() if entry["status"] == "pending"
           and (entry["next_retry_utc"] is None or _parse_utc(entry["next_retry_utc"]) <= now)]
    return sorted(due, key=lambda e: (e["attempts"], _parse_utc(e["discovered_utc"]), e["slug"]))[:max(0, limit)]


def stage_recovery_batch(root: Path, cycle: str, base_recipe_path: Path, queue_path: Path,
                         entries: list[dict]) -> tuple[Path, Path]:
    """Write the selected queue and a cycle-specific cloud recipe."""
    import yaml

    cycle = handback.safe_id(cycle)
    header, rows = _queue_rows(queue_path)
    matched = [rows[entry["slug"]] for entry in entries if entry["slug"] in rows]
    if not matched:
        raise ValueError("no matching queue rows for T1 recovery batch")

    directory = root / "state/t1_recovery_queues"
    csv_path = directory / f"{cycle}.csv"
    recipe_path = directory / f"{cycle}.yaml"
    recipe = yaml.safe_load(base_recipe_path.read_text(encoding="utf-8"))
    if not isinstance(recipe, dict):
        raise TypeError("T1 recovery base recipe must be a mapping")
    recipe.update(queue=csv_path.relative_to(root).as_posix(), limit=len(matched), allow_prior_plans=True)
    output = io.StringIO(newline="")
    output.write(header)
    writer = csv.writer(output)
    writer.writerows(matched)
    atomic_write_text(csv_path, output.getvalue())
    atomic_write_text(recipe_path, yaml.safe_dump(recipe, sort_keys=False))
    return recipe_path, csv_path


def record_batch_outcome(ledger: dict, cycle: str, attempted_slugs: Sequence[str], targets: list[dict],
                         incomplete: Sequence[str], *, handback: str | None = None, location: str | None = None,
                         max_attempts: int = 3, backoff_hours: tuple[int, ...] = (6, 24),
                         now_utc: datetime | None = None) -> dict:
    """Record one outcome per attempt, counting pending T1 and incomplete retries separately."""
    if max_attempts > 1 and not backoff_hours:
        raise ValueError("backoff_hours must contain a delay when retries are enabled")
    now = _utc(now_utc or datetime.now(timezone.utc))
    stamp = _format_utc(now)
    tiers = {target["slug"]: target.get("tier") for target in targets}
    unfinished = set(incomplete)
    summary = {"recovered": 0, "still_t1": 0, "incomplete": 0, "exhausted": 0}
    for slug in attempted_slugs:
        entry = ledger["targets"].get(slug)
        if entry is None:
            continue
        attempts = entry["attempts"] + 1
        entry.update(attempts=attempts, last_attempt_utc=stamp, recovery_cycle=cycle,
                     recovery_handback=handback, recovery_location=location)
        tier = tiers.get(slug)
        if tier in _RESOLVED_TIERS:
            entry.update(status="recovered", final_tier=tier, next_retry_utc=None)
            summary["recovered"] += 1
        elif attempts >= max_attempts:
            entry.update(status="exhausted", final_tier=tier or "T1", next_retry_utc=None)
            summary["exhausted"] += 1
        else:
            delay = backoff_hours[min(attempts - 1, len(backoff_hours) - 1)]
            entry.update(status="pending", final_tier=None, next_retry_utc=_format_utc(now + timedelta(hours=delay)))
            summary["still_t1" if tier == "T1" and slug not in unfinished else "incomplete"] += 1
    return summary
