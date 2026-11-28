"""Resolve Drive access and transfer files under Cygnus.

Use logical paths such as ``colab_runs/<batch>`` and ``data/tier1`` across
harnesses. Each harness resolves its own mount, rclone remote, or Drive CLI
folder ID. The index at ``storage/locations.jsonl`` records each location's
producer, manifest checksum, links, and observed visibility. Uploads also
write this entry beside the data as ``LOCATION.json``.

Use ``python -m cygnus.storage --help`` for the available commands.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from .config import WORKTREE, scratch_dir
from .fileio import atomic_write_text, sha256_file
from .throttle import file_lock

DRIVE_FOLDER = "Cygnus"
INDEX = WORKTREE / "storage" / "locations.jsonl"
LOCATION_FILE = "LOCATION.json"
MANIFEST_NAME = "MANIFEST.sha256"
COLAB_MYDRIVE = Path("/content/drive/MyDrive")
KINDS = ("colab_run", "batch", "tier1_pack", "handback", "cloud_run", "other")
# One writer kind per top-level area. A drive.file token cannot see folders another app created, so
# if both kinds wrote the same area, rclone would create a second, same-named folder beside the
# mount's (Drive allows duplicate names) and the logical path would stop meaning one place.
AREA_WRITER = {"colab_runs": "path", "batches": "rclone", "data": "rclone", "handbacks": "rclone",
               "cloud_runs": "gdrive"}
SCHEMA = "cygnus.storage_location/1"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"

Runner = Callable[..., subprocess.CompletedProcess]


class StorageError(RuntimeError):
    pass


class _MissingPath(StorageError):
    pass


def utc_now(*, timespec: str = "seconds") -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec=timespec).replace("+00:00", "Z")


def logical(path: str) -> str:
    """Normalise a location path relative to ``Cygnus/``; refuse anything that could leave it."""
    p = str(path).replace("\\", "/").strip("/")
    if p.startswith(DRIVE_FOLDER + "/"):
        p = p[len(DRIVE_FOLDER) + 1:]
    parts = [part for part in p.split("/") if part]
    if not parts or p == DRIVE_FOLDER or any(x in ("..", ".") for x in parts) or re.search(r"[:\x00-\x1f]", p):
        raise StorageError(f"{path!r} is not a path inside {DRIVE_FOLDER}/")
    return "/".join(parts)


def _relative_file(name: str) -> str:
    if (not name or re.search(r"[:\\\x00-\x1f]", name) or
            any(part in ("", ".", "..") for part in name.split("/"))):
        raise StorageError(f"unsafe relative path: {name!r}")
    return name


def _inside(root: Path, name: str) -> Path:
    target = root / name
    if not target.resolve().is_relative_to(root.resolve()):
        raise StorageError(f"path leaves {root}: {name!r}")
    return target


def search_url(path: str) -> str:
    """A Drive search for the location's folder name: works for the owner in any browser, no IDs."""
    return "https://drive.google.com/drive/search?q=" + quote(PurePosixPath(logical(path)).name)


def folder_url(folder_id: str | None) -> str | None:
    return f"https://drive.google.com/drive/folders/{folder_id}" if folder_id else None


# --------------------------------------------------------------------------- routes
@dataclass(frozen=True)
class Route:
    """Identify the mounted directory, rclone spec, or Drive folder ID for Cygnus."""

    kind: str
    base: str
    how: str

    @property
    def label(self) -> str:
        """A harness-neutral description for visibility records (no host names or local paths)."""
        if self.kind == "rclone":
            return f"rclone remote {self.base.split(':', 1)[0]}:"
        if self.kind == "gdrive":
            return "gdrive CLI"
        return "Colab drive.mount" if self.base.startswith(str(COLAB_MYDRIVE)) else "mounted folder"

    def join(self, path: str) -> str:
        if self.kind == "gdrive":
            raise StorageError("gdrive CLI paths must be resolved through folder listings")
        rel = logical(path)
        return f"{self.base.rstrip('/')}/{rel}" if self.kind == "rclone" else str(Path(self.base) / rel)


def _is_rclone_spec(value: str) -> bool:
    # "gdrive:Cygnus" is an rclone spec; "G:/My Drive/Cygnus" and "C:\\x" are Windows paths
    return bool(re.match(r"^[A-Za-z0-9_.\- ]{2,}:", value)) and not re.match(r"^[A-Za-z]:[\\/]", value)


def _rclone(args: list[str], run: Runner, timeout: int = 300) -> subprocess.CompletedProcess:
    if run is subprocess.run and not shutil.which("rclone"):
        raise StorageError("rclone is not on PATH")
    return run(["rclone", *args], capture_output=True, text=True, timeout=timeout)


def _gdrive(args: list[str], run: Runner, timeout: int = 120) -> subprocess.CompletedProcess:
    try:
        return run(["gdrive", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StorageError(f"gdrive {' '.join(args[:2])} failed: {exc}") from exc


def _gdrive_checked(args: list[str], run: Runner, timeout: int = 120) -> str:
    out = _gdrive(args, run, timeout)
    if out.returncode:
        raise StorageError(f"gdrive {' '.join(args[:2])} failed: {(out.stderr or '').strip()[-400:]}")
    return out.stdout


def _gdrive_rows(out: str) -> list[dict]:
    try:
        rows = json.loads(out)
    except (TypeError, ValueError) as exc:
        raise StorageError("invalid gdrive CLI JSON listing") from exc
    if isinstance(rows, dict):
        rows = rows.get("files")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise StorageError("invalid gdrive CLI JSON listing")
    return rows


def _is_drive_folder(row: dict) -> bool:
    return row.get("mimeType") == FOLDER_MIME or row.get("type") == "folder" or row.get("IsDir") is True


def _drive_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value) or value.startswith("-"):
        raise StorageError(f"invalid gdrive CLI ID: {value!r}")
    return value


def _find_cygnus(run: Runner) -> str | None:
    args = ["readonly", "search", "--name-exact", DRIVE_FOLDER, "--type", "folder", "--json"]
    folders = [row for row in _gdrive_rows(_gdrive_checked(args, run))
               if row.get("name") == DRIVE_FOLDER and _is_drive_folder(row) and not row.get("trashed")]
    if len(folders) > 1:
        raise StorageError("multiple Cygnus folders visible via gdrive CLI; set CYGNUS_DRIVE=gdrive-cli:<folder_id>")
    return _drive_id(folders[0].get("id")) if folders else None


def resolve_route(env: dict | None = None, run: Runner = subprocess.run,
                  colab_mydrive: Path = COLAB_MYDRIVE) -> Route | None:
    env = os.environ if env is None else env
    value = (env.get("CYGNUS_DRIVE") or "").strip()
    if value:
        if value.startswith("gdrive-cli:"):
            base = value.removeprefix("gdrive-cli:")
            if base == DRIVE_FOLDER:
                base = _find_cygnus(run)
                if base is None:
                    raise StorageError("no Cygnus folder visible via gdrive CLI")
            return Route("gdrive", _drive_id(base), "CYGNUS_DRIVE")
        if _is_rclone_spec(value):
            return Route("rclone", value.rstrip("/"), "CYGNUS_DRIVE")
        return Route("path", str(Path(value)), "CYGNUS_DRIVE")
    if (colab_mydrive / DRIVE_FOLDER).is_dir():
        return Route("path", str(colab_mydrive / DRIVE_FOLDER), "Colab mount")
    try:
        out = _rclone(["listremotes", "--long"], run, timeout=60)
    except (StorageError, OSError, subprocess.TimeoutExpired):
        out = None
    remotes = out.stdout.splitlines() if out is not None and out.returncode == 0 else []
    for line in remotes:
        name, _, kind = line.partition(":")
        if kind.strip() != "drive":
            continue
        try:
            probe = _rclone(["lsf", f"{name}:{DRIVE_FOLDER}", "--max-depth", "1"], run, timeout=120)
        except (StorageError, OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0:
            return Route("rclone", f"{name}:{DRIVE_FOLDER}", "rclone auto-detect")
    if run is subprocess.run and not shutil.which("gdrive"):
        return None
    try:
        auth = _gdrive(["auth", "status"], run)
    except StorageError:
        return None
    if auth.returncode == 0 and "Logged in" in f"{auth.stdout or ''}\n{auth.stderr or ''}":
        base = _find_cygnus(run)
        if base is not None:
            return Route("gdrive", base, "gdrive auto-detect")
    return None


def require_route(**kw) -> Route:
    route = resolve_route(**kw)
    if route is None:
        raise StorageError("no route to the Drive folder Cygnus/ in this harness: set CYGNUS_DRIVE to an "
                           "rclone spec (e.g. gdrive:Cygnus), a mounted directory or gdrive-cli:<folder_id>")
    return route


def default_area_for(route_kind: str) -> tuple[str, str]:
    areas = {"path": ("colab_runs", "colab_run"), "rclone": ("handbacks", "handback"),
             "gdrive": ("cloud_runs", "cloud_run")}
    try:
        return areas[route_kind]
    except KeyError as exc:
        raise StorageError(f"unknown route kind: {route_kind!r}") from exc


def visible(route: Route, path: str, run: Runner = subprocess.run) -> bool:
    if route.kind == "path":
        return Path(route.join(path)).is_dir()
    if route.kind == "gdrive":
        try:
            _drive_folder(route, logical(path), run, {})
        except _MissingPath:
            return False
        return True
    return _rclone(["lsf", route.join(path), "--max-depth", "1"], run, timeout=120).returncode == 0


def _digest(value) -> str | None:
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) else None


def _drive_children(parent: str, run: Runner) -> dict[str, dict]:
    args = ["readonly", "ls", _drive_id(parent), "--max", "0", "--json"]
    children = {}
    for row in _gdrive_rows(_gdrive_checked(args, run)):
        if row.get("trashed"):
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name:
            raise StorageError(f"missing gdrive CLI child name in folder {parent}")
        if name in children:
            raise StorageError(f"duplicate gdrive CLI child name {name!r} in folder {parent}")
        item = {"Name": name, "IsDir": _is_drive_folder(row), "ID": _drive_id(row.get("id"))}
        if row.get("size") is not None:
            try:
                item["Size"] = int(row["size"])
            except (ValueError, TypeError) as exc:
                raise StorageError(f"invalid gdrive CLI size for {name!r}") from exc
        digest = _digest(row.get("sha256Checksum")) or _digest(row.get("sha256"))
        if digest:
            item["Sha256"] = digest
        if row.get("mimeType") == SHORTCUT_MIME or row.get("type") == "shortcut" or row.get("shortcutDetails"):
            item["IsShortcut"] = True
        children[name] = item
    return children


def _drive_folder(route: Route, rel: str, run: Runner, listings: dict, *, create: bool = False) -> str:
    parent = _drive_id(route.base)
    for name in rel.split("/") if rel else ():
        if parent not in listings:
            listings[parent] = _drive_children(parent, run)
        item = listings[parent].get(name)
        if item is None and create:
            args = ["mutate", "mkdir", name, "--parent", parent, "--json"]
            if name.startswith("-"):
                args = ["mutate", "mkdir", "--parent", parent, "--json", "--", name]
            _gdrive_checked(args, run)
            listings[parent] = _drive_children(parent, run)
            item = listings[parent].get(name)
        if item is None:
            raise _MissingPath(f"Drive folder missing: Cygnus/{rel}")
        if not item["IsDir"] or item.get("IsShortcut"):
            raise StorageError(f"expected a Drive folder at {name!r} in Cygnus/{rel}")
        parent = item["ID"]
    return parent


def _drive_file(route: Route, rel: str, run: Runner, listings: dict) -> dict:
    parent, _, name = rel.rpartition("/")
    folder = _drive_folder(route, parent, run, listings)
    if folder not in listings:
        listings[folder] = _drive_children(folder, run)
    item = listings[folder].get(name)
    if item is None:
        raise _MissingPath(f"Drive file missing: Cygnus/{rel}")
    if item["IsDir"] or item.get("IsShortcut"):
        raise StorageError(f"expected a Drive file at Cygnus/{rel}")
    return item


def _drive_download(item: dict, target: Path, run: Runner) -> None:
    if item["IsDir"] or item.get("IsShortcut"):
        raise StorageError(f"expected a Drive file at {item['Name']!r}")
    _gdrive_checked(["readonly", "download", item["ID"], "--out", str(target)], run, timeout=3600)
    if not target.is_file():
        raise StorageError(f"gdrive CLI did not download {item['Name']!r}")


def _drive_hash(item: dict, run: Runner) -> str:
    if item["IsDir"] or item.get("IsShortcut"):
        raise StorageError(f"expected a Drive file at {item['Name']!r}")
    if item.get("Sha256"):
        return item["Sha256"]
    with tempfile.TemporaryDirectory() as scratch:
        target = Path(scratch) / "download"
        _drive_download(item, target, run)
        return sha256_file(target)


def _rclone_target(route: Route, rel: str) -> str:
    return f"{route.base.rstrip('/')}/{rel}" if rel else route.base


def list_children(route: Route, path: str = "", *, run: Runner = subprocess.run) -> list[dict]:
    """List the immediate children of a folder inside Cygnus."""
    rel = "" if str(path).replace("\\", "/").strip("/") in ("", DRIVE_FOLDER) else logical(path)
    return _list_children(route, rel, run)


def _list_children(route: Route, rel: str, run: Runner) -> list[dict]:
    if route.kind == "gdrive":
        return list(_drive_children(_drive_folder(route, rel, run, {}), run).values())
    if route.kind == "path":
        root = Path(route.base)
        rows = []
        for child in sorted(_inside(root, rel).iterdir()):
            _inside(root, child.relative_to(root).as_posix())
            item = {"Name": child.name, "IsDir": child.is_dir(), "ID": None}
            if child.is_file():
                item["Size"] = child.stat().st_size
            rows.append(item)
        return rows
    if route.kind != "rclone":
        raise StorageError(f"unknown route kind: {route.kind!r}")
    out = _rclone(["lsjson", _rclone_target(route, rel), "--max-depth", "1"], run, timeout=120)
    if out.returncode:
        raise StorageError(f"rclone listing failed: {out.stderr[-400:]}")
    rows = []
    for row in json.loads(out.stdout):
        item = {"Name": row["Name"], "IsDir": row["IsDir"], "ID": row.get("ID")}
        if "Size" in row:
            item["Size"] = row["Size"]
        hashes = {key.lower().replace("-", ""): value for key, value in (row.get("Hashes") or {}).items()}
        digest = _digest(row.get("Sha256")) or _digest(hashes.get("sha256"))
        if digest:
            item["Sha256"] = digest
        rows.append(item)
    return rows


def read_bytes(route: Route, path: str, *, run: Runner = subprocess.run) -> bytes:
    """Read a file inside Cygnus."""
    return _read_bytes(route, logical(path), run, {})


def _read_bytes(route: Route, rel: str, run: Runner, listings: dict) -> bytes:
    if route.kind == "path":
        try:
            return _inside(Path(route.base), rel).read_bytes()
        except FileNotFoundError as exc:
            raise _MissingPath(f"Drive file missing: Cygnus/{rel}") from exc
    if route.kind == "gdrive":
        item = _drive_file(route, rel, run, listings)
        with tempfile.TemporaryDirectory() as scratch:
            target = Path(scratch) / "download"
            _drive_download(item, target, run)
            return target.read_bytes()
    if route.kind != "rclone":
        raise StorageError(f"unknown route kind: {route.kind!r}")
    if run is subprocess.run and not shutil.which("rclone"):
        raise StorageError("rclone is not on PATH")
    out = run(["rclone", "cat", _rclone_target(route, rel)], capture_output=True, text=False, timeout=120)
    if out.returncode in (3, 4):
        raise _MissingPath(f"Drive file missing: Cygnus/{rel}")
    if out.returncode:
        raise StorageError(f"rclone cat failed for Cygnus/{rel}: {out.stderr[-400:]!r}")
    return out.stdout.encode("utf-8") if isinstance(out.stdout, str) else out.stdout


def _drive_tree(folder: str, run: Runner, ancestors: tuple[str, ...] = ()):
    if folder in ancestors:
        raise StorageError(f"cycle in Drive folder listing at {folder!r}")
    for item in _drive_children(folder, run).values():
        name = _relative_file(item["Name"])
        if "/" in name:
            raise StorageError(f"invalid Drive child name: {name!r}")
        if item["IsDir"] and not item.get("IsShortcut"):
            for rel, entry in _drive_tree(item["ID"], run, (*ancestors, folder)):
                yield f"{name}/{rel}", entry
        else:
            yield name, item


def _read_pull_manifest(data: bytes) -> dict[str, str]:
    from .colab import read_manifest

    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / MANIFEST_NAME
        path.write_bytes(data)
        try:
            manifest = read_manifest(path)
        except ValueError as exc:
            raise StorageError(f"invalid {MANIFEST_NAME}: {exc}") from exc
    return {_relative_file(name): digest for name, digest in manifest.items()}


def _unmanifested_files(route: Route, rel: str, run: Runner) -> list[str]:
    if route.kind == "path":
        root = _inside(Path(route.base), rel)
        if not root.is_dir():
            raise _MissingPath(f"Drive folder missing: Cygnus/{rel}")
        return sorted(file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file())
    if route.kind == "gdrive":
        return sorted(name for name, _ in _drive_tree(_drive_folder(route, rel, run, {}), run))
    out = _rclone(["lsjson", _rclone_target(route, rel), "--recursive", "--files-only"], run, timeout=120)
    if out.returncode:
        raise StorageError(f"rclone listing failed: {out.stderr[-400:]}")
    return sorted(row["Path"] for row in json.loads(out.stdout))


def _verify_pulled(path: Path, name: str, digest: str | None) -> None:
    if not path.is_file():
        raise StorageError(f"file missing from transfer: {name}")
    if digest is not None and sha256_file(path) != digest:
        raise StorageError(f"checksum mismatch for {name}")


def _pull_rclone(route: Route, rel: str, targets: dict[str, Path], expected: dict[str, str], dest: Path,
                 run: Runner) -> None:
    with tempfile.TemporaryDirectory(prefix=".cygnus-pull-", dir=dest) as scratch:
        selection = Path(scratch) / "selection"
        selection.write_text("".join(f"{name}\n" for name in targets), encoding="utf-8", newline="\n")
        staging = Path(scratch) / "files"
        args = ["copy", _rclone_target(route, rel), str(staging), "--files-from-raw", str(selection),
                "--transfers", "8", "--checkers", "8"]
        if len(targets) <= 50:
            args.append("--no-traverse")
        out = _rclone(args, run, timeout=3600)
        if out.returncode:
            raise StorageError(f"rclone pull failed: {out.stderr[-400:]}")
        for name in targets:
            _verify_pulled(_inside(staging, name), name, expected.get(name))
        for name, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / name, target)


def pull(path: str, dest: Path, *, files: list[str] | None = None, verify: bool = True,
         route: Route | None = None, run: Runner = subprocess.run, workers: int = 4) -> dict:
    """Pull selected files or a manifest's contents into a local directory."""
    rel = logical(path)
    selected = [_relative_file(name) for name in files] if files is not None else None
    route = route or require_route(run=run)
    listings = {}
    manifest = None
    manifest_sha256 = None
    try:
        data = _read_bytes(route, f"{rel}/{MANIFEST_NAME}", run, listings)
    except _MissingPath:
        if verify:
            raise
    else:
        manifest = _read_pull_manifest(data)
        manifest_sha256 = hashlib.sha256(data).hexdigest()
    if selected is not None:
        names = selected
    elif manifest is not None:
        names = list(manifest)
    else:
        names = _unmanifested_files(route, rel, run)
    dest = Path(dest)
    targets = {_relative_file(name): _inside(dest, name) for name in names}
    known = dict(manifest or {})
    if manifest_sha256 is not None:
        known[MANIFEST_NAME] = manifest_sha256
    if verify and manifest is not None:
        unknown = targets.keys() - known.keys()
        if unknown:
            raise StorageError(f"files missing from {MANIFEST_NAME}: {sorted(unknown)}")
    expected = known if verify else {}
    skipped = [name for name, target in targets.items()
               if name in known and target.is_file() and sha256_file(target) == known[name]]
    skipped_names = set(skipped)
    pending = {name: target for name, target in targets.items() if name not in skipped_names}
    dest.mkdir(parents=True, exist_ok=True)
    if pending and route.kind == "rclone":
        _pull_rclone(route, rel, pending, expected, dest, run)
    elif pending:
        items = {}
        if route.kind == "gdrive":
            items = {name: _drive_file(route, f"{rel}/{name}", run, listings) for name in pending}

        def transfer(name: str) -> None:
            target = pending[name]
            target.parent.mkdir(parents=True, exist_ok=True)
            prefix = f".part.{os.getpid()}.{threading.get_ident()}."
            with tempfile.NamedTemporaryFile(prefix=prefix, dir=target.parent, delete=False) as temp:
                part = Path(temp.name)
            try:
                if route.kind == "gdrive":
                    part.unlink()
                    _drive_download(items[name], part, run)
                else:
                    try:
                        shutil.copyfile(_inside(Path(route.base), f"{rel}/{name}"), part)
                    except FileNotFoundError as exc:
                        raise _MissingPath(f"Drive file missing: Cygnus/{rel}/{name}") from exc
                _verify_pulled(part, name, expected.get(name))
                os.replace(part, target)
            finally:
                part.unlink(missing_ok=True)

        if route.kind == "gdrive":
            with ThreadPoolExecutor(max_workers=max(1, min(8, workers))) as pool:
                list(pool.map(transfer, pending))
        else:
            for name in pending:
                transfer(name)
    return {"id": rel, "dest": str(dest), "route": route.label, "pulled": list(pending),
            "skipped_verified": skipped, "files": len(targets), "manifest_sha256": manifest_sha256}


def remote_hashes(route: Route, path: str, run: Runner = subprocess.run) -> dict[str, str]:
    """``{relative POSIX path: sha256}`` of every file under the location, as the route reads it."""
    if route.kind == "path":
        base = Path(route.base)
        root = _inside(base, logical(path))
        return {f.relative_to(root).as_posix(): sha256_file(_inside(base, f.relative_to(base).as_posix()))
                for f in sorted(root.rglob("*")) if f.is_file()}
    if route.kind == "gdrive":
        folder = _drive_folder(route, logical(path), run, {})
        return {rel: _drive_hash(item, run) for rel, item in _drive_tree(folder, run)}
    out = _rclone(["hashsum", "sha256", route.join(path)], run, timeout=900)
    if out.returncode != 0 and "hash type not supported" in (out.stderr or "").lower():
        out = _rclone(["hashsum", "sha256", "--download", route.join(path)], run, timeout=900)
    if out.returncode != 0:
        raise StorageError(f"rclone hashsum failed for {route.join(path)}: {out.stderr.strip()[-300:]}")
    rows = (ln.split(None, 1) for ln in out.stdout.splitlines() if ln.strip())
    return {name.strip(): h for h, name in rows}


def folder_id(route: Route, path: str, run: Runner = subprocess.run) -> str | None:
    """The Drive folder ID of a location, when the route can tell (rclone: from the parent listing;
    a Colab mount: the ``user.drive.id`` extended attribute). ``None`` when it cannot."""
    rel = logical(path)
    if route.kind == "path":
        try:
            return os.getxattr(route.join(rel), "user.drive.id").decode() or None  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return None
    if route.kind == "gdrive":
        try:
            return _drive_folder(route, rel, run, {})
        except _MissingPath:
            return None
    parent, name = str(PurePosixPath(rel).parent), PurePosixPath(rel).name
    target = route.base if parent == "." else route.join(parent)
    out = _rclone(["lsjson", target, "--dirs-only"], run, timeout=120)
    if out.returncode != 0:
        return None
    for item in json.loads(out.stdout or "[]"):
        if item.get("Name") == name:
            return item.get("ID")
    return None


# --------------------------------------------------------------------------- index
def read_index(index: Path = INDEX) -> list[dict]:
    if not index.is_file():
        return []
    return [json.loads(ln) for ln in index.read_text(encoding="utf-8").splitlines() if ln.strip()]


def write_index(entries: list[dict], index: Path = INDEX) -> Path:
    body = "".join(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n"
                   for e in sorted(entries, key=lambda e: e["id"]))
    return atomic_write_text(index, body)


def _index_lock(index: Path):
    key = hashlib.sha256(os.fsencode(os.path.normcase(index.resolve()))).hexdigest()
    return file_lock(Path(tempfile.gettempdir()) / "cygnus-locks" / f"storage-index-{key}.lock")


def validate(entry: dict) -> dict:
    missing = [k for k in ("id", "kind", "drive_path", "created_utc", "writer", "producer") if not entry.get(k)]
    if missing:
        raise StorageError(f"location entry lacks {missing}")
    if entry["kind"] not in KINDS:
        raise StorageError(f"kind {entry['kind']!r} not in {KINDS}")
    if entry["id"] != logical(entry["id"]) or entry["drive_path"] != f"{DRIVE_FOLDER}/{entry['id']}":
        raise StorageError(f"id/drive_path mismatch: {entry['id']!r} vs {entry['drive_path']!r}")
    local = entry.get("local_copy")
    if local is not None and not str(local).startswith("scratch:"):
        raise StorageError("local_copy must be scratch-relative ('scratch:<path>'), never a machine path")
    for key in ("links",):
        for url in (entry.get(key) or {}).values():
            if url and not str(url).startswith("https://drive.google.com/"):
                raise StorageError(f"unexpected link {url!r}")
    return entry


def make_entry(path: str, *, kind: str, writer: str, producer: str, commit: str | None = None,
               manifest_sha256: str | None = None, files: int | None = None, drive_folder_id: str | None = None,
               local_copy: str | None = None, notes: str | None = None, created_utc: str | None = None) -> dict:
    rel = logical(path)
    return validate({
        "schema": SCHEMA, "id": rel, "kind": kind, "drive_path": f"{DRIVE_FOLDER}/{rel}",
        "created_utc": created_utc or utc_now(), "writer": writer, "producer": producer, "commit": commit,
        "manifest_sha256": manifest_sha256, "files": files, "drive_folder_id": drive_folder_id,
        "links": {"folder": folder_url(drive_folder_id), "search": search_url(rel)},
        "local_copy": local_copy, "visible_via": {}, "notes": notes,
    })


def upsert(entry: dict, index: Path = INDEX) -> dict:
    """Add or update an entry; visibility observations already recorded are kept and merged."""
    validate(entry)
    with _index_lock(index):
        entries = read_index(index)
        old = next((e for e in entries if e["id"] == entry["id"]), None)
        if old:
            merged = {**old, **{k: v for k, v in entry.items() if v not in (None, {}, "")}}
            merged["visible_via"] = {**old.get("visible_via", {}), **entry.get("visible_via", {})}
            if merged.get("drive_folder_id"):
                merged["links"] = {"folder": folder_url(merged["drive_folder_id"]), "search": search_url(merged["id"])}
            entry = merged
        write_index([e for e in entries if e["id"] != entry["id"]] + [entry], index)
    return entry


def record_visibility(entry_id: str, label: str, seen: bool, index: Path = INDEX, note: str | None = None) -> dict:
    obs = {"state": "visible" if seen else "not_visible", "utc": utc_now()}
    if note:
        obs["note"] = note
    with _index_lock(index):
        entries = read_index(index)
        entry = next((e for e in entries if e["id"] == logical(entry_id)), None)
        if entry is None:
            raise StorageError(f"no location {entry_id!r} in {index.name}")
        entry.setdefault("visible_via", {})[label] = obs
        write_index(entries, index)
    return entry


def scratch_relative(local: Path) -> str | None:
    try:
        return "scratch:" + Path(local).resolve().relative_to(scratch_dir().resolve()).as_posix()
    except ValueError:
        return None


# --------------------------------------------------------------------------- upload
def _upload_path_files(route: Route, rel: str, folders: list[str], paths: dict[str, Path],
                       hashes: dict[str, str]) -> None:
    base = Path(route.base)
    dest = _inside(base, rel)
    directories = [dest, *(_inside(base, f"{rel}/{name}") for name in folders)]
    for directory in directories:
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise StorageError(f"expected a directory at {directory}")
    loc = _inside(base, f"{rel}/{LOCATION_FILE}")
    if loc.is_symlink() or (loc.exists() and not loc.is_file()):
        raise StorageError(f"expected a file at {loc}")
    pending = []
    for name, file in paths.items():
        target = _inside(base, f"{rel}/{name}")
        if not target.is_symlink() and not target.exists():
            pending.append((name, file, target))
        elif target.is_symlink() or not target.is_file() or sha256_file(target) != hashes[name]:
            raise StorageError(f"immutable upload refused because the remote file differs at Cygnus/{rel}/{name}")
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
    for name, file, target in pending:
        expected = hashes[name]
        prefix = f".uploading.{os.getpid()}.{threading.get_ident()}."
        with tempfile.NamedTemporaryFile(prefix=prefix, dir=target.parent, delete=False) as temp:
            part = Path(temp.name)
        try:
            shutil.copy2(file, part)
            if sha256_file(part) != expected:
                raise StorageError(f"staged upload checksum differs for Cygnus/{rel}/{name}")
            try:
                os.link(part, target)
            except FileExistsError as exc:
                if target.is_symlink() or not target.is_file() or sha256_file(target) != expected:
                    raise StorageError(f"immutable upload refused because the remote file differs "
                                       f"at Cygnus/{rel}/{name}") from exc
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.ENOSYS, errno.EINVAL):
                    raise
                if target.exists() or target.is_symlink():
                    if target.is_symlink() or not target.is_file() or sha256_file(target) != expected:
                        raise StorageError(f"immutable upload refused because the remote file differs "
                                           f"at Cygnus/{rel}/{name}") from exc
                else:
                    try:
                        os.replace(part, target)
                    except OSError:
                        shutil.copyfile(part, target)
                    if sha256_file(target) != expected:
                        raise StorageError(f"uploaded file checksum differs for Cygnus/{rel}/{name}") from exc
        finally:
            part.unlink(missing_ok=True)


def _upload_drive_files(route: Route, rel: str, folders: list[str], paths: dict[str, Path],
                        hashes: dict[str, str], run: Runner) -> str:
    listings = {}
    dest_folder = _drive_folder(route, rel, run, listings, create=True)
    for name in folders:
        _drive_folder(route, f"{rel}/{name}", run, listings, create=True)
    pending = []
    for name, file in paths.items():
        parent, _, leaf = f"{rel}/{name}".rpartition("/")
        folder = _drive_folder(route, parent, run, listings)
        if folder not in listings:
            listings[folder] = _drive_children(folder, run)
        existing = listings[folder].get(leaf)
        if existing is None:
            pending.append((file, folder))
        elif _drive_hash(existing, run) != hashes[name]:
            raise StorageError(f"gdrive immutable upload refused: remote file differs at Cygnus/{rel}/{name}")
    try:
        workers = max(1, min(4, int(os.environ.get("CYGNUS_UPLOAD_WORKERS", "2"))))
    except ValueError:
        workers = 2

    def transfer(item):
        file, parent = item
        _gdrive_checked(["mutate", "upload", str(file), "--parent", parent, "--json"], run, timeout=3600)

    if pending:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(transfer, pending))
    return dest_folder


def _write_drive_location(loc: Path, folder: str, run: Runner) -> None:
    previous = _drive_children(folder, run).get(LOCATION_FILE)
    if previous is None:
        _gdrive_checked(["mutate", "upload", str(loc), "--parent", folder, "--json"], run)
    else:
        if previous["IsDir"] or previous.get("IsShortcut"):
            raise StorageError(f"expected a Drive file at {LOCATION_FILE}")
        _gdrive_checked(["mutate", "update", previous["ID"], str(loc), "--json"], run)
    current = _drive_children(folder, run).get(LOCATION_FILE)
    if current is None or _drive_hash(current, run) != sha256_file(loc):
        raise StorageError(f"{LOCATION_FILE} did not read back identically from gdrive CLI")


def upload(local: Path, path: str, *, kind: str, producer: str, route: Route | None = None,
           run: Runner = subprocess.run, commit: str | None = None, notes: str | None = None,
           index: Path | None = None, record_local: bool = True) -> dict:
    """Copy a local directory to ``Cygnus/<path>`` through this harness's route, verify every file's
    SHA-256 *as read back from Drive*, write ``LOCATION.json`` beside it and record it in the index.

    A manifest (``MANIFEST.sha256``) is written into ``local`` first when it has none. Refuses to
    overwrite a location whose remote files differ from the local ones."""
    from .colab import read_manifest, write_manifest

    local = Path(local).absolute()
    if local.is_symlink():
        raise StorageError(f"upload refuses symlink: {local}")
    if not local.is_dir():
        raise StorageError(f"{local} is not a directory")
    route = route or require_route(run=run)
    rel = logical(path)
    area = rel.split("/", 1)[0]
    if area not in AREA_WRITER:
        raise StorageError(f"unknown area {area!r}: use one of {sorted(AREA_WRITER)} (docs/STORAGE.md)")
    if AREA_WRITER[area] != route.kind:
        raise StorageError(f"{area}/ is written only through a {AREA_WRITER[area]} route; this harness reaches "
                           f"Drive through {route.label} (a second, same-named folder would appear)")
    man_path = _inside(local, MANIFEST_NAME)
    loc = _inside(local, LOCATION_FILE)
    paths = {}
    folders = []
    for file in sorted(local.rglob("*")):
        name = _relative_file(file.relative_to(local).as_posix())
        if file.is_symlink():
            raise StorageError(f"upload refuses symlink: {name}")
        _inside(local, name)
        if name in (MANIFEST_NAME, LOCATION_FILE) and not file.is_file():
            raise StorageError(f"expected a file at {name}")
        if file.is_dir():
            folders.append(name)
        elif file.is_file():
            if name not in (MANIFEST_NAME, LOCATION_FILE):
                paths[name] = file
        else:
            raise StorageError(f"upload requires a regular file: {name}")
    hashes = {name: sha256_file(file) for name, file in paths.items()}
    if not man_path.is_file():
        payload = {name: digest for name, digest in hashes.items()
                   if paths[name].name not in (MANIFEST_NAME, LOCATION_FILE)}
        write_manifest(man_path, payload, comment=f"Cygnus/{rel}; written by cygnus.storage")
    manifest = read_manifest(man_path)
    for name, digest in manifest.items():
        if hashes.get(_relative_file(name)) != digest:
            raise StorageError(f"local file does not match {MANIFEST_NAME}: {name}")
    manifest_sha256 = sha256_file(man_path)
    paths[MANIFEST_NAME] = man_path
    hashes[MANIFEST_NAME] = manifest_sha256
    writer = nullcontext()
    if route.kind == "gdrive":
        key = hashlib.sha256(f"{route.base}/{area}".encode()).hexdigest()
        writer = file_lock(scratch_dir("drive_writers") / f"{key}.lock")
    with writer:
        drive_folder = None
        if route.kind == "path":
            _upload_path_files(route, rel, folders, paths, hashes)
        elif route.kind == "gdrive":
            drive_folder = _upload_drive_files(route, rel, folders, paths, hashes, run)
        else:
            out = _rclone(["copy", str(local), route.join(rel), "--checksum", "--immutable",
                           "--exclude", f"/{LOCATION_FILE}"], run, timeout=3600)
            if out.returncode != 0:
                raise StorageError(f"rclone copy failed: {out.stderr.strip()[-400:]}")
        seen = remote_hashes(route, rel, run)
        bad = sorted(f for f, h in hashes.items() if seen.get(f) != h)
        if bad:
            raise StorageError(f"{len(bad)} file(s) not read back identically from {route.label} Cygnus/{rel}: {bad[:5]}")
        entry = make_entry(rel, kind=kind, writer=route.label, producer=producer, commit=commit,
                           manifest_sha256=manifest_sha256, files=len(manifest),
                           drive_folder_id=drive_folder or folder_id(route, rel, run),
                           local_copy=scratch_relative(local) if record_local else None, notes=notes,
                           created_utc=utc_now(timespec="microseconds"))
        entry["visible_via"] = {route.label: {"state": "visible", "utc": utc_now(),
                                              "note": f"{len(manifest)} file(s) read back, SHA-256 identical"}}
        location_text = json.dumps(entry, indent=1, sort_keys=True) + "\n"
        with tempfile.TemporaryDirectory(prefix="cygnus-location-") as staging:
            staged_loc = Path(staging) / LOCATION_FILE
            staged_loc.write_bytes(location_text.encode("utf-8"))
            if route.kind == "path":
                dest_loc = Path(route.join(rel)) / LOCATION_FILE
                tmp_loc = dest_loc.parent / f".{LOCATION_FILE}.writing.{os.getpid()}.{threading.get_ident()}"
                try:
                    shutil.copyfile(staged_loc, tmp_loc)
                    os.replace(tmp_loc, dest_loc)
                finally:
                    tmp_loc.unlink(missing_ok=True)
            elif route.kind == "gdrive":
                _write_drive_location(staged_loc, drive_folder, run)
            else:
                out = _rclone(["copyto", str(staged_loc), route.join(f"{rel}/{LOCATION_FILE}")], run, timeout=300)
                if out.returncode != 0:
                    raise StorageError(f"could not write {LOCATION_FILE}: {out.stderr.strip()[-300:]}")
        registered = upsert(entry, INDEX if index is None else index)
        atomic_write_text(loc, location_text)
        return registered


# --------------------------------------------------------------------------- CLI
def _table(entries: list[dict]) -> str:
    lines = []
    for e in entries:
        link = e["links"].get("folder") or e["links"]["search"]
        vis = ", ".join(f"{k}: {v['state']}" for k, v in sorted(e.get("visible_via", {}).items())) or "unchecked"
        lines.append(f"{e['id']}  [{e['kind']}; {e['files'] or '?'} file(s); written by {e['writer']}]\n"
                     f"    {link}\n    visibility: {vis}")
    return "\n".join(lines) or "(no locations recorded)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cygnus.storage", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("where", help="show how this harness reaches Cygnus/ and where scratch is")
    sub.add_parser("list", help="every recorded location, with links and visibility")
    ls = sub.add_parser("ls", help="list children under Cygnus/")
    ls.add_argument("path", nargs="?", default="")
    p = sub.add_parser("pull", help="copy files from Cygnus/ to a local directory")
    p.add_argument("path")
    p.add_argument("dest", type=Path)
    p.add_argument("--file", dest="files", action="append", metavar="NAME")
    p.add_argument("--no-verify", dest="verify", action="store_false")
    p.add_argument("--workers", type=int, default=4)
    c = sub.add_parser("check", help="record whether this harness can see each location (or one)")
    c.add_argument("id", nargs="?")
    u = sub.add_parser("upload", help="copy a local directory to Cygnus/<path>, verify, record")
    u.add_argument("local")
    u.add_argument("path")
    u.add_argument("--kind", required=True, choices=KINDS)
    u.add_argument("--producer", required=True, help="what produced it, e.g. 'cygnus.batch suite-2026-09-26'")
    u.add_argument("--commit")
    u.add_argument("--notes")
    a = sub.add_parser("add", help="record an entry from a LOCATION.json (e.g. written by the Colab notebook)")
    a.add_argument("file")
    args = ap.parse_args(argv)

    if args.cmd == "where":
        route = resolve_route()
        print(json.dumps({"route": None if route is None else {"kind": route.kind, "base": route.base,
                                                               "found_by": route.how, "label": route.label},
                          "index": str(INDEX.relative_to(WORKTREE).as_posix()), "locations": len(read_index())},
                         indent=1))
        return 0 if route else 1
    if args.cmd == "list":
        print(_table(read_index()))
        return 0
    if args.cmd == "ls":
        print(json.dumps(list_children(require_route(), args.path), indent=2))
        return 0
    if args.cmd == "pull":
        print(json.dumps(pull(args.path, args.dest, files=args.files, verify=args.verify, workers=args.workers),
                         indent=2))
        return 0
    if args.cmd == "check":
        route = require_route()
        ids = [logical(args.id)] if args.id else [e["id"] for e in read_index()]
        for i in ids:
            seen = visible(route, i)
            record_visibility(i, route.label, seen)
            print(f"{'visible    ' if seen else 'NOT visible'}  {i}  via {route.label}")
        return 0
    if args.cmd == "upload":
        e = upload(Path(args.local), args.path, kind=args.kind, producer=args.producer,
                   commit=args.commit, notes=args.notes)
        print(_table([e]))
        return 0
    if args.cmd == "add":
        entry = json.loads(Path(args.file).read_text(encoding="utf-8"))
        print(_table([upsert(entry)]))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
