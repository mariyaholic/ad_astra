"""Keep checksum-verified copies of archive products in local scratch or Drive snapshots."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import storage
from .colab import write_manifest
from .config import scratch_dir
from .fileio import atomic_write_json, sha256_file


def cache_root(env=None) -> Path:
    env = os.environ if env is None else env
    value = env.get("CYGNUS_CACHE")
    return Path(value) if value else scratch_dir("product_cache")


def _key(archive: str, product_id: str, url_sha256: str | None, expected_sha256: str | None) -> str:
    identity = json.dumps([archive, product_id, url_sha256, expected_sha256], separators=(",", ":"))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _url_digest(url: str | None) -> str | None:
    return hashlib.sha256(url.encode("utf-8")).hexdigest() if url is not None else None


def cache_key(archive: str, product_id: str, url: str | None = None, expected_sha256: str | None = None) -> str:
    """Hash the product identity and any supplied version information."""
    return _key(archive, product_id, _url_digest(url),
                expected_sha256.lower() if expected_sha256 is not None else None)


def _paths(root: Path, key: str) -> tuple[Path, Path]:
    return root / f"{key}.blob", root / f"{key}.meta.json"


@contextmanager
def _locked(root: Path):
    """Hold a local file lock while reading or changing a cache entry."""
    with (root / ".cache.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _valid_digest(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _metadata(root: Path, key: str) -> dict | None:
    blob, sidecar = _paths(root, key)
    try:
        if blob.is_symlink() or sidecar.is_symlink() or not blob.is_file():
            return None
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None
        archive, product_id = meta["archive"], meta["product_id"]
        url_sha256, expected = meta["url_sha256"], meta["expected_sha256"]
        if (not isinstance(archive, str) or not isinstance(product_id, str) or
                (url_sha256 is not None and not _valid_digest(url_sha256)) or
                (expected is not None and expected != meta["sha256"]) or
                type(meta["bytes"]) is not int or blob.stat().st_size != meta["bytes"] or
                not _valid_digest(meta["sha256"]) or meta["key"] != key or
                _key(archive, product_id, url_sha256, expected) != key):
            return None
        return meta
    except (OSError, ValueError, KeyError):
        return None


def _verified(root: Path, key: str) -> dict | None:
    meta = _metadata(root, key)
    try:
        if meta is not None and sha256_file(_paths(root, key)[0]) == meta["sha256"]:
            return meta
    except OSError:
        pass
    return None


def _discard(root: Path, key: str) -> None:
    blob, sidecar = _paths(root, key)
    for path in (sidecar, blob):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _lookup_locked(root: Path, key: str, expected_bytes: int | None, max_bytes: int | None) -> dict | None:
    meta = _verified(root, key)
    if meta is None or (expected_bytes is not None and meta["bytes"] != expected_bytes):
        _discard(root, key)
        return None
    if max_bytes is not None and meta["bytes"] > max_bytes:
        return None
    os.utime(_paths(root, key)[0], None)
    return meta


def lookup(archive: str, product_id: str, *, url: str | None = None, expected_sha256: str | None = None,
           expected_bytes: int | None = None, max_bytes: int | None = None, root: Path | None = None) -> dict | None:
    """Return the verified metadata and refresh the entry's access time for pruning."""
    root = Path(root) if root is not None else cache_root()
    if not root.is_dir():
        return None
    key = cache_key(archive, product_id, url, expected_sha256)
    with _locked(root):
        return _lookup_locked(root, key, expected_bytes, max_bytes)


def _copy_atomic(source: Path, dest: Path, expected: str | None = None) -> tuple[str, int]:
    part = None
    try:
        digest = hashlib.sha256()
        with tempfile.NamedTemporaryFile(prefix=f".cache-pid{os.getpid()}-", suffix=".part",
                                         dir=dest.parent, delete=False) as temp:
            part = Path(temp.name)
            with source.open("rb") as data:
                for chunk in iter(lambda: data.read(1 << 20), b""):
                    temp.write(chunk)
                    digest.update(chunk)
            size = temp.tell()
        checksum = digest.hexdigest()
        if expected is not None and checksum != expected:
            raise ValueError(f"checksum mismatch for {source.name}: expected {expected}, got {checksum}")
        os.replace(part, dest)
        return checksum, size
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def _install(staged: Path, root: Path, key: str) -> None:
    for source, dest in zip(_paths(staged, key), _paths(root, key)):
        os.replace(source, dest)


def store(source_path: Path, archive: str, product_id: str, *, url: str | None = None,
          expected_sha256: str | None = None, root: Path | None = None) -> dict:
    """Copy a product into the cache and publish its checksum and size."""
    root = Path(root) if root is not None else cache_root()
    root.mkdir(parents=True, exist_ok=True)
    expected = expected_sha256.lower() if expected_sha256 is not None else None
    url_sha256 = _url_digest(url)
    key = _key(archive, product_id, url_sha256, expected)
    with tempfile.TemporaryDirectory(prefix=f".store-pid{os.getpid()}-", dir=root) as tmp:
        staged = Path(tmp)
        blob, sidecar = _paths(staged, key)
        digest, size = _copy_atomic(Path(source_path), blob, expected)
        meta = {"key": key, "archive": archive, "product_id": product_id, "url_sha256": url_sha256,
                "expected_sha256": expected, "sha256": digest, "bytes": size}
        atomic_write_json(sidecar, meta)
        with _locked(root):
            _install(staged, root, key)
    return meta


def materialize(dest_path: Path, archive: str, product_id: str, *, url: str | None = None,
                expected_sha256: str | None = None, expected_bytes: int | None = None,
                max_bytes: int | None = None, root: Path | None = None) -> dict | None:
    """Copy a verified product to its destination as an independent file."""
    root = Path(root) if root is not None else cache_root()
    if not root.is_dir():
        return None
    dest = Path(dest_path)
    key = cache_key(archive, product_id, url, expected_sha256)
    blob, _ = _paths(root, key)
    try:
        with _locked(root):
            meta = _metadata(root, key)
            if meta is None or (expected_bytes is not None and meta["bytes"] != expected_bytes):
                _discard(root, key)
                return None
            same_file = dest.resolve() == blob.resolve()
            if same_file or (max_bytes is not None and meta["bytes"] > max_bytes):
                if _lookup_locked(root, key, expected_bytes, max_bytes) is None:
                    return None
                raise ValueError("destination must be separate from the cache blob")
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.utime(blob, None)
            try:
                _copy_atomic(blob, dest, meta["sha256"])
            except ValueError:
                _discard(root, key)
                return None
    except OSError:
        return None
    return {**meta, "cache_hit": True}


def _blobs(root: Path) -> list[tuple[int, str, int]]:
    found = []
    for blob in root.glob("*.blob"):
        key = blob.stem
        if _valid_digest(key) and not blob.is_symlink() and blob.is_file():
            info = blob.stat()
            found.append((info.st_mtime_ns, key, info.st_size))
    return found


def stats(root: Path | None = None) -> dict:
    """Count cache entries and bytes stored in blobs."""
    root = Path(root) if root is not None else cache_root()
    if not root.is_dir():
        return {"root": str(root), "entries": 0, "bytes": 0}
    with _locked(root):
        blobs = _blobs(root)
        return {"root": str(root), "entries": sum(_paths(root, key)[1].is_file() for _, key, _ in blobs),
                "bytes": sum(size for _, _, size in blobs)}


def _staging_owner_alive(name: str) -> bool:
    match = re.match(r"\.(?:cache|store|hydrate|sync)-pid([1-9][0-9]*)-", name)
    if match is None:
        return False
    pid = int(match[1])
    if os.name == "nt":
        import _winapi

        try:
            process = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as exc:
            return exc.winerror != 87  # Windows returns ERROR_INVALID_PARAMETER for a missing PID.
        except OverflowError:
            return False
        try:
            return _winapi.WaitForSingleObject(process, 0) != _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(process)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        return True
    return True


def _prune_incomplete(root: Path, cutoff: float) -> None:
    for path in root.iterdir():
        if path.name.endswith(".meta.json"):
            key = path.name.removesuffix(".meta.json")
            if _valid_digest(key) and (path.is_file() or path.is_symlink()) and not _paths(root, key)[0].exists():
                path.unlink(missing_ok=True)
        elif re.fullmatch(r"\.cache-.*\.part|\.(?:store|hydrate|sync)-.*", path.name):
            try:
                if path.lstat().st_mtime < cutoff and not _staging_owner_alive(path.name):
                    if not path.is_symlink() and path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
            except FileNotFoundError:
                continue


def prune(max_bytes: int, root: Path | None = None, *, stale_age_s: float = 3600) -> dict:
    """Remove incomplete entries and evict the least recently used blobs to fit the size budget."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be nonnegative")
    root = Path(root) if root is not None else cache_root()
    removed = []
    freed = 0
    remaining = 0
    if root.is_dir():
        with _locked(root):
            _prune_incomplete(root, time.time() - stale_age_s)
            blobs = sorted(_blobs(root))
            remaining = sum(size for _, _, size in blobs)
            for _, key, size in blobs:
                if remaining <= max_bytes:
                    break
                blob, sidecar = _paths(root, key)
                sidecar.unlink(missing_ok=True)
                blob.unlink(missing_ok=True)
                removed.append(key)
                freed += size
                remaining -= size
    return {"removed": removed, "removed_bytes": freed, "remaining_bytes": remaining}


def _hydrate_snapshot(path: str, route: storage.Route, root: Path, workers: int, run: storage.Runner,
                      manifest_sha256: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix=f".hydrate-pid{os.getpid()}-", dir=root) as tmp:
        staged = Path(tmp)
        result = storage.pull(path, staged, route=route, run=run, workers=workers)
        if manifest_sha256 is not None and result["manifest_sha256"] != manifest_sha256:
            raise storage.StorageError(f"{storage.MANIFEST_NAME} differs from {storage.LOCATION_FILE} at {path}")
        keys = sorted(key for _, key, _ in _blobs(staged))
        expected = {path for key in keys for path in _paths(staged, key)}
        if set(staged.iterdir()) != expected or any(_verified(staged, key) is None for key in keys):
            raise storage.StorageError("invalid product cache snapshot")
        with _locked(root):
            for key in keys:
                _install(staged, root, key)
    return {**result, "dest": str(root), "entries": len(keys)}


def _snapshot_location(route: storage.Route, path: str, run: storage.Runner) -> tuple[float, dict]:
    try:
        loc = json.loads(storage.read_bytes(route, f"{path}/{storage.LOCATION_FILE}", run=run))
    except (storage._MissingPath, ValueError):
        loc = {}
    if not isinstance(loc, dict):
        loc = {}
    value = loc.get("created_utc")
    if isinstance(value, str):
        try:
            created = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if created.tzinfo is not None:
                return created.timestamp(), loc
        except ValueError:
            pass
    return float("-inf"), loc


def hydrate_from_drive(logical_path: str, *, route: storage.Route | None = None, root: Path | None = None,
                       workers: int = 4, run: storage.Runner = subprocess.run) -> dict:
    """Restore a direct snapshot or the newest verified child of a snapshot folder."""
    route = route or storage.require_route(run=run)
    root = Path(root) if root is not None else cache_root()
    root.mkdir(parents=True, exist_ok=True)
    base = storage.logical(logical_path)
    candidates = []
    for row in storage.list_children(route, base, run=run):
        name = row["Name"]
        if not row["IsDir"] or row.get("IsShortcut") or not re.fullmatch(r"snapshot-[^/\\:\x00-\x1f]+", name):
            continue
        path = f"{base}/{name}"
        created, loc = _snapshot_location(route, path, run)
        candidates.append((created, path, loc.get("manifest_sha256")))
    if not candidates:
        return _hydrate_snapshot(base, route, root, workers, run)
    last_error = None
    for _, path, digest in sorted(candidates, key=lambda row: row[:2], reverse=True):
        try:
            return _hydrate_snapshot(path, route, root, workers, run, digest)
        except storage.StorageError as exc:
            last_error = exc
    raise storage.StorageError(f"no verified product cache snapshot at Cygnus/{base}") from last_error


def sync_to_drive(logical_path: str | None = None, *, route: storage.Route | None = None,
                  root: Path | None = None, producer: str = "cygnus.cache",
                  index: Path | None = None, run: storage.Runner = subprocess.run) -> dict:
    """Upload a snapshot of the verified cache entries."""
    route = route or storage.require_route(run=run)
    area, kind = storage.default_area_for(route.kind)
    base = storage.logical(logical_path if logical_path is not None else f"{area}/product-cache")
    root = Path(root) if root is not None else cache_root()
    root.mkdir(parents=True, exist_ok=True)
    index = index or storage.INDEX
    with tempfile.TemporaryDirectory(prefix=f".sync-pid{os.getpid()}-", dir=root) as tmp:
        staged = Path(tmp)
        snapshot = hashlib.sha256()
        manifest = {}
        with _locked(root):
            for key in sorted(key for _, key, _ in _blobs(root)):
                meta = _verified(root, key)
                if meta is None:
                    _discard(root, key)
                    continue
                blob, sidecar = _paths(root, key)
                digest, _ = _copy_atomic(blob, staged / blob.name, meta["sha256"])
                shutil.copyfile(sidecar, staged / sidecar.name)
                metadata_digest = sha256_file(staged / sidecar.name)
                manifest.update({blob.name: digest, sidecar.name: metadata_digest})
                snapshot.update(f"{key} {digest} {metadata_digest}\n".encode("ascii"))
        path = f"{base}/snapshot-{snapshot.hexdigest()[:16]}"
        man_path = write_manifest(staged / storage.MANIFEST_NAME, manifest, comment="Cygnus product cache snapshot")
        manifest_sha256 = sha256_file(man_path)
        if storage.visible(route, path, run=run):
            seen = storage.remote_hashes(route, path, run=run)
            location_digest = seen.pop(storage.LOCATION_FILE, None)
            if (seen == {**manifest, storage.MANIFEST_NAME: manifest_sha256} and location_digest is not None
                    and any(entry["id"] == path for entry in storage.read_index(index))):
                try:
                    remote_loc = storage.validate(json.loads(
                        storage.read_bytes(route, f"{path}/{storage.LOCATION_FILE}", run=run).decode("utf-8")))
                except (storage.StorageError, UnicodeDecodeError, ValueError, KeyError, TypeError):
                    remote_loc = None
                if remote_loc and remote_loc["id"] == path and remote_loc.get("manifest_sha256") == manifest_sha256:
                    return {"state": "unchanged", "id": path, "snapshot": path, "files": len(manifest),
                            "manifest_sha256": manifest_sha256}
        entry = storage.upload(staged, path, kind=kind, producer=producer, route=route, run=run,
                               index=index, record_local=False)
        return {**entry, "state": "uploaded", "snapshot": path}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats")
    prune_parser = commands.add_parser("prune")
    prune_parser.add_argument("--max-mb", type=float, required=True)
    hydrate_parser = commands.add_parser("hydrate")
    hydrate_parser.add_argument("path")
    sync_parser = commands.add_parser("sync")
    sync_parser.add_argument("path", nargs="?")
    args = parser.parse_args(argv)

    if args.command == "stats":
        result = stats()
    elif args.command == "prune":
        result = prune(int(args.max_mb * 1024 ** 2))
    elif args.command == "hydrate":
        result = hydrate_from_drive(args.path)
    else:
        result = sync_to_drive(args.path)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
