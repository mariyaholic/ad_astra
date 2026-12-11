"""Signed public telemetry and deterministic replay for the Cygnus observatory."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import re
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Sequence
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Condition, Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

TOPIC = "cygnus-astraea-live-v7-m98"
KEY_ID = "cygnus-live-2026-11-27"
PINNED_PUBKEY_RAW_B64U = "b5_bQEAnvnzHPS_oge7ib8Au7rX3jTVDiElduTtUFro"
PINNED_PUBKEY_SPKI_B64 = "MCowBQYDK2VwAyEAb5/bQEAnvnzHPS/oge7ib8Au7rX3jTVDiElduTtUFro="
MAX_ENVELOPE_BYTES = 3500
_MAX_JOURNAL_BYTES = 2 * 1024**2
_MAX_INGEST_BYTES = 131072
_MAX_TARGET_HISTORY = 40
_PEER_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
_PEER_WRITE_LOCK = Lock()
_HANDBACK_PATH = re.compile(r"docs/handbacks/cloud-[0-9a-f]{16}")

_FRAME_SCHEMA = "cygnus.live_frame/2"
_SSE_SCHEMA = "cygnus.live_frame/3"
_TARGETS_SCHEMA = "cygnus.live_targets/1"
_INTERVAL_MIN = {_FRAME_SCHEMA: 30, _SSE_SCHEMA: 2}
_TIERS = {"T0", "T1", "T2", "T3", "closed", "incomplete"}
_KINDS = {"heartbeat", "delta", "batch_done"}
_STAGES = {"idle", "fetch", "screen", "null", "t2_vet", "deliver", "triage_gate", "held_out", "prf_fit", "dispose"}
_ID = re.compile(r"[A-Za-z0-9_-]+")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# Dots within labels are reserved for numeric suffixes such as TOI-5633.01.
_LABEL = re.compile(r"(?:(?:[^\W_]|[ _()+,−–·-])|(?<=[0-9])\.(?=[0-9]))+", re.UNICODE)
_HOST = re.compile(
    r"(?:Colab|Cloud|Local|Kaggle|CI)(?: (?:CPU|GPU|TPU|runner|worker))?"
    r"(?: \([1-9][0-9]{0,2} vCPU\)| \((?:T4|L4|A100|H100|v5e)\))?"
)
_SENSITIVE = re.compile(
    r"(?:\b(?:localhost|stdout|stderr|traceback|password|credential|bearer)\b"
    r"|(?:api[_ -]?key|private[_ -]?key|access[_ -]?token)"
    r"|(?:gh[pousr]_|github_pat_|sk-|AKIA|ASIA)[A-Za-z0-9_-]{12,})",
    re.IGNORECASE,
)
_PUBLIC_SOURCE = re.compile(
    r"https://(?:exofop\.ipac\.caltech\.edu/tess/target\.php\?id=[0-9]+"
    r"|github\.com/mariyaholic/ad_astra/blob/(?:main|[0-9a-f]{7,40})/"
    r"reports/[a-z0-9-]+/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:md|json))"
)
_TARGET_NUMBERS = ("depth_ppm", "depth_err_ppm", "event_bjd", "tmag", "period_days")
_TARGET_FIELDS = {
    "slug", "name", "tic", "batch", "ra_deg", "dec_deg", "frame", "epoch",
    "tier", "disposition", "time_scale", "loc", "source_url", *_TARGET_NUMBERS,
}
_BODY_FIELDS = {
    "run", "seq", "utc", "kind", "expected_interval_s", "session", "host",
    "processed_targets", "target_goal", "n_batches", "spoc_sectors",
    "tier_totals", "current_cycle", "workers", "recent_batches",
}
_STAMP_FIELDS = {"run", "seq", "utc", "kind", "expected_interval_s"}
_WORKER_FIELDS = {"lane", "target", "stage", "ra_deg", "dec_deg"}
_EVENT_FIELDS = _WORKER_FIELDS | {"slug", "tic", "cycle", "updated_utc"}
_CYCLE = re.compile(r"(?:sweep-1000|t1-recovery|t2-triage)-(?:(?P<run>[A-Za-z0-9_-]+)-)?b[0-9]+")
_SSE_ORIGINS = {
    "https://cygnus-sky.pages.dev",
    "https://mariyaholic.github.io",
    "https://mariyaholic-group.gitlab.io",
}


def _fields(value: object, required: set[str], optional: tuple[str, ...] = ()) -> None:
    if not isinstance(value, dict) or required - value.keys() or value.keys() - required - set(optional):
        raise ValueError("unexpected or missing telemetry fields")


def _integer(value: object, low: int, high: int | None = None) -> None:
    if type(value) is not int or value < low or (high is not None and value > high):
        raise ValueError("invalid telemetry integer")


def _number(value: object) -> None:
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise ValueError("invalid telemetry number")
    # Integers must also be finite in the browser's numeric representation.
    if type(value) is int and value.bit_length() > 1023:
        raise ValueError("invalid telemetry number")


def _choice(value: object, choices) -> None:
    if not isinstance(value, str) or value not in choices:
        raise ValueError("invalid telemetry choice")


def _label(value: object, limit: int, pattern: re.Pattern = _LABEL) -> None:
    if not isinstance(value, str) or len(value) > limit or not pattern.fullmatch(value):
        raise ValueError("invalid public telemetry label")
    if _SENSITIVE.search(value) or re.search(r"[0-9]+(?:\.[0-9]+){2,}", value):
        raise ValueError("invalid public telemetry label")


def _utc(value: object) -> datetime:
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise ValueError("expected second-resolution UTC timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _counts(value: object) -> None:
    if not isinstance(value, dict) or value.keys() - _TIERS:
        raise ValueError("invalid telemetry tier totals")
    for count in value.values():
        _integer(count, 0)


def _coords(record: dict, *, nullable: bool = False) -> None:
    for key in ("ra_deg", "dec_deg"):
        value = record[key]
        if value is None and nullable:
            continue
        _number(value)
        if (key == "ra_deg" and not 0 <= value < 360) or (
            key == "dec_deg" and not -90 <= value <= 90
        ):
            raise ValueError("telemetry coordinates outside ICRS bounds")


def _validate_target(target: dict) -> None:
    _fields(target, _TARGET_FIELDS)
    _label(target["slug"], 64, _ID)
    _label(target["batch"], 48, _ID)
    _label(target["name"], 80)
    _integer(target["tic"], 1)
    _coords(target)
    _choice(target["frame"], {"ICRS"})
    _choice(target["epoch"], {"J2015.5"})
    _choice(target["time_scale"], {"BJD_TDB"})
    _choice(target["tier"], _TIERS)
    for key, limit in (("disposition", 64), ("loc", 32)):
        if target[key] is not None:
            _label(target[key], limit)
    for key in _TARGET_NUMBERS:
        if target[key] is not None:
            _number(target[key])
    url = target["source_url"]
    if url is not None and (
        not isinstance(url, str) or len(url) > 256 or not _PUBLIC_SOURCE.fullmatch(url)
        or ".." in url or _SENSITIVE.search(url.partition("/reports/")[2].replace("/", " "))
    ):
        raise ValueError("invalid public source URL")


def _validate_batch(batch: dict) -> None:
    _fields(batch, {"cycle", "finished_utc", "elapsed_s", "counts"})
    _label(batch["cycle"], 48, _ID)
    _utc(batch["finished_utc"])
    _number(batch["elapsed_s"])
    if batch["elapsed_s"] < 0:
        raise ValueError("negative batch duration")
    _counts(batch["counts"])


def _validate_worker(worker: dict) -> None:
    _integer(worker["lane"], 0)
    if worker["target"] is not None:
        _label(worker["target"], 80)
    _choice(worker["stage"], _STAGES)
    _coords(worker, nullable=True)


def _validate_worker_event(event: dict) -> None:
    _fields(event, _EVENT_FIELDS)
    _validate_worker(event)
    if event["slug"] is not None:
        _label(event["slug"], 64, _ID)
    if event["tic"] is not None:
        _integer(event["tic"], 1)
    _label(event["cycle"], 48, _ID)
    _utc(event["updated_utc"])


def validate_frame_body(body: dict, *, schema: str = _FRAME_SCHEMA) -> dict:
    """Require the public field allowlist at every nesting level."""
    _choice(schema, _INTERVAL_MIN.keys())
    optional = ("targets", "recent_events") if schema == _SSE_SCHEMA else ("targets",)
    _fields(body, _BODY_FIELDS, optional)
    _label(body["run"], 32, _ID)
    _integer(body["seq"], 1)
    _utc(body["utc"])
    _choice(body["kind"], _KINDS)
    _integer(body["expected_interval_s"], _INTERVAL_MIN[schema], 1800)
    _label(body["session"], 40)
    _label(body["host"], 40, _HOST)
    if body["current_cycle"] != "":
        _label(body["current_cycle"], 48, _ID)
    _integer(body["processed_targets"], 0, 100000)
    _integer(body["target_goal"], 1, 100000)
    _integer(body["n_batches"], 0, 10000)
    if body["spoc_sectors"] is not None:
        _integer(body["spoc_sectors"], 0, 500)
    _counts(body["tier_totals"])
    for key, limit in (("workers", 16), ("recent_batches", 8), ("targets", 20), ("recent_events", 16)):
        entries = body.get(key, [])
        if not isinstance(entries, list) or len(entries) > limit:
            raise ValueError("invalid telemetry list")
    for worker in body["workers"]:
        _fields(worker, _WORKER_FIELDS)
        _validate_worker(worker)
    for event in body.get("recent_events", []):
        _validate_worker_event(event)
    for batch in body["recent_batches"]:
        _validate_batch(batch)
    for target in body.get("targets", []):
        _validate_target(target)
    return body


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _parse_json(value: str | bytes) -> object:
    def unique_fields(items: list[tuple[str, object]]) -> dict:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate telemetry JSON field")
        return result

    def reject_constant(_: str) -> None:
        raise ValueError("invalid telemetry JSON number")

    try:
        return json.loads(value, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    except RecursionError as exc:
        raise ValueError("invalid telemetry JSON nesting") from exc


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64u(value: object, size: int) -> bytes:
    if not isinstance(value, str) or len(value) != (size * 8 + 5) // 6 or not _ID.fullmatch(value):
        raise ValueError("invalid base64url")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _b64u(raw) != value:
        raise ValueError("invalid base64url encoding")
    return raw


def _signed_envelope(payload: str, key, kid: str, schema: str = _FRAME_SCHEMA) -> bytes:
    # Preserve the contract's outer field order as well as the signed inner bytes.
    envelope = {"schema": schema, "kid": kid, "payload": payload,
                "sig": _b64u(key.sign(payload.encode("utf-8")))}
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _fit_envelope(body: dict, key, schema: str = _FRAME_SCHEMA) -> bytes:
    compact = dict(body)
    run = compact.get("run")
    seq = compact.get("seq")
    overhead = len(f"id: {run}:{seq}\ndata: \n\n".encode("ascii")) if isinstance(run, str) and isinstance(seq, int) else 0
    limit = MAX_ENVELOPE_BYTES - overhead
    trim = ("recent_events", "targets", "recent_batches", "workers")
    for field in trim:
        while compact.get(field):
            envelope = _signed_envelope(_json(compact), key, KEY_ID, schema)
            if len(envelope) <= limit:
                return envelope
            compact[field] = compact[field][1:] if field in {"recent_batches", "recent_events", "targets"} else compact[field][:-1]
    envelope = _signed_envelope(_json(compact), key, KEY_ID, schema)
    if len(envelope) > limit:
        raise ValueError("live telemetry cannot fit in 3500 bytes")
    return envelope


def sign_frame(body: dict, private_key_raw: bytes, *, kid: str = KEY_ID, schema: str = _FRAME_SCHEMA) -> bytes:
    """Sign canonical JSON with a 32-byte Ed25519 seed."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    _label(kid, 64, _ID)
    envelope = _signed_envelope(_json(validate_frame_body(body, schema=schema)),
                                Ed25519PrivateKey.from_private_bytes(private_key_raw), kid, schema)
    if len(envelope) > MAX_ENVELOPE_BYTES:
        raise ValueError("live envelope exceeds 3500 bytes")
    return envelope


def verify_frame(
    envelope_bytes: bytes,
    public_key_raw: bytes,
    *,
    expected_kid: str = KEY_ID,
    now_utc: datetime | None = None,
    check_freshness: bool = True,
    max_age_s: int = 3600,
    max_future_s: int = 120,
) -> dict:
    """Verify one envelope. A stream consumer tracks its high-water seq for each run."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if len(envelope_bytes) > MAX_ENVELOPE_BYTES:
        raise ValueError("live envelope exceeds 3500 bytes")
    outer = _parse_json(envelope_bytes.decode("utf-8"))
    _fields(outer, {"schema", "kid", "payload", "sig"})
    schema = outer["schema"]
    if not isinstance(schema, str) or schema not in _INTERVAL_MIN or outer["kid"] != expected_kid:
        raise ValueError("unexpected live envelope schema or key ID")
    payload = outer["payload"]
    if not isinstance(payload, str):
        raise TypeError("live payload must be a JSON string")
    key = Ed25519PublicKey.from_public_bytes(public_key_raw)
    try:
        key.verify(_unb64u(outer["sig"], 64), payload.encode("utf-8"))
    except InvalidSignature as exc:
        raise ValueError("invalid live signature") from exc
    body = validate_frame_body(_parse_json(payload), schema=schema)
    if check_freshness:
        now = now_utc if now_utc is not None else datetime.now(timezone.utc)
        if now.utcoffset() is None:
            raise ValueError("freshness clock must be timezone-aware")
        age = (now - _utc(body["utc"])).total_seconds()
        if not -max_future_s <= age <= max_age_s:
            raise ValueError("live timestamp outside freshness window")
    return body


_V6_T2 = "t2-t3-triage-2026-11-27"
_V6_T1 = "t1-resolution-2026-11-27"
_PRE_V6 = "pre-v6-resolution-2026-11-27"
_T4 = "t3-t4-disposition-2026-11-25"
_FLEET = "t2-t3-triage-2026-11-25"
_HISTORY_UTC = "2026-11-27T16:45:00Z"
_V6_BATCHES = 53
# Frozen sweep totals in the history contract. Incomplete attempts are counted separately.
_V6_TOTALS = {"T0": 705, "T1": 31, "T2": 251, "closed": 24, "incomplete": 49}


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _source(report: str, filename: str = "REPORT.md") -> str:
    return f"https://github.com/mariyaholic/ad_astra/blob/main/reports/{report}/{filename}"


def _history_target(
    row: dict, *, batch: str, tier: str, disposition: str, url: str,
    event: dict | None = None, loc: str | None = None, tmag: float | None = None,
    period_days: float | None = None,
) -> dict:
    position = row.get("position", row)
    event = event or {}
    record = {
        "slug": row["slug"], "name": row.get("name") or row["target"], "tic": row["tic"],
        "batch": batch, "ra_deg": position["ra_deg"], "dec_deg": position["dec_deg"],
        "frame": position.get("frame", "ICRS"), "epoch": position.get("epoch", "J2015.5"),
        "tier": tier, "disposition": disposition, "depth_ppm": event.get("depth_ppm"),
        "depth_err_ppm": event.get("depth_err_ppm", event.get("err_ppm")),
        "event_bjd": event.get("mid_bjd", event.get("t_mid")), "time_scale": "BJD_TDB",
        "tmag": tmag, "period_days": period_days, "loc": loc, "source_url": url,
    }
    _validate_target(record)
    return record


def _resolution_event(row: dict) -> tuple[dict, str | None]:
    # Prefer the refit carried into pixel vetting, then the deepest absolute measured audit.
    event = max(
        row["survivors"] or row["ev_audits"],
        key=lambda e: abs(e.get("depth_ppm") or 0),
        default={},
    )
    loc = next(
        (check["loc_state"] for check in row["tpf_results"] if check["t_mid"] == event.get("t_mid")),
        None,
    )
    return event, loc


def _batch(cycle: str, utc: str, counts: dict, elapsed_s: float = 0.0) -> dict:
    batch = {"cycle": cycle, "finished_utc": utc, "elapsed_s": elapsed_s, "counts": counts}
    _validate_batch(batch)
    return batch


def _is_recovery_cycle(cycle: str) -> bool:
    return cycle.startswith("t1-recovery-")


def _is_t2_triage_cycle(cycle: str) -> bool:
    return cycle.startswith("t2-triage-")


def _lane(cycle: str) -> int:
    return 2 if _is_t2_triage_cycle(cycle) else int(_is_recovery_cycle(cycle))


def _target_order(target: dict) -> tuple[int, int]:
    cycle = target["batch"]
    return _lane(cycle), int(cycle.rsplit("-b", 1)[1])


def _target_identity(target: dict):
    return target["tic"] or target["slug"]


def _progress_target(item: dict, *, allow_slug: bool = False) -> dict:
    """Validate telemetry and retain bounded transition metadata outside signed frames."""
    if not isinstance(item, dict):
        raise ValueError("invalid progress target")
    _fields(item, _TARGET_FIELDS - ({"tic"} if allow_slug else set()), ("tic", "prior_tier", "transitions"))
    clean = {key: item.get(key) for key in _TARGET_FIELDS}
    missing_tic = allow_slug and clean["tic"] is None
    _validate_target(dict(clean, tic=1) if missing_tic else clean)
    if (_is_t2_triage_cycle(clean["batch"]) and (clean["disposition"] or "").startswith("closed_")
            and clean["tier"] != "closed"):
        raise ValueError("T2 closure disposition requires a closed target tier")
    if (_is_t2_triage_cycle(clean["batch"]) and clean["disposition"] == "t2_archival_ceiling"
            and clean["tier"] != "T2"):
        raise ValueError("t2_archival_ceiling disposition requires a T2 target tier")
    if (_is_t2_triage_cycle(clean["batch"]) and clean["disposition"] in ("promoted_t3", "promoted_t3_weekly")
            and clean["tier"] != "T3"):
        raise ValueError("T3 promotion disposition requires a T3 target tier")
    if item.get("prior_tier") in ("T1", "T2"):
        clean["prior_tier"] = item["prior_tier"]
    history = item.get("transitions")
    if isinstance(history, list):
        transitions = []
        for row in history[-_MAX_TARGET_HISTORY:]:
            try:
                _fields(row, {"batch", "from_tier", "to_tier", "disposition", "utc"})
                _label(row["batch"], 48, _ID)
                _choice(row["from_tier"], ("T1", "T2"))
                _choice(row["to_tier"], _TIERS - {"incomplete"})
                _utc(row["utc"])
                if row["disposition"] is not None:
                    _label(row["disposition"], 64)
                if not _CYCLE.fullmatch(row["batch"]) or _lane(row["batch"]) != int(row["from_tier"][1]):
                    continue
                transitions.append(row)
            except (TypeError, ValueError):
                continue
        if transitions:
            clean["transitions"] = transitions
    return clean


def _completed_progress_rows(progress: object, run: str):
    rows = progress.get("batches") if isinstance(progress, dict) else None
    if not isinstance(rows, list):
        return
    for row in rows:
        cycle = row.get("cycle") if isinstance(row, dict) else None
        match = _CYCLE.fullmatch(cycle) if isinstance(cycle, str) and len(cycle) <= 48 else None
        if not match or (match["run"] or "v7") != run:
            continue
        exit_code = row.get("exit_code", 0)
        if exit_code == 0:
            yield cycle, row
        elif exit_code == 75 and row.get("handback"):
            counts = row.get("counts")
            try:
                _counts(counts)
            except ValueError:
                continue
            if sum(count for tier, count in counts.items() if tier != "incomplete") > 0:
                yield cycle, row


def _progress_batches(progress: dict, run: str) -> dict:
    """Use the last row with completed progress for each cycle."""
    batches = dict(_completed_progress_rows(progress, run))
    return dict(sorted(batches.items(), key=lambda item: int(item[0].rsplit("-b", 1)[1])))


def _v6_history(root: Path) -> tuple[list[dict], list[dict]]:
    reports = root / "reports"
    inventory = _read(reports / _V6_T2 / "t2_v6_inventory.json")
    resolution = _read(reports / _V6_T1 / "t1_resolution.json")
    independent = {
        row["slug"]: row for row in _read(reports / _V6_T2 / "t3_independent_checks.json")["targets"]
    }
    groups = defaultdict(list)
    for row in inventory["targets"]:
        check = independent.get(row["slug"])
        if check and check["tic"] != row["tic"]:
            raise ValueError("v6 independent check TIC does not match inventory")
        event = (check or row)["best_event"] or {}
        disposition = "CLOSED_AFTER_INDEPENDENT_AUDIT" if check else row["bucket"]
        # The report records a fifteenth audit whose row is absent from the held-out JSON.
        if row["slug"] == "toi-5256-01":
            disposition = "CLOSED_SCATTERED_LIGHT"
        groups[Path(row["handback"]).name].append(_history_target(
            row, batch=Path(row["handback"]).name, tier="T2", disposition=disposition,
            event=event, loc=event.get("diff_img_state"), tmag=row["tmag"],
            url=_source(_V6_T2),
        ))
    for row in resolution["targets"]:
        event, loc = _resolution_event(row)
        handback = Path(row["handback"]).name
        groups[handback].append(_history_target(
            row, batch=handback, tier="T1", disposition=row["final_disposition"],
            event=event, loc=loc, url=_source(_V6_T1),
        ))
    tallied = Counter(t["tier"] for group in groups.values() for t in group)
    if tallied != {tier: _V6_TOTALS[tier] for tier in ("T1", "T2")}:
        raise ValueError("v6 inventory does not agree with the committed tier totals")

    path = root / "state" / "sweep_1000_progress.json"
    matches, empty_batches = {}, []
    for cycle, state in _progress_batches(_read(path) if path.is_file() else {}, "v6").items():
        handback = Path(state.get("handback") or "").name
        counts = state["counts"]
        if handback not in groups:
            if not counts.get("T1") and not counts.get("T2"):
                empty_batches.append(_batch(cycle, state["finished_utc"], counts, state["elapsed_s"]))
            continue
        recorded = Counter(t["tier"] for t in groups[handback])
        if any(counts.get(tier, 0) != recorded[tier] for tier in ("T1", "T2")):
            continue
        matches[handback] = _batch(cycle, state["finished_utc"], counts, state["elapsed_s"])

    complete = list(matches.values()) + empty_batches
    state_counts = Counter()
    for batch in complete:
        state_counts.update(batch["counts"])
    if (
        matches.keys() == groups.keys()
        and {b["cycle"] for b in complete} == {f"sweep-1000-v6-b{i:02}" for i in range(1, _V6_BATCHES + 1)}
        and state_counts == _V6_TOTALS
    ):
        for batch in empty_batches:
            cycle = batch["cycle"]
            groups[cycle] = []
            matches[cycle] = batch

    # The reports identify handbacks without per-cycle timing or T0/closed counts.
    # Use inventory snapshot times for those rows and zero for unavailable duration.
    used = Counter()
    batches, targets = [], []
    for handback in sorted(groups, key=lambda h: (h not in matches, matches.get(h, {}).get("cycle", h))):
        group = sorted(groups[handback], key=lambda t: t["slug"])
        batch = matches.get(handback)
        if batch is None:
            batch = _batch(handback, inventory["generated_utc"], dict(Counter(t["tier"] for t in group)))
        if any(used[tier] + count > _V6_TOTALS.get(tier, 0) for tier, count in batch["counts"].items()):
            raise ValueError("v6 batch counts exceed the committed totals")
        used.update(batch["counts"])
        for target in group:
            target["batch"] = batch["cycle"]
        _append_batch(batches, targets, batch, group)
    unallocated = {tier: count - used[tier] for tier, count in _V6_TOTALS.items() if count > used[tier]}
    if unallocated:
        _append_batch(batches, targets, _batch("v6-unallocated", inventory["generated_utc"], unallocated), [])
    return batches, targets


def _append_batch(batches: list, targets: list, batch: dict, group: list[dict]) -> None:
    indices = list(range(len(targets), len(targets) + len(group)))
    batches.append(dict(batch, index=len(batches) + 1, target_indices=indices))
    targets.extend(group)


def _pre_v6_history(root: Path) -> tuple[list[dict], list[dict]]:
    reports = root / "reports"
    resolution = _read(reports / _PRE_V6 / "pre_v6_resolution.json")
    ledger = _read(reports / _T4 / "disposition_ledger.json")
    fleet = {
        row["slug"]: row for row in _read(reports / _FLEET / "t2_fleet_triage.json")["targets"]
    }
    batches, targets = [], []
    cycle = "pre-v6-t3-disposition"
    group = []
    for decision in sorted(ledger, key=lambda r: r["slug"]):
        row = fleet[decision["slug"]]
        if row["tic"] != decision["tic"] or not row["packet"]:
            raise ValueError("T3 ledger does not match the fleet packet")
        # Match the ledger's selected measurement without pairing it with another event's error.
        event = next((e for e in row["events"] if e.get("depth_ppm") == decision["depth_ppm"]), {})
        if decision["depth_ppm"] is not None and not event:
            event = {"depth_ppm": decision["depth_ppm"]}
        group.append(_history_target(
            row, batch=cycle, tier="T3",
            disposition="archival_ceiling" if decision["disposition"] == "hold" else "reject",
            event=event, loc=decision["localization"], url=_source(
                _T4, f"targets/{row['slug']}/T4_GATE_AUDIT.json"
            ),
        ))
    _append_batch(batches, targets, _batch(cycle, "2026-11-25T16:43:30Z", {"T3": len(group)}), group)

    cycle = "pre-v6-resolution"
    group = []
    tiers = {"screen only": "T2", "pilot T1": "T1", "incomplete": "incomplete"}
    for row in sorted(resolution["targets"], key=lambda r: r["slug"]):
        event, loc = _resolution_event(row)
        group.append(_history_target(
            row, batch=cycle, tier=tiers[row["group"]], disposition=row["final_disposition"],
            event=event, loc=loc, url=_source(_PRE_V6),
        ))
    _append_batch(batches, targets, _batch(
        cycle, resolution["generated_utc"], dict(Counter(t["tier"] for t in group))
    ), group)
    return batches, targets


def export_live_history(root: Path, out_dir: Path) -> dict:
    """Build both replay chunks and their checksum manifest from the report snapshots."""
    v6_batches, v6_targets = _v6_history(root)
    pre_batches, pre_targets = _pre_v6_history(root)
    pre_counts = dict(Counter(target["tier"] for target in pre_targets))
    manifest = {"schema": "cygnus.live_history/1", "generated_utc": _HISTORY_UTC,
                "default_run": "v6", "runs": []}
    out_dir.mkdir(parents=True, exist_ok=True)
    for run, title, n_batches, counts, batches, targets in (
        ("v6", "TESS v6 Sweep (1,011 targets · 53 batches)", _V6_BATCHES, _V6_TOTALS,
         v6_batches, v6_targets),
        ("pre-v6", "Pre-v6 TESS leads", len(pre_batches), pre_counts, pre_batches, pre_targets),
    ):
        chunk_id = f"{run}-001"
        filename = f"{chunk_id}.json"
        data = (_json({"schema": "cygnus.live_history_chunk/1", "run": run,
                       "batches": batches, "targets": targets}) + "\n").encode("utf-8")
        (out_dir / filename).write_bytes(data)
        manifest["runs"].append({
            "run": run, "title": title, "n_batches": n_batches,
            "total_targets": sum(v for k, v in counts.items() if run != "v6" or k != "incomplete"),
            "recorded_targets": len(targets), "tier_totals": dict(counts),
            "chunks": [{"id": chunk_id, "path": filename, "sha256": hashlib.sha256(data).hexdigest(),
                        "n_batches": len(batches), "n_targets": len(targets)}],
        })
    (out_dir / "manifest.json").write_text(_json(manifest) + "\n", encoding="utf-8", newline="\n")
    return manifest


def _host_label() -> str:
    if os.environ.get("COLAB_RELEASE_TAG") or Path("/content/drive").is_dir():
        platform = "Colab"
    elif os.environ.get("KAGGLE_KERNEL_RUN_TYPE"):
        platform = "Kaggle"
    elif any(os.environ.get(key) for key in ("CYGNUS_CLOUD", "CODEX_CLOUD", "KUBERNETES_SERVICE_HOST",
                                           "ANTIGRAVITY_ENV")):
        platform = "Cloud"
    else:
        platform = "CI" if os.environ.get("CI") else "Local"
    cpu_count = getattr(os, "process_cpu_count", os.cpu_count)
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else cpu_count()
    return f"{platform} CPU ({min(count or 1, 999)} vCPU)"


def _empty_snapshot(host: str | None = None) -> dict:
    return {
        "session": "cygnus live", "host": host if host is not None else _host_label(), "processed_targets": 0,
        "target_goal": 1000, "n_batches": 0, "spoc_sectors": None, "tier_totals": {},
        "current_cycle": "idle", "workers": [], "recent_batches": [],
    }


def _worker_stages(snapshot: dict) -> set[tuple]:
    return {(w["lane"], w["target"], w["stage"]) for w in snapshot["workers"]}


class ColabLiveBroadcaster:
    """One producer per journal. Call update on observations and tick during idle periods."""

    def __init__(
        self,
        private_key_raw: bytes,
        journal_path: Path,
        *,
        run: str = "v7",
        expected_interval_s: int = 360,
        min_delta_interval_s: int = 45,
        max_messages_per_day: int = 220,
        host: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self._key = Ed25519PrivateKey.from_private_bytes(private_key_raw)
        self._path = Path(journal_path)
        self._run = run
        self._interval = expected_interval_s
        self._min_delta = min_delta_interval_s
        self._budget = max_messages_per_day
        self._clock = clock
        self._lock = Lock()
        self._snapshot = _empty_snapshot(host)
        self._seq = 0
        self._attempts = deque()
        self._last_attempt = None
        self._pending = None
        self._retry_at = None
        self._failures = 0
        _integer(max_messages_per_day, 1, 250)
        _integer(min_delta_interval_s, 0)
        now = clock()
        validate_frame_body(self._frame(self._snapshot, "heartbeat", now))
        if self._path.is_file():
            self._restore(now)

    def _restore(self, now: datetime) -> None:
        with self._path.open(encoding="utf-8") as journal:
            for line in journal:
                entry = json.loads(line)
                if "attempt_utc" in entry:
                    attempt = datetime.fromisoformat(entry["attempt_utc"])
                    if now - attempt < timedelta(days=1):
                        self._attempts.append(attempt)
                    self._last_attempt = attempt
                elif "retry_utc" in entry:
                    if entry["retry_utc"] is None:
                        self._retry_at = None
                        self._failures = 0
                        self._pending = None
                    else:
                        self._retry_at = datetime.fromisoformat(entry["retry_utc"])
                        self._failures = entry["failures"]
                        self._pending = entry["kind"]
                elif entry.get("run") == self._run:
                    body = validate_frame_body(entry)
                    self._seq = max(self._seq, body["seq"])
                    self._snapshot = {k: v for k, v in body.items() if k not in _STAMP_FIELDS}

    def _append(self, value: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as journal:
            journal.write(_json(value) + "\n")
            size = journal.tell()
        if size >= _MAX_JOURNAL_BYTES:
            self._compact_journal()

    def _compact_journal(self) -> None:
        from .fileio import atomic_write_text

        cutoff = self._clock() - timedelta(days=1)
        attempts = []
        latest = {}
        retry = None
        with self._path.open(encoding="utf-8") as journal:
            for index, line in enumerate(journal):
                row = json.loads(line)
                if "attempt_utc" in row:
                    if datetime.fromisoformat(row["attempt_utc"]) > cutoff:
                        attempts.append((index, line))
                elif "retry_utc" in row:
                    retry = (index, line)
                else:
                    run = row["run"]
                    # A journal normally has one run. Keep recent run high-water marks on rollover.
                    latest.pop(run, None)
                    latest[run] = (index, line)
                    if len(latest) > 16:
                        del latest[next(iter(latest))]
        retained = attempts + list(latest.values()) + ([retry] if retry is not None else [])
        atomic_write_text(self._path, "".join(line for _, line in sorted(retained)))

    def _frame(self, snapshot: dict, kind: str, now: datetime) -> dict:
        return dict(snapshot, run=self._run, seq=self._seq + 1, utc=_utc_text(now),
                    kind=kind, expected_interval_s=self._interval)

    def _record(self, body: dict) -> None:
        self._append(body)
        self._seq = body["seq"]

    def update(self, snapshot: dict, *, kind: str = "delta") -> bool:
        """Journal a public snapshot and attempt a due send. Return true on delivery."""
        _fields(snapshot, _BODY_FIELDS - _STAMP_FIELDS, ("targets",))
        _choice(kind, _KINDS)
        with self._lock:
            now = self._clock()
            body = validate_frame_body(self._frame(snapshot, kind, now))
            # Keep a detached copy so callers can reuse their mutable worker data.
            body = json.loads(_json(body))
            self._record(body)
            if kind == "batch_done":
                self._pending = kind
            elif _worker_stages(body) != _worker_stages(self._snapshot) and self._pending is None:
                self._pending = "delta"
            self._snapshot = {k: v for k, v in body.items() if k not in _STAMP_FIELDS}
            return self._send_due(now, recorded=body)

    def tick(self) -> bool:
        """Flush a due batch, coalesced delta or heartbeat without waiting for I/O retries."""
        with self._lock:
            return self._send_due(self._clock())

    def _send_due(self, now: datetime, *, recorded: dict | None = None) -> bool:
        from requests import RequestException, post

        while self._attempts and now - self._attempts[0] >= timedelta(days=1):
            self._attempts.popleft()
        if len(self._attempts) >= self._budget or (self._retry_at and now < self._retry_at):
            return False

        elapsed = (now - self._last_attempt).total_seconds() if self._last_attempt else math.inf
        kind = self._pending
        retry_due = self._retry_at is not None and kind is not None
        if not retry_due and kind != "batch_done" and (kind != "delta" or elapsed < self._min_delta):
            if elapsed < self._interval:
                return False
            kind = "heartbeat"

        body = recorded if recorded is not None and recorded["kind"] == kind else None
        if body is None:
            body = self._frame(self._snapshot, kind, now)
            self._record(body)
        envelope = _fit_envelope(body, self._key)
        self._append({"attempt_utc": now.isoformat()})
        self._attempts.append(now)
        self._last_attempt = now
        try:
            response = post(
                f"https://ntfy.sh/{TOPIC}", data=envelope, timeout=(5, 15),
                headers={"Content-Type": "text/plain; charset=utf-8"}, allow_redirects=False,
                auth=lambda request: request,  # Keep ambient .netrc credentials off the request.
            )
        except RequestException:
            self._backoff(self._clock(), kind)
            return False
        if response.status_code in (408, 429) or response.status_code >= 500:
            self._backoff(self._clock(), kind, response.headers.get("Retry-After"))
            return False

        if self._retry_at is not None:
            self._append({"retry_utc": None})
        self._retry_at = None
        self._failures = 0
        self._pending = None
        return 200 <= response.status_code < 300

    def _backoff(self, now: datetime, kind: str, retry_after: str | None = None) -> None:
        self._failures += 1
        delay = timedelta(seconds=min(3600, 60 * 2 ** min(self._failures - 1, 6)))
        if retry_after:
            try:
                server_delay = timedelta(seconds=int(retry_after))
            except (ValueError, OverflowError):
                try:
                    server_delay = parsedate_to_datetime(retry_after) - now
                except (ValueError, OverflowError, TypeError):
                    server_delay = delay
            if server_delay >= timedelta():
                delay = server_delay
        self._pending = kind
        self._retry_at = now + min(delay, datetime.max.replace(tzinfo=timezone.utc) - now)
        self._append({"retry_utc": self._retry_at.isoformat(), "failures": self._failures, "kind": kind})


def _worker_records(records, run: str, now: datetime):
    if isinstance(records, dict):
        records = list(records.values())
    if not isinstance(records, list):
        return
    for record in records:
        try:
            _validate_worker_event(record)
            match = _CYCLE.fullmatch(record["cycle"])
            age = (now - _utc(record["updated_utc"])).total_seconds()
            if -120 <= age <= 1800 and (not match or (match["run"] or "v7") == run):
                yield record
        except (TypeError, ValueError):
            continue


def load_ingest_token(path: Path) -> str:
    """Read a shared bearer token (>= 16 printable non-space chars) for POST /ingest."""
    token = path.read_text(encoding="utf-8").strip()
    if len(token) < 16 or len(token) > 256 or re.search(r"[\s\x00-\x1f\x7f]", token):
        raise ValueError("ingest token must be 16-256 printable non-whitespace characters")
    return token


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)


def _sanitize_peer_payload(raw: object, run: str) -> tuple[str, dict | None, dict | None]:
    """Validate and strip an untrusted peer snapshot down to the public telemetry allowlist."""
    if not isinstance(raw, dict):
        raise ValueError("ingest payload must be a JSON object")
    unknown = set(raw) - {"peer", "progress", "workers", "recent_events"}
    if unknown or "peer" not in raw:
        raise ValueError("ingest payload contains missing or forbidden fields")
    peer = raw["peer"]
    if not isinstance(peer, str) or not _PEER_ID.fullmatch(peer):
        raise ValueError("invalid peer identifier")

    now = datetime.now(timezone.utc)
    clean_progress = None
    if "progress" in raw and raw["progress"] is not None:
        if not isinstance(raw["progress"], dict):
            raise ValueError("progress must be an object")
        clean_batches = []
        for cycle, entry in _progress_batches(raw["progress"], run).items():
            row = {
                "cycle": cycle,
                "exit_code": 0,
                "finished_utc": entry["finished_utc"],
                "counts": entry["counts"],
                "elapsed_s": entry["elapsed_s"],
            }
            valid_targets = []
            raw_targets = entry.get("targets")
            if isinstance(raw_targets, list):
                for item in raw_targets[:40]:
                    try:
                        target = _progress_target(item, allow_slug=True)
                        if target["batch"] == cycle:
                            valid_targets.append(target)
                    except (TypeError, ValueError, KeyError):
                        continue
            if valid_targets:
                row["targets"] = valid_targets
            clean_batches.append(row)
        clean_progress = {"schema": "cygnus.sweep_progress/1", "batches": clean_batches}

    clean_workers = None
    if "workers" in raw or "recent_events" in raw:
        workers = list(_worker_records(raw.get("workers"), run, now))[:16]
        events = list(_worker_records(raw.get("recent_events"), run, now))[-16:]
        clean_workers = {"workers": workers, "recent_events": events}

    return peer, clean_progress, clean_workers


def _write_peer_snapshot(ingest_dir: Path, peer: str, progress: dict | None, workers_state: dict | None) -> None:
    if not _PEER_ID.fullmatch(peer):
        raise ValueError("invalid peer identifier")
    with _PEER_WRITE_LOCK:
        if progress is not None:
            path = ingest_dir / f"{peer}.progress.json"
            try:
                previous = _read(path)
            except (FileNotFoundError, ValueError):
                previous = None
            earlier = previous.get("batches") if isinstance(previous, dict) else None
            batches = {}
            for rows in (earlier, progress["batches"]):
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict) or row.get("exit_code", 0) != 0:
                        continue
                    try:
                        cycle, finished = row["cycle"], row["finished_utc"]
                        _batch(cycle, finished, row["counts"], row["elapsed_s"])
                    except (KeyError, ValueError):
                        continue
                    if cycle not in batches or finished >= batches[cycle]["finished_utc"]:
                        batches[cycle] = row
            _atomic_write_json(path, dict(progress, batches=list(batches.values())))
        if workers_state is not None:
            _atomic_write_json(ingest_dir / f"{peer}.workers.json", workers_state)


def push_peer_snapshot(url: str, token: str, peer: str, *, progress_path: Path | None = None,
                       workers_path: Path | None = None, run: str = "v7", timeout: float = 10.0) -> bool:
    """Push sanitized local progress and live worker state to a live_stream serve /ingest endpoint."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValueError("relay URL must be an HTTP(S) URL")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("non-local relay URL must use HTTPS")
    raw: dict[str, object] = {"peer": peer}
    if progress_path is not None and progress_path.is_file():
        try:
            raw["progress"] = _read(progress_path)
        except (OSError, ValueError):
            pass
    if workers_path is not None and workers_path.is_file():
        try:
            wstate = _read(workers_path)
            if isinstance(wstate, dict):
                raw["workers"] = wstate.get("workers", [])
                raw["recent_events"] = wstate.get("recent_events", [])
            elif isinstance(wstate, list):
                raw["workers"] = wstate
        except (OSError, ValueError):
            pass
    _, clean_progress, clean_workers = _sanitize_peer_payload(raw, run)
    body: dict[str, object] = {"peer": peer}
    if clean_progress is not None:
        body["progress"] = clean_progress
    if clean_workers is not None:
        body["workers"] = clean_workers["workers"]
        body["recent_events"] = clean_workers["recent_events"]
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(encoded) > _MAX_INGEST_BYTES:
        if isinstance(body.get("progress"), dict):
            batches = body["progress"].get("batches", [])
            while len(encoded) > _MAX_INGEST_BYTES and len(batches) > 1:
                batches = batches[1:]
                body["progress"]["batches"] = batches
                encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    req = Request(
        url,
        data=encoded,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - scheme/host validated above
        return 200 <= resp.status < 300


def _merged_progress(path: Path, run: str, extra_progress_paths: Sequence[Path], ingest_dir: Path | None):
    cycles = defaultdict(list)
    target_goal = 1000
    peer_progress_paths = sorted(ingest_dir.glob("*.progress.json")) if (ingest_dir and ingest_dir.is_dir()) else []
    for idx, progress_path in enumerate((path, *extra_progress_paths, *peer_progress_paths)):
        try:
            progress = _read(progress_path)
        except (OSError, ValueError):
            continue
        if idx == 0 and isinstance(progress, dict):
            target_goal = progress.get("target_goal", 1000)
        for cycle, entry in _completed_progress_rows(progress, run):
            try:
                batch = _batch(cycle, entry["finished_utc"], entry["counts"], entry["elapsed_s"])
            except (KeyError, ValueError):
                continue
            cycles[cycle].append((batch, entry))
    for rows in cycles.values():
        rows.sort(key=lambda row: row[0]["finished_utc"])
    batches = sorted(
        (rows[-1][0] for rows in cycles.values()),
        key=lambda batch: (
            batch["finished_utc"], _lane(batch["cycle"]), int(batch["cycle"].rsplit("-b", 1)[1]),
        ),
    )
    return target_goal, batches, cycles


def _handback_targets(root: Path, handback: object, cycle: str):
    if not isinstance(handback, str) or not _HANDBACK_PATH.fullmatch(handback):
        return
    capsule = root / handback
    manifest, lineage = capsule / "HANDBACK.json", capsule / "LINEAGE.json"
    try:
        if any(file.resolve(strict=True) != file or not file.is_file() for file in (manifest, lineage)):
            return
        manifest_data, lineage_data = _read(manifest), _read(lineage)
    except (OSError, ValueError, RuntimeError):
        return
    status_rows = manifest_data.get("targets") if isinstance(manifest_data, dict) else None
    metadata = lineage_data.get("targets") if isinstance(lineage_data, dict) else None
    if not isinstance(status_rows, dict) or not isinstance(metadata, dict):
        return

    def number(value):
        if isinstance(value, bool):
            return None
        try:
            parsed = float(value)
            return parsed if math.isfinite(parsed) else None
        except (TypeError, ValueError, OverflowError):
            return None

    for slug, status in status_rows.items():
        meta = metadata.get(slug)
        if not isinstance(status, dict) or status.get("status") != "completed" or not isinstance(meta, dict):
            continue
        tier = status.get("earned")
        if tier not in ("T0", "T1", "T2", "T3", "closed"):
            continue
        try:
            tic = int(str(meta.get("tic")).removeprefix("TIC").strip())
        except ValueError:
            continue
        yield {
            "slug": slug, "name": meta.get("name"), "tic": tic, "batch": cycle,
            "ra_deg": number(meta.get("ra_deg")), "dec_deg": number(meta.get("dec_deg")),
            "frame": "ICRS", "epoch": "J2015.5", "tier": tier, "disposition": None,
            "time_scale": "BJD_TDB", "loc": None,
            "source_url": f"https://exofop.ipac.caltech.edu/tess/target.php?id={tic}",
            "depth_ppm": number(meta.get("depth_ppm")), "depth_err_ppm": None,
            "event_bjd": number(meta.get("t0_bjd")), "tmag": number(meta.get("tmag")),
            "period_days": number(meta.get("period_days")),
        }


def _public_progress_targets(batches: list[dict], cycles: dict, *, handback_root: Path | None = None,
                             catalog: bool = False) -> list[dict]:
    targets = {}
    for batch in batches:
        cycle = batch["cycle"]
        for _, entry in cycles[cycle]:
            raw_targets = entry.get("targets")
            if not isinstance(raw_targets, list):
                if handback_root is None:
                    continue
                raw_targets = _handback_targets(handback_root, entry.get("handback"), cycle)
            for item in raw_targets:
                try:
                    target = _progress_target(item, allow_slug=catalog)
                except ValueError:
                    continue
                if target["batch"] == cycle:
                    if catalog:
                        slot = (cycle, target["slug"], target["tier"] == "incomplete")
                        targets[slot] = target
                    else:
                        slot = (cycle, target["slug"])
                        previous = targets.get(slot)
                        if previous is None or previous["tier"] == "incomplete" or target["tier"] != "incomplete":
                            targets[slot] = {field: target[field] for field in _TARGET_FIELDS}
    return list(targets.values())


_FLOW_TIERS = {1: ("T0", "T2", "T3", "closed"), 2: ("T3", "closed", "T2")}


def _flow_key(lane: int, tier: str) -> str:
    return "t2_held" if (lane, tier) == (2, "T2") else f"t{lane}_to_{tier.lower()}"


def _lane_results(batches: list[dict], targets: list[dict], lane: int):
    latest = {_target_identity(target): target for target in sorted(targets, key=_target_order)
              if target["tier"] != "incomplete"}
    tiers = _FLOW_TIERS[lane]
    named_rows = {(target["batch"], target["tier"], _target_identity(target)) for target in targets}
    named_counts = Counter((cycle, tier) for cycle, tier, _ in named_rows)
    anonymous = Counter()
    for batch in batches:
        cycle = batch["cycle"]
        anonymous.update({tier: max(0, count - named_counts[cycle, tier])
                          for tier, count in batch["counts"].items() if tier in tiers})
    return [target for target in latest.values() if target["tier"] in tiers], anonymous


def _catalog_progress_targets(path: Path, batches: list[dict], cycles: dict) -> list[dict]:
    targets = _public_progress_targets(batches, cycles, handback_root=path.parent.parent.resolve(), catalog=True)
    identified_slugs = defaultdict(set)
    for target in targets:
        if target["tic"]:
            identified_slugs[target["slug"]].add(target["tic"])
    for target in targets:
        tics = identified_slugs[target["slug"]]
        if target["tic"] is None and len(tics) == 1:
            target["tic"] = next(iter(tics))
    return targets


def _catalog_targets(batches: list[dict], targets: list[dict]) -> tuple[list[dict], dict]:
    finished = {batch["cycle"]: batch["finished_utc"] for batch in batches}
    grouped = defaultdict(list)
    histories = defaultdict(list)
    batch_history = defaultdict(dict)
    for target in targets:
        key = _target_identity(target)
        grouped[key].append(target)
        cycle = target["batch"]
        previous = batch_history[key].get(cycle)
        if previous is None or previous["tier"] == "incomplete" or target["tier"] != "incomplete":
            batch_history[key][cycle] = {field: target[field] for field in ("batch", "tier", "disposition")}
        lane = _lane(cycle)
        rows = target.get("transitions", [])
        if lane and target["tier"] in _FLOW_TIERS[lane] and not any(
            row["batch"] == target["batch"] and row["to_tier"] == target["tier"] for row in rows
        ):
            rows = [*rows, {"batch": target["batch"], "from_tier": f"T{lane}", "to_tier": target["tier"],
                            "disposition": target["disposition"], "utc": finished[target["batch"]]}]
        for row in rows:
            if row not in histories[key]:
                histories[key].append(row)

    dispositions = Counter()
    flows = {}
    for lane, tiers in _FLOW_TIERS.items():
        lane_batches = [batch for batch in batches if _lane(batch["cycle"]) == lane]
        named, anonymous = _lane_results(lane_batches, [t for t in targets if _lane(t["batch"]) == lane], lane)
        named_counts = Counter(target["tier"] for target in named)
        for tier in tiers:
            flows[_flow_key(lane, tier)] = named_counts[tier] + anonymous[tier]
        for target in named:
            if target["disposition"] is not None:
                dispositions[target["disposition"]] += 1

    latest = []
    for key, attempts in grouped.items():
        attempts.sort(key=lambda row: (row["tier"] != "incomplete", _target_order(row)))
        target = attempts[-1].copy()
        earlier = [row for row in reversed(attempts[:-1]) if row["tier"] != "incomplete"]
        depth_source = None
        if target["depth_ppm"] is None:
            depth_source = next((row for row in earlier if row["depth_ppm"] is not None), None)
            if depth_source is not None:
                target.update({field: depth_source[field] for field in ("depth_ppm", "depth_err_ppm", "event_bjd")})
        backfill = ("tmag", "period_days", "loc", "source_url") if depth_source is not None else (
            "event_bjd", "tmag", "period_days", "loc", "source_url")
        for field in backfill:
            if target[field] is None:
                target[field] = next((row[field] for row in earlier if row[field] is not None), None)
        history = sorted(histories[key], key=lambda row: _target_order({"batch": row["batch"]}))
        if history:
            target["prior_tier"] = history[-1]["from_tier"]
            target["transitions"] = history
        rows = batch_history[key]
        if len(rows) > 1:
            ordered = sorted(rows.values(), key=_target_order)
            target["history"] = ordered[-_MAX_TARGET_HISTORY:]
            if len(ordered) > _MAX_TARGET_HISTORY:
                origin = next((row for row in ordered if not _lane(row["batch"]) and row["tier"] != "incomplete"), None)
                if origin is None and not _lane(ordered[0]["batch"]):
                    origin = ordered[0]
                if origin is not None and not any(row["batch"] == origin["batch"] for row in target["history"]):
                    # The sweep batch links its original count to the target's latest outcome.
                    target["history"][0] = origin
        latest.append(target)
    return latest, dict(flows, dispositions=dict(sorted(dispositions.items())))


def _progress_catalog(path: Path, run: str, extra_progress_paths: Sequence[Path], ingest_dir: Path | None,
                      *, merged_progress: tuple | None = None, progress_targets: list[dict] | None = None) -> dict:
    if merged_progress is None:
        merged_progress = _merged_progress(path, run, extra_progress_paths, ingest_dir)
    _, batches, cycles = merged_progress
    if progress_targets is None:
        progress_targets = _catalog_progress_targets(path, batches, cycles)
    targets, flows = _catalog_targets(batches, progress_targets)
    return {
        "schema": _TARGETS_SCHEMA, "run": run, "utc": _utc_text(datetime.now(timezone.utc)),
        "n_batches": len(batches), "batches": batches,
        "targets": targets, "flows": flows,
    }


def _progress_snapshot(path: Path, run: str, workers_path: Path | None = None, host: str | None = None,
                       *, include_events: bool = False,
                       extra_progress_paths: Sequence[Path] = (),
                       extra_workers_paths: Sequence[Path] = (),
                       ingest_dir: Path | None = None, merged_progress: tuple | None = None,
                       progress_targets: list[dict] | None = None) -> dict:
    snapshot = _empty_snapshot(host)
    if merged_progress is None:
        merged_progress = _merged_progress(path, run, extra_progress_paths, ingest_dir)
    target_goal, batches, cycles = merged_progress
    totals = Counter()
    upgrades = defaultdict(list)
    for batch in batches:
        lane = _lane(batch["cycle"])
        if lane:
            upgrades[lane].append(batch)
        else:
            totals.update(batch["counts"])
    processed_targets = sum(v for k, v in totals.items() if k != "incomplete")
    if upgrades and progress_targets is None:
        progress_targets = _catalog_progress_targets(path, batches, cycles)
    for lane, lane_batches in sorted(upgrades.items()):
        source = f"T{lane}"
        lane_targets = [target for target in progress_targets if _lane(target["batch"]) == lane]
        named, anonymous = _lane_results(lane_batches, lane_targets, lane)
        counts = Counter(target["tier"] for target in named)
        remaining = totals.get(source, 0)
        # Apply named results before the remaining batch counts.
        for outcomes in (counts, anonymous):
            for tier, count in outcomes.items():
                if tier != source:
                    transfer = min(remaining, count)
                    if transfer:
                        totals[tier] += transfer
                        remaining -= transfer
        if remaining:
            totals[source] = remaining
        else:
            totals.pop(source, None)
    recent = batches[-8:]
    recent_targets = _public_progress_targets(recent, cycles)
    snapshot["target_goal"] = target_goal
    if recent:
        snapshot.update(
            processed_targets=processed_targets,
            n_batches=len(batches),
            tier_totals=dict(totals), current_cycle=recent[-1]["cycle"], recent_batches=recent,
        )
    if recent_targets:
        snapshot["targets"] = recent_targets[-20:]
    if workers_path is None:
        workers_path = Path(os.environ.get("CYGNUS_LIVE_WORKERS_PATH", str(path.with_name("live_workers.json"))))
    peer_worker_paths = sorted(ingest_dir.glob("*.workers.json")) if (ingest_dir and ingest_dir.is_dir()) else []
    now = datetime.now(timezone.utc)
    merged_workers: list[dict] = []
    merged_events: list[dict] = []
    used_lanes: set[int] = set()
    primary_worker_cycle = None
    for source_idx, wpath in enumerate((workers_path, *extra_workers_paths, *peer_worker_paths)):
        try:
            state = _read(wpath)
        except (OSError, ValueError):
            continue
        rows = state.get("workers", state) if isinstance(state, dict) else state
        active = sorted(_worker_records(rows, run, now), key=lambda row: row["updated_utc"])
        if active:
            lane_map: dict[int, int] = {}
            cycle = active[-1]["cycle"]
            if primary_worker_cycle is None:
                primary_worker_cycle = cycle
            lanes = {row["lane"]: row for row in active if row["cycle"] == cycle}
            for orig_lane in sorted(lanes):
                if len(merged_workers) >= 16:
                    break
                assigned = orig_lane if (source_idx == 0 and orig_lane not in used_lanes) else None
                if assigned is None:
                    assigned = next((cand for cand in range(16) if cand not in used_lanes), None)
                if assigned is None:
                    break
                used_lanes.add(assigned)
                lane_map[orig_lane] = assigned
                row = {key: lanes[orig_lane][key] for key in _WORKER_FIELDS}
                row["lane"] = assigned
                merged_workers.append(row)
            if include_events and isinstance(state, dict):
                for ev in _worker_records(state.get("recent_events"), run, now):
                    if ev["cycle"] == cycle and ev["lane"] in lane_map:
                        merged_events.append(dict(ev, lane=lane_map[ev["lane"]]))
    if merged_workers:
        snapshot.update(
            current_cycle=primary_worker_cycle,
            workers=sorted(merged_workers, key=lambda row: row["lane"])[:16],
        )
    if include_events and merged_events:
        merged_events.sort(key=lambda row: row["updated_utc"])
        snapshot["recent_events"] = merged_events[-16:]
    return snapshot


def _sse_frame(run: str, seq: int, envelope: bytes) -> bytes:
    # The envelope is compact JSON; JSON encoding escapes any data line breaks.
    return f"id: {run}:{seq}\n".encode("ascii") + b"data: " + envelope + b"\n\n"


class _SSERing:
    """Share one bounded ring across clients. Each client holds a cursor and one frame."""

    def __init__(self, size: int = 256):
        self._frames = deque(maxlen=size)
        self._changed = Condition()

    def publish(self, event_id: str, frame: bytes) -> None:
        with self._changed:
            self._frames.append((event_id, frame))
            self._changed.notify_all()

    def _after(self, event_id: str | None):
        if not self._frames or self._frames[-1][0] == event_id:
            return None
        for index, (stored_id, _) in enumerate(self._frames):
            if stored_id == event_id:
                return self._frames[index + 1]
        # A new connection, a previous server run or an evicted cursor starts at the head.
        return self._frames[-1]

    def next_after(self, event_id: str | None, timeout: float = 10):
        with self._changed:
            return self._changed.wait_for(lambda: self._after(event_id), timeout=timeout)


class _SSEProducer:
    def __init__(self, seed: bytes, run: str, interval: int, ring: _SSERing):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        _label(run, 32, _ID)
        _integer(interval, 2, 1800)
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        self._run = run
        self._interval = interval
        self._ring = ring
        self._seq = 0
        self._last_frame = self._last_heartbeat = -math.inf
        self._previous = None
        self._reported_batches = 0

    def poll(self, snapshot: dict, now: datetime, monotonic: float) -> str | None:
        if monotonic - self._last_frame < 1:
            return None
        if monotonic - self._last_heartbeat >= self._interval:
            kind = "heartbeat"
        elif snapshot["n_batches"] > self._reported_batches:
            kind = "batch_done"
        elif snapshot != self._previous:
            kind = "delta"
        else:
            return None

        seq = max(self._seq + 1, int(now.timestamp() * 1000))
        body = dict(snapshot, run=self._run, seq=seq, utc=_utc_text(now), kind=kind,
                    expected_interval_s=self._interval)
        validate_frame_body(body, schema=_SSE_SCHEMA)
        envelope = _fit_envelope(body, self._key, _SSE_SCHEMA)
        event_id = f"{self._run}:{seq}"
        self._ring.publish(event_id, _sse_frame(self._run, seq, envelope))
        if kind == "heartbeat":
            self._last_heartbeat = monotonic
        if kind == "batch_done" or self._previous is None:
            self._reported_batches = snapshot["n_batches"]
        self._previous = deepcopy(snapshot)
        self._seq = seq
        self._last_frame = monotonic
        return kind


class _SSEHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *_args):
        pass

    def _send_headers(self, content_type: str, length: int | None = None):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Vary", "Origin")
        origin = self.headers.get("Origin")
        if origin in self.server.allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
        if length is None:
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
        else:
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/healthz":
            body = b'{"status":"ok"}\n'
            self._send_headers("application/json", len(body))
            self.wfile.write(body)
        elif url.path not in {"/events", "/targets"}:
            self.send_error(404)
        elif not self.server.slots.acquire(blocking=False):
            self.send_error(503)
        else:
            try:
                if url.path == "/events":
                    self._stream(url.query)
                else:
                    body = getattr(self.server, "cached_targets_json", None)
                    if body is None:
                        catalog = _progress_catalog(
                            self.server.progress_file, self.server.run_name,
                            self.server.extra_progress_paths, self.server.ingest_dir,
                        )
                        body = _json(catalog).encode("utf-8")
                    self._send_headers("application/json", len(body))
                    self.wfile.write(body)
            except OSError:
                pass
            finally:
                self.server.slots.release()

    def do_POST(self):
        url = urlsplit(self.path)
        token = getattr(self.server, "ingest_token", None)
        ingest_dir = getattr(self.server, "ingest_dir", None)
        if url.path != "/ingest" or not token or ingest_dir is None:
            self.send_error(404)
            return
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), token):
            self.send_error(401)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if length <= 0:
            self.send_error(400)
            return
        if length > _MAX_INGEST_BYTES:
            self.send_error(413)
            return
        try:
            raw = _parse_json(self.rfile.read(length).decode("utf-8"))
            peer, clean_progress, clean_workers = _sanitize_peer_payload(raw, self.server.run_name)
            _write_peer_snapshot(ingest_dir, peer, clean_progress, clean_workers)
            sample_now = getattr(self.server, "sample_now", None)
            if sample_now is not None:
                sample_now()
        except (UnicodeDecodeError, ValueError, OSError):
            self.send_error(400)
            return
        body = b'{"status":"ok"}\n'
        self._send_headers("application/json", len(body))
        self.wfile.write(body)

    def _stream(self, query: str):
        self.close_connection = True
        self._send_headers("text/event-stream")
        # A new EventSource uses the verified cursor in the query. Native resumes send a header.
        cursor = self.headers.get("Last-Event-ID") or parse_qs(query).get("since", [None])[0]
        if cursor and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}:[0-9]{1,16}", cursor):
            cursor = None
        while not self.server.stopped.is_set():
            found = self.server.ring.next_after(cursor)
            if found:
                cursor, frame = found
            else:
                frame = b": keepalive\n\n"
            self.wfile.write(frame)
            self.wfile.flush()


def _serve(args, seed: bytes) -> int:
    ring = _SSERing()
    producer = _SSEProducer(seed, args.run, args.interval, ring)
    host = args.host if args.host is not None else _host_label()
    stopped = Event()
    sample_lock = Lock()
    ingest_token = load_ingest_token(args.ingest_token_file) if args.ingest_token_file else None
    ingest_dir = args.ingest_dir or (args.progress_file.parent / "live_peers" if ingest_token else None)
    if ingest_dir is not None:
        ingest_dir.mkdir(parents=True, exist_ok=True)

    def sample():
        with sample_lock:
            progress = _merged_progress(args.progress_file, args.run, args.extra_progress_file, ingest_dir)
            _, batches, cycles = progress
            targets = _catalog_progress_targets(args.progress_file, batches, cycles)
            snapshot = _progress_snapshot(
                args.progress_file, args.run, args.live_workers_file, host,
                include_events=True, extra_workers_paths=args.extra_workers_file,
                ingest_dir=ingest_dir, merged_progress=progress, progress_targets=targets,
            )
            catalog = _progress_catalog(
                args.progress_file, args.run, args.extra_progress_file, ingest_dir, merged_progress=progress,
                progress_targets=targets,
            )
            server.cached_targets_json = _json(catalog).encode("utf-8")
            producer.poll(snapshot, datetime.now(timezone.utc), time.monotonic())

    def collect():
        while not stopped.wait(0.5):
            try:
                sample()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue

    with ThreadingHTTPServer((args.bind, args.port), _SSEHandler) as server:
        server.ring = ring
        server.slots = BoundedSemaphore(32)
        server.allowed_origins = _SSE_ORIGINS | set(args.allow_origin)
        server.stopped = stopped
        server.run_name = args.run
        server.progress_file = args.progress_file
        server.extra_progress_paths = args.extra_progress_file
        server.ingest_token = ingest_token
        server.ingest_dir = ingest_dir
        server.sample_now = sample
        sample()
        collector = Thread(target=collect, daemon=True)
        collector.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stopped.set()
            collector.join()
    return 0


def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    history = commands.add_parser("export-history")
    history.add_argument("--out", type=Path, required=True)
    broadcast = commands.add_parser("broadcast")
    broadcast.add_argument("--journal", type=Path, default=Path("state/live_stream.jsonl"))
    serve = commands.add_parser("serve")
    serve.add_argument("--bind", choices=("127.0.0.1",), default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--allow-origin", action="append", default=[])
    serve.add_argument("--ingest-token-file", type=Path,
                       help="shared bearer token file enabling authenticated POST /ingest for peer runtimes")
    serve.add_argument("--ingest-dir", type=Path,
                       help="directory for validated peer runtime snapshots (defaults to <progress-dir>/live_peers)")
    serve.add_argument("--extra-workers-file", type=Path, action="append", default=[],
                       help="additional runtime worker JSON file to merge into the same run")
    push = commands.add_parser("push")
    push.add_argument("--url", required=True, help="HTTPS /ingest endpoint URL")
    push.add_argument("--token-file", type=Path, help="file containing the shared bearer token")
    push.add_argument("--peer", required=True, help="short peer slug (e.g. colab-shard1)")
    push.add_argument("--run", default="v7")
    push.add_argument("--progress-file", type=Path, default=Path("state/sweep_1000_progress_colab.json"))
    push.add_argument("--live-workers-file", type=Path, help="override CYGNUS_LIVE_WORKERS_PATH")
    for command, interval in ((broadcast, 360), (serve, 2)):
        command.add_argument("--key-file", type=Path, required=True, help="32-byte or base64url Ed25519 seed")
        command.add_argument("--run", default="v7")
        command.add_argument("--interval", type=int, default=interval)
        command.add_argument("--progress-file", type=Path, default=Path("state/sweep_1000_progress.json"))
        command.add_argument("--extra-progress-file", type=Path, action="append", default=[],
                             help="additional runtime progress JSON files to merge into the same run")
        command.add_argument("--live-workers-file", type=Path, help="override CYGNUS_LIVE_WORKERS_PATH")
        command.add_argument("--host", help='public label such as "Cloud CPU (1 vCPU)"')
    args = parser.parse_args()
    if args.command == "export-history":
        export_live_history(Path(__file__).resolve().parents[2], args.out)
        return 0
    if args.command == "push":
        token = load_ingest_token(args.token_file) if args.token_file else os.environ.get("CYGNUS_LIVE_INGEST_TOKEN", "").strip()
        if len(token) < 16:
            parser.error("push requires --token-file or CYGNUS_LIVE_INGEST_TOKEN (>= 16 chars)")
        ok = push_peer_snapshot(
            args.url, token, args.peer,
            progress_path=args.progress_file, workers_path=args.live_workers_file, run=args.run,
        )
        return 0 if ok else 1
    try:
        _integer(args.interval, 2 if args.command == "serve" else 30, 1800)
        if args.host is not None:
            _label(args.host, 40, _HOST)
        if args.command == "serve":
            _integer(args.port, 1, 65535)
            for origin in args.allow_origin:
                parsed = urlsplit(origin)
                if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                        or origin != f"{parsed.scheme}://{parsed.netloc}" or re.search(r"\s", origin)):
                    raise ValueError("--allow-origin needs an exact HTTP(S) origin without a path")
            if args.ingest_token_file is not None:
                load_ingest_token(args.ingest_token_file)
    except ValueError as exc:
        parser.error(str(exc))

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = args.key_file.read_bytes()
    if len(seed) != 32:
        seed = _unb64u(seed.decode("ascii").strip(), 32)
    key = Ed25519PrivateKey.from_private_bytes(seed).public_key()
    public_raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if _b64u(public_raw) != PINNED_PUBKEY_RAW_B64U:
        parser.error("key file does not match the pinned live public key")
    if args.command == "serve":
        return _serve(args, seed)
    producer = ColabLiveBroadcaster(seed, args.journal, run=args.run, expected_interval_s=args.interval,
                                   host=args.host)
    previous = producer._snapshot
    try:
        while True:
            snapshot = _progress_snapshot(
                args.progress_file, args.run, args.live_workers_file, host=args.host,
                extra_progress_paths=args.extra_progress_file,
            )
            if snapshot != previous:
                kind = "batch_done" if snapshot["n_batches"] > previous["n_batches"] else "delta"
                producer.update(snapshot, kind=kind)
                previous = snapshot
            else:
                producer.tick()
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(_main())
