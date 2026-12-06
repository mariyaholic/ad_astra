"""A cross-process request throttle per archive host.

``cygnus.batch run --jobs N`` runs N campaigns as separate processes, and each queries the same
archives. Without coordination N jobs make N times the request rate of one. :func:`wait` spaces the
*starts* of requests to one host by at least ``min_interval_s`` across every process sharing the
scratch directory, using a lock file and a timestamp file per host (no daemon, no shared memory).

The interval defaults to ``$CYGNUS_RATE_S`` (seconds; ``0`` disables the throttle), else
:data:`DEFAULT_INTERVAL_S`. A lock older than :data:`STALE_LOCK_S` is taken over (its holder died).
"""

from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from errno import EACCES, EAGAIN, EDEADLK
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_INTERVAL_S = 0.5          # at most ~2 request starts per second per host, whatever --jobs is
STALE_LOCK_S = 30.0


@contextmanager
def file_lock(path: Path):
    """Take an exclusive local file lock that the OS releases on process exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (EACCES, EAGAIN, EDEADLK):
                        raise
                    time.sleep(0.02)
            try:
                yield
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            yield


def host_key(url_or_host: str) -> str:
    host = urlparse(url_or_host).hostname if "://" in url_or_host else url_or_host
    return re.sub(r"[^A-Za-z0-9.\-]", "_", (host or "unknown").lower())


def interval(env: dict | None = None) -> float:
    env = os.environ if env is None else env
    try:
        return max(0.0, float(env.get("CYGNUS_RATE_S", DEFAULT_INTERVAL_S)))
    except ValueError:
        return DEFAULT_INTERVAL_S


def _state_dir() -> Path:
    from .config import scratch_dir

    override = os.environ.get("CYGNUS_RATELIMIT_DIR", "").strip()
    d = Path(override) if override else scratch_dir("ratelimit")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _acquire(lock: Path, deadline: float) -> bool:
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > STALE_LOCK_S:
                    lock.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                return False
            time.sleep(0.02)


def wait(url_or_host: str, min_interval_s: float | None = None, *, state_dir: Path | None = None,
         clock=time.time, sleep=time.sleep) -> float:
    """Block until a request to this host may start; returns the seconds waited."""
    gap = interval() if min_interval_s is None else min_interval_s
    if gap <= 0:
        return 0.0
    d = state_dir or _state_dir()
    key = host_key(url_or_host)
    lock, stamp = d / f"{key}.lock", d / f"{key}.last"
    if not _acquire(lock, time.time() + 60):
        return 0.0                       # never deadlock a campaign on the throttle itself
    try:
        try:
            last = float(stamp.read_text(encoding="ascii") or 0)
        except (FileNotFoundError, ValueError):
            last = 0.0
        waited = max(0.0, last + gap - clock())
        if waited:
            sleep(waited)
        stamp.write_text(repr(clock()), encoding="ascii")
        return waited
    finally:
        lock.unlink(missing_ok=True)


# MAST answered a CAOM query in 36.5 s on 2026-12-06 while the same query took under 1 s an hour later;
# a 20 s read limit turned those slow replies into incomplete triage targets.
MAST_TIMEOUT = (6.0, 60.0)


def get_retrying(url: str, *, timeout, retries: int = 1, **kwargs):
    """Throttled ``requests.get`` that repeats a request once after a timeout or dropped connection."""
    import requests

    for attempt in range(retries + 1):
        wait(url)
        try:
            return requests.get(url, timeout=timeout, **kwargs)
        except (requests.Timeout, requests.ConnectionError):
            if attempt >= retries:
                raise
    raise AssertionError("unreachable")
