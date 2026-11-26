"""Resumable, bounded HTTP retrieval for Cygnus ingest.

Grounds:

* data is streamed to scratch on disk — no multi-GB buffers in memory;
* interrupted downloads resume via HTTP Range on a ``.part`` file, then are
  atomically renamed into place, so runs are idempotent;
* an optional per-product byte cap can truncate instead of fail (the manifest
  row then records ``truncated=True`` so nothing is silently misrepresented);
* transient 429/5xx errors use Retry-After or quadratic backoff. Credentials are never
  handled here — all Tier-1 endpoints used by the pack retriever live
  anonymously.

The exact endpoint calls and their provenance are recorded by the callers
(``pack.PackBuilder``) in the ledger and manifests.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from ..config import scratch_dir
from ..fileio import atomic_write_json
from ..throttle import file_lock

USER_AGENT = (
    "cygnus/0.1.0 (astronomical data forensics; provenance-logged archive "
    "retrieval; python-requests)"
)

DEFAULT_TIMEOUT_S = 90.0
_RETRY_STATUS = {429, 500, 502, 503, 504}
_SESSIONS = threading.local()
_HTML_PREFIX = re.compile(r"(?:<!doctype\s+html|<(?:html|head|body|title|meta|script|h1))(?=[\s/>]|$)", re.IGNORECASE)


@dataclass(frozen=True)
class RequestReceipt:
    """Measurements and retry decision for one request attempt."""

    operation: str
    host: str
    elapsed_s: float
    bytes: int
    http_status: int | None
    outcome: str
    retry_decision: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_html_error_on_200(body_prefix: bytes | str, expected_kind: str) -> bool:
    """Identify an HTML page where the caller expected a different payload."""
    kind = expected_kind.split(";", 1)[0].strip().lower()
    if kind in {"html", "htm", "xhtml", "text/html", "application/xhtml+xml"}:
        return False
    prefix = body_prefix.decode("utf-8", errors="replace") if isinstance(body_prefix, bytes) else body_prefix
    prefix = re.sub(r"^(?:\s|\ufeff|<!--.*?-->|<\?xml\s.*?\?>)*", "", prefix, flags=re.IGNORECASE | re.DOTALL)
    return _HTML_PREFIX.match(prefix) is not None


class CircuitBreaker:
    """Share transient request outcomes by host and operation in local scratch.

    Call ``allow`` before starting a request. Report its outcome on the same
    thread, so an older in-flight request cannot complete the half-open probe.
    ``state`` inspects the circuit without claiming a probe.
    """

    def __init__(self, state_dir: Path | None = None, *, clock=None, probe_timeout_s: float = 900):
        if not math.isfinite(probe_timeout_s) or probe_timeout_s <= 0:
            raise ValueError("probe timeout must be positive and finite")
        self.state_dir = Path(state_dir) if state_dir is not None else scratch_dir("circuit_breaker")
        self.clock = time.time if clock is None else clock
        self.probe_timeout_s = probe_timeout_s

    @contextmanager
    def _entry(self, host, op):
        hostname = urlsplit(host).hostname if "://" in host else host
        key = json.dumps([(hostname or "").lower().rstrip("."), op])
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        path = self.state_dir / f"{digest}.json"
        with file_lock(path.with_suffix(".lock")):
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                entry = {"recent": [], "cooldown_s": 0, "open_until": None, "probe": None}
            yield path, entry, self.clock()

    @staticmethod
    def _owner():
        return [os.getpid(), threading.get_native_id()]

    def allow(self, host: str, op: str) -> bool:
        with self._entry(host, op) as (path, entry, now):
            if entry["open_until"] is None:
                return True
            probe = entry["probe"]
            if now < entry["open_until"] or (probe and now < probe["expires"]):
                return False
            entry["probe"] = {"owner": self._owner(), "expires": now + self.probe_timeout_s}
            atomic_write_json(path, entry)
            return True

    def state(self, host: str, op: str) -> str:
        with self._entry(host, op) as (_, entry, now):
            until = entry["open_until"]
            if until is None:
                return "closed"
            return "open" if now < until else "half-open"

    def record_success(self, host: str, op: str) -> None:
        with self._entry(host, op) as (path, entry, now):
            probe = entry["probe"]
            if probe and probe["owner"] == self._owner() and now < probe["expires"]:
                until = entry["open_until"] if now < entry["open_until"] else None
                entry = {"recent": [], "cooldown_s": 0, "open_until": until, "probe": None}
            elif entry["open_until"] is None:
                entry["recent"] = [*entry["recent"][-4:], False]
            else:
                return
            atomic_write_json(path, entry)

    def record_failure(self, host: str, op: str, retry_after_s: float | None = None) -> None:
        try:
            delay = float(retry_after_s)
        except (TypeError, ValueError):
            delay = 0.0
        with self._entry(host, op) as (path, entry, now):
            retry_until = now + delay if math.isfinite(delay) and delay > 0 else now
            probe = entry["probe"]
            probe_failed = probe and probe["owner"] == self._owner() and now < probe["expires"]
            open_until = entry["open_until"]
            if open_until is None or entry["cooldown_s"] == 0:
                recent = entry["recent"] = [*entry["recent"][-4:], True]
                previous_until = now if open_until is None else open_until
                if probe_failed or recent[-2:] == [True, True] or sum(recent) >= 3:
                    entry.update(cooldown_s=60, open_until=max(now + 60, previous_until, retry_until), probe=None)
                elif retry_until > max(now, previous_until):
                    entry["open_until"] = retry_until
            elif probe_failed:
                cooldown = min(900, max(60, 2 * entry["cooldown_s"]))
                entry.update(cooldown_s=cooldown, open_until=max(open_until, now + cooldown, retry_until),
                             probe=None)
            elif retry_until > max(now, open_until):
                entry["open_until"] = retry_until
            else:
                return
            atomic_write_json(path, entry)


def session() -> requests.Session:
    """Create a pooled requests session with the Cygnus user agent."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    for scheme in ("https://", "http://"):
        s.mount(scheme, requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=16))
    return s


def default_session() -> requests.Session:
    """Reuse one pooled session per thread for the active session factory."""
    if getattr(_SESSIONS, "factory", None) is not session:
        _SESSIONS.session = session()
        _SESSIONS.factory = session
    return _SESSIONS.session


def retry_delay(attempt: int, retry_after: str | None = None) -> float:
    """Use a numeric Retry-After within the allowed wait or back off quadratically."""
    try:
        delay = float(retry_after)
    except (TypeError, ValueError):
        delay = math.nan
    if math.isfinite(delay):
        return min(90.0, max(1.0, delay))
    return min(90.0, 3.0 * attempt * attempt)


def sha256_file(path: str | Path) -> str:
    """Streaming SHA-256 (matches ledger.file_sha256)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_file(path: str | Path) -> str:
    """Streaming MD5 — used to compare uploads against the rclone/Drive mirror."""
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class ByteCapReached(Exception):
    """Raised internally when the optional per-product cap is hit."""


def fetch_to_file(
    url: str,
    dest: str | Path,
    *,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | bytes | None = None,
    json_: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_bytes: int | None = None,
    max_retries: int = 5,
    sess: requests.Session | None = None,
) -> dict[str, Any]:
    """Stream ``url`` to ``dest`` via GET or POST, resumable and bounded.

    Writes to ``dest + '.part'`` (reusing an existing partial via Range when
    the server honours it) and atomically renames on success. Returns a dict:

    ``url, path, bytes, resumed, truncated, http_status, note``.

    Raises :class:`requests.RequestException` after ``max_retries`` attempts.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.parent / (dest.name + ".part")
    sess = sess or default_session()
    from ..throttle import wait

    wait(url)                      # parallel batch jobs share a per-host request rate

    headers = requests.structures.CaseInsensitiveDict(headers or {})
    resumed = part.exists() and part.stat().st_size > 0 and method.upper() == "GET"
    done_bytes = part.stat().st_size if resumed else 0
    if resumed and max_bytes is not None and done_bytes >= max_bytes:
        if done_bytes > max_bytes:
            with part.open("r+b") as fh:
                fh.truncate(max_bytes)
        os.replace(part, dest)
        return {
            "url": url,
            "path": str(dest),
            "bytes": max_bytes,
            "resumed": False,
            "truncated": True,
            "http_status": 0,
            "note": "existing .part already at byte cap; finalized",
        }
    if resumed:
        headers["Range"] = f"bytes={done_bytes}-"

    total = done_bytes
    status = 0
    note = ""
    trunc = False
    attempt = 1
    restarted = False
    while attempt <= max_retries:
        try:
            with sess.request(
                method.upper(),
                url,
                params=params,
                data=data,
                json=json_,
                headers=headers,
                stream=True,
                timeout=timeout_s,
            ) as resp:
                status = resp.status_code
                if status == 416 and "Range" in headers and not restarted:
                    part.unlink(missing_ok=True)
                    del headers["Range"]
                    resumed, total, restarted = False, 0, True
                    continue
                if status in _RETRY_STATUS:
                    delay = retry_delay(attempt, resp.headers.get("Retry-After"))
                else:
                    resp.raise_for_status()
                    if status == 206:
                        mode = "ab"  # Range honoured; append to the partial
                    else:
                        mode = "wb"  # full restart (Range ignored/cleared)
                        total = 0
                    with open(part, mode) as fh:
                        for chunk in resp.iter_content(chunk_size=512 * 1024):
                            if not chunk:
                                continue
                            if max_bytes is not None and total + len(chunk) > max_bytes:
                                keep = max_bytes - total
                                if keep > 0:
                                    fh.write(chunk[:keep])
                                    total = max_bytes
                                note = "per-product byte cap reached; file truncated at cap"
                                trunc = True
                                break
                            fh.write(chunk)
                            total += len(chunk)
                    if total == 0 and not trunc:
                        note = "zero-byte response body (kept for the record if useful)"
                    os.replace(part, dest)
                    return {
                        "url": url,
                        "path": str(dest),
                        "bytes": total,
                        "resumed": resumed,
                        "truncated": trunc,
                        "http_status": status,
                        "note": note,
                    }
            if attempt < max_retries:
                time.sleep(delay)
        except ByteCapReached:  # pragma: no cover - defensive
            raise
        except (requests.RequestException, OSError) as exc:
            if attempt >= max_retries or (isinstance(exc, requests.HTTPError) and exc.response is not None
                                          and exc.response.status_code not in _RETRY_STATUS):
                raise
            if method.upper() == "GET" and part.exists() and part.stat().st_size:
                total = part.stat().st_size
                headers["Range"] = f"bytes={total}-"
                resumed = True
            time.sleep(retry_delay(attempt))
        attempt += 1
    raise requests.RequestException(
        f"fetch failed after {max_retries} attempts: url={url!r} last_status={status} note={note!r}"
    )
