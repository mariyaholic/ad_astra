"""cygnus.storage: harness-neutral Drive locations, the committed index and verified uploads (offline)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from cygnus import storage as S
from cygnus.colab import write_manifest


def _cp(rc=0, out="", err=""):
    return subprocess.CompletedProcess([], rc, out, err)


class FakeDrive:
    def __init__(self):
        self.rows = {"cygnus-id": {"id": "cygnus-id", "name": "Cygnus", "mimeType": S.FOLDER_MIME}}
        self.contents = {}
        self.calls = []
        self.search = [self.rows["cygnus-id"]]
        self.logged_in = True
        self.corrupt_uploads = set()
        self.route = S.Route("gdrive", "cygnus-id", "test")

    def add(self, parent, name, data=None, *, checksum=False):
        entry_id = f"item-{len(self.rows)}"
        row = {"id": entry_id, "name": name, "parents": [parent]}
        if data is None:
            row["mimeType"] = S.FOLDER_MIME
        else:
            row.update(mimeType="application/octet-stream", size=str(len(data)))
            if checksum:
                row["sha256Checksum"] = hashlib.sha256(data).hexdigest().upper()
            self.contents[entry_id] = data
        self.rows[entry_id] = row
        return entry_id

    def run(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd == ["rclone", "listremotes", "--long"]:
            return _cp(out="test: drive\n")
        if cmd == ["rclone", "lsf", "test:Cygnus", "--max-depth", "1"]:
            return _cp(rc=3)
        if cmd == ["gdrive", "auth", "status"]:
            return _cp(out="Logged in" if self.logged_in else "Login required")
        if cmd == ["gdrive", "readonly", "search", "--name-exact", "Cygnus", "--type", "folder", "--json"]:
            return _cp(out=json.dumps({"files": self.search}))
        if cmd[:3] == ["gdrive", "readonly", "ls"]:
            assert cmd[4:] == ["--max", "0", "--json"]
            assert self.rows[cmd[3]]["mimeType"] == S.FOLDER_MIME
            return _cp(out=json.dumps([row for row in self.rows.values() if cmd[3] in row.get("parents", [])]))
        if cmd[:3] == ["gdrive", "readonly", "download"]:
            assert cmd[4] == "--out"
            Path(cmd[5]).write_bytes(self.contents[cmd[3]])
            return _cp()
        if cmd[:3] in (["gdrive", "mutate", "mkdir"], ["gdrive", "mutate", "upload"]):
            assert cmd[4] == "--parent" and cmd[6:] == ["--json"]
            if cmd[2] == "mkdir":
                entry_id = self.add(cmd[5], cmd[3])
            else:
                file = Path(cmd[3])
                data = b"corrupted" if file.name in self.corrupt_uploads else file.read_bytes()
                entry_id = self.add(cmd[5], file.name, data, checksum=file.suffix == ".log")
            return _cp(out=json.dumps(self.rows[entry_id]))
        if cmd[:3] == ["gdrive", "mutate", "update"]:
            assert cmd[5:] == ["--json"]
            self.contents[cmd[3]] = Path(cmd[4]).read_bytes()
            return _cp(out=json.dumps(self.rows[cmd[3]]))
        pytest.fail(f"unexpected Drive command: {cmd}")


def _tree(root: Path) -> Path:
    (root / "batch" / "logs").mkdir(parents=True)
    (root / "batch" / "journal.jsonl").write_text('{"event": "end"}\n', encoding="utf-8")
    (root / "batch" / "logs" / "a.log").write_text("ok\n", encoding="utf-8")
    (root / "ledger.sqlite").write_bytes(b"SQLite format 3\x00" + bytes(64))
    return root


@pytest.mark.parametrize("raw,want", [("colab_runs/b1", "colab_runs/b1"), ("Cygnus/colab_runs/b1/", "colab_runs/b1"),
                                      ("batches\\x", "batches/x")])
def test_logical_paths_are_relative_to_the_cygnus_folder(raw, want):
    assert S.logical(raw) == want


@pytest.mark.parametrize("bad", ["", "Cygnus", "../x", "a/../../b", "gdrive:Cygnus/x"])
def test_logical_paths_cannot_leave_cygnus(bad):
    with pytest.raises(S.StorageError):
        S.logical(bad)


def test_rclone_specs_are_told_apart_from_windows_and_posix_paths():
    assert S._is_rclone_spec("gdrive:Cygnus") and S._is_rclone_spec("cygnus:Cygnus")
    assert not S._is_rclone_spec("G:/My Drive/Cygnus") and not S._is_rclone_spec("C:\\Drive\\Cygnus")
    assert not S._is_rclone_spec("/content/drive/MyDrive/Cygnus")


def test_route_prefers_the_environment_then_the_colab_mount_then_rclone(tmp_path):
    def no_rclone(*args, **kwargs):
        pytest.fail("rclone must not be consulted")

    r = S.resolve_route(env={"CYGNUS_DRIVE": "gdrive:Cygnus/"}, run=no_rclone, colab_mydrive=tmp_path)
    assert (r.kind, r.base, r.how, r.label) == ("rclone", "gdrive:Cygnus", "CYGNUS_DRIVE", "rclone remote gdrive:")
    r = S.resolve_route(env={"CYGNUS_DRIVE": str(tmp_path)}, run=no_rclone, colab_mydrive=tmp_path)
    assert r.kind == "path" and r.how == "CYGNUS_DRIVE"
    (tmp_path / "Cygnus").mkdir()
    r = S.resolve_route(env={}, run=no_rclone, colab_mydrive=tmp_path)
    assert r.kind == "path" and r.how == "Colab mount"


def test_rclone_auto_detect_takes_the_first_drive_remote_that_has_cygnus(tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[1:])
        if cmd[1] == "listremotes":
            return _cp(out="s3box: s3\nother: drive\nmine: drive\n")
        return _cp(rc=0 if cmd[2] == "mine:Cygnus" else 3)

    r = S.resolve_route(env={}, run=run, colab_mydrive=tmp_path)
    assert r.base == "mine:Cygnus" and r.how == "rclone auto-detect"
    assert ["lsf", "s3box:Cygnus", "--max-depth", "1"] not in calls       # non-drive remotes never probed
    assert S.resolve_route(env={}, run=lambda c, **k: _cp(out="x: drive\n") if c[1] == "listremotes" else _cp(rc=3),
                           colab_mydrive=tmp_path) is None


def test_upload_through_a_mounted_folder_verifies_writes_location_and_indexes(tmp_path, monkeypatch):
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    local = _tree(tmp_path / "scratch" / "colab_runs" / "b1")
    drive = tmp_path / "drive" / "Cygnus"
    drive.mkdir(parents=True)
    index = tmp_path / "locations.jsonl"
    route = S.Route("path", str(drive), "CYGNUS_DRIVE")
    e = S.upload(local, "colab_runs/b1", kind="colab_run", producer="test", route=route, index=index, commit="a" * 40)
    assert e["id"] == "colab_runs/b1" and e["drive_path"] == "Cygnus/colab_runs/b1" and e["files"] == 3
    assert e["local_copy"] == "scratch:colab_runs/b1"
    assert e["links"]["search"].endswith("q=b1") and e["links"]["folder"] is None     # no xattr off Colab
    assert e["visible_via"]["mounted folder"]["state"] == "visible"
    assert (drive / "colab_runs" / "b1" / "LOCATION.json").is_file() and (local / "LOCATION.json").is_file()
    assert (drive / "colab_runs" / "b1" / "MANIFEST.sha256").is_file()
    assert S.read_index(index) == [e]


@pytest.mark.parametrize("damaged", ["ledger.sqlite", S.MANIFEST_NAME])
def test_upload_refuses_when_drive_reads_back_different_bytes(tmp_path, monkeypatch, damaged):
    local = _tree(tmp_path / "l")
    drive = tmp_path / "Cygnus"
    drive.mkdir()
    remote_hashes = S.remote_hashes

    def damaged_hashes(route, path, run):
        return {**remote_hashes(route, path, run), damaged: "0" * 64}

    monkeypatch.setattr(S, "remote_hashes", damaged_hashes)
    with pytest.raises(S.StorageError, match="not read back identically"):
        S.upload(local, "colab_runs/x", kind="colab_run", producer="t", route=S.Route("path", str(drive), "t"),
                 index=tmp_path / "i.jsonl")
    assert not (tmp_path / "i.jsonl").exists()


def test_mounted_upload_refuses_to_overwrite_a_changed_file(tmp_path):
    local = _tree(tmp_path / "local")
    drive = tmp_path / "Cygnus"
    route = S.Route("path", str(drive), "test")
    index = tmp_path / "index.jsonl"
    options = {"kind": "colab_run", "producer": "test", "route": route, "index": index}
    original = S.upload(local, "colab_runs/run", **options)
    remote = drive / original["id"]
    old_manifest = (remote / S.MANIFEST_NAME).read_bytes()
    old_ledger = (remote / "ledger.sqlite").read_bytes()
    (local / "ledger.sqlite").write_bytes(b"new ledger")
    (local / "added.txt").write_text("new file")
    (local / S.MANIFEST_NAME).unlink()

    with pytest.raises(S.StorageError, match="immutable upload refused.*ledger.sqlite"):
        S.upload(local, "colab_runs/run", **options)

    assert (remote / "ledger.sqlite").read_bytes() == old_ledger
    assert (remote / S.MANIFEST_NAME).read_bytes() == old_manifest
    assert not (remote / "added.txt").exists()
    assert S.read_index(index) == [original]


def test_mounted_upload_writes_location_atomically(tmp_path, monkeypatch):
    local = _tree(tmp_path / "local")
    drive = tmp_path / "Cygnus"
    drive.mkdir()
    route = S.Route("path", str(drive), "test")
    index = tmp_path / "index.jsonl"
    first = S.upload(local, "colab_runs/run", kind="colab_run", producer="test", route=route, index=index)
    remote_dir = drive / first["id"]
    old_location = (remote_dir / S.LOCATION_FILE).read_bytes()
    copyfile = S.shutil.copyfile

    def fail_mid_copy(source, dest, **kwargs):
        if Path(source).name == S.LOCATION_FILE and Path(dest).parent == remote_dir:
            Path(dest).write_bytes(b"partial")
            raise OSError("disk full")
        return copyfile(source, dest, **kwargs)

    monkeypatch.setattr(S.shutil, "copyfile", fail_mid_copy)
    with pytest.raises(OSError, match="disk full"):
        S.upload(local, "colab_runs/run", kind="colab_run", producer="test", route=route, index=index)

    assert (remote_dir / S.LOCATION_FILE).read_bytes() == old_location
    assert not [p for p in remote_dir.iterdir() if p.name.startswith(".LOCATION.json.writing.")]


@pytest.mark.parametrize("racing_bytes", [None, b"payload", b"different"])
def test_mounted_upload_links_a_complete_temp_file_without_overwriting(tmp_path, monkeypatch, racing_bytes):
    local = tmp_path / "local"
    local.mkdir()
    (local / "product").write_bytes(b"payload")
    drive = tmp_path / "Cygnus"
    target = drive / "colab_runs/run/product"
    index = tmp_path / "index.jsonl"
    options = {"kind": "colab_run", "producer": "test", "route": S.Route("path", str(drive), "test"),
               "index": index}
    link = S.os.link
    published = []

    def publish(part, final):
        assert part.parent == final.parent and part.name.startswith(".uploading.")
        assert not final.exists()
        if final == target:
            assert part.read_bytes() == b"payload"
            if racing_bytes is not None:
                final.write_bytes(racing_bytes)
        published.append(final)
        link(part, final)

    monkeypatch.setattr(S.os, "link", publish)
    if racing_bytes == b"different":
        with pytest.raises(S.StorageError, match="immutable upload refused.*product"):
            S.upload(local, "colab_runs/run", **options)
        assert target.read_bytes() == racing_bytes
        assert not index.exists()
    else:
        S.upload(local, "colab_runs/run", **options)
        assert target.read_bytes() == b"payload"
        assert index.is_file()
    assert target in published
    assert not list(drive.rglob("*.uploading.*"))


def test_interrupted_mounted_upload_removes_partial_temp_file(tmp_path, monkeypatch):
    local = tmp_path / "local"
    local.mkdir()
    (local / "product").write_bytes(b"payload")
    drive = tmp_path / "Cygnus"

    def interrupt_copy(source, temp):
        temp.write_bytes(b"partial")
        raise OSError("copy interrupted")

    monkeypatch.setattr(S.shutil, "copy2", interrupt_copy)
    with pytest.raises(OSError, match="copy interrupted"):
        S.upload(local, "colab_runs/run", kind="colab_run", producer="test",
                 route=S.Route("path", str(drive), "test"), index=tmp_path / "index.jsonl")

    assert not (drive / "colab_runs/run/product").exists()
    assert not list(drive.rglob("*.uploading.*"))


@pytest.mark.parametrize("kind", ["path", "rclone", "gdrive"])
def test_upload_rejects_symlinks_on_every_route(tmp_path, kind):
    local = _tree(tmp_path / "local")
    try:
        (local / "linked.sqlite").symlink_to(local / "ledger.sqlite")
    except OSError:
        pytest.skip("this account cannot create symlinks")
    base = {"path": str(tmp_path / "Cygnus"), "rclone": "gd:Cygnus", "gdrive": "cygnus-id"}[kind]
    route = S.Route(kind, base, "test")
    area, entry_kind = S.default_area_for(kind)
    with pytest.raises(S.StorageError, match="symlink"):
        S.upload(local, f"{area}/run", kind=entry_kind, producer="test", route=route,
                 index=tmp_path / "index.jsonl", run=lambda *a, **kw: pytest.fail("unexpected Drive command"))
    assert not (local / S.MANIFEST_NAME).exists()
    assert not (tmp_path / "Cygnus").exists()


@pytest.mark.parametrize("corrupt_manifest", [False, True])
def test_upload_through_rclone_uses_immutable_copy_hashsum_and_the_parent_listing_for_the_id(tmp_path,
                                                                                           corrupt_manifest):
    local = _tree(tmp_path / "l")
    remote: dict[str, bytes] = {}
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[1])
        if cmd[1] == "copy":
            assert "--immutable" in cmd and cmd[3] == "gd:Cygnus/batches/x"
            for f in Path(cmd[2]).rglob("*"):
                if f.is_file():
                    remote[f.relative_to(cmd[2]).as_posix()] = f.read_bytes()
            return _cp()
        if cmd[1] == "hashsum":
            if corrupt_manifest:
                remote[S.MANIFEST_NAME] = b"damaged manifest"
            return _cp(out="".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in remote.items()))
        if cmd[1] == "lsjson":
            assert cmd[2] == "gd:Cygnus/batches"
            return _cp(out=json.dumps([{"Name": "x", "ID": "FOLDER123", "IsDir": True}]))
        if cmd[1] == "copyto":
            return _cp()
        pytest.fail(f"unexpected rclone call {cmd}")

    options = {"kind": "batch", "producer": "t", "route": S.Route("rclone", "gd:Cygnus", "t"),
               "run": run, "index": tmp_path / "i.jsonl"}
    if corrupt_manifest:
        with pytest.raises(S.StorageError, match="not read back identically.*MANIFEST.sha256"):
            S.upload(local, "batches/x", **options)
        assert calls == ["copy", "hashsum"]
        assert not options["index"].exists()
        return

    e = S.upload(local, "batches/x", **options)
    assert e["drive_folder_id"] == "FOLDER123"
    assert e["links"]["folder"] == "https://drive.google.com/drive/folders/FOLDER123"
    assert calls == ["copy", "hashsum", "lsjson", "copyto"]


def test_remote_hashes_falls_back_to_download_when_sha256_unsupported():
    seen_cmds = []

    def run(cmd, **kw):
        seen_cmds.append(cmd)
        if "--download" not in cmd:
            return _cp(rc=1, err="Failed to hashsum: hash type not supported")
        return _cp(out=f"{'a' * 64}  MANIFEST.sha256\n")

    hashes = S.remote_hashes(S.Route("rclone", "cygnus:", "rclone"), "handbacks/b1", run=run)
    assert hashes == {"MANIFEST.sha256": "a" * 64}
    assert seen_cmds == [
        ["rclone", "hashsum", "sha256", "cygnus:/handbacks/b1"],
        ["rclone", "hashsum", "sha256", "--download", "cygnus:/handbacks/b1"],
    ]


def test_each_area_has_one_writer_kind_so_no_duplicate_folders_appear(tmp_path):
    local = _tree(tmp_path / "l")
    with pytest.raises(S.StorageError, match="only through a path route"):
        S.upload(local, "colab_runs/x", kind="colab_run", producer="t", route=S.Route("rclone", "gd:Cygnus", "t"),
                 run=lambda *a, **k: pytest.fail("nothing may be copied"), index=tmp_path / "i.jsonl")
    with pytest.raises(S.StorageError, match="only through a rclone route"):
        S.upload(local, "batches/x", kind="batch", producer="t", route=S.Route("path", str(tmp_path), "t"),
                 index=tmp_path / "i.jsonl")
    with pytest.raises(S.StorageError, match="unknown area"):
        S.upload(local, "misc/x", kind="other", producer="t", route=S.Route("path", str(tmp_path), "t"),
                 index=tmp_path / "i.jsonl")


def test_upsert_merges_visibility_from_different_harnesses(tmp_path):
    index = tmp_path / "i.jsonl"
    e = S.make_entry("colab_runs/b", kind="colab_run", writer="Colab drive.mount", producer="nb")
    e["visible_via"] = {"Colab drive.mount": {"state": "visible", "utc": "t0"}}
    S.upsert(e, index)
    S.record_visibility("colab_runs/b", "rclone remote gdrive:", False, index)
    again = S.make_entry("colab_runs/b", kind="colab_run", writer="Colab drive.mount", producer="nb", files=11)
    got = S.upsert(again, index)
    assert got["files"] == 11
    assert set(got["visible_via"]) == {"Colab drive.mount", "rclone remote gdrive:"}
    assert got["visible_via"]["rclone remote gdrive:"]["state"] == "not_visible"


def test_entries_refuse_machine_paths_and_foreign_links():
    with pytest.raises(S.StorageError, match="scratch-relative"):
        S.make_entry("batches/x", kind="batch", writer="w", producer="p", local_copy="D:/somewhere/x")
    e = S.make_entry("batches/x", kind="batch", writer="w", producer="p")
    e["links"]["folder"] = "https://example.com/x"
    with pytest.raises(S.StorageError, match="unexpected link"):
        S.validate(e)
    with pytest.raises(S.StorageError, match="kind"):
        S.make_entry("batches/x", kind="nope", writer="w", producer="p")


def test_the_committed_index_is_valid_and_carries_no_machine_paths():
    entries = S.read_index(S.INDEX)
    assert entries, "storage/locations.jsonl should list at least the known locations"
    for e in entries:
        S.validate(e)
        blob = json.dumps(e)
        assert ":\\\\" not in blob and "/Users/" not in blob and "AO_Artifacts" not in blob, e["id"]
        assert e["links"]["search"].startswith("https://drive.google.com/drive/search?q=")


def test_gdrive_auto_detection_follows_rclone_and_filters_the_exact_folder(tmp_path):
    drive = FakeDrive()
    drive.search += [
        {"id": "trashed", "name": "Cygnus", "mimeType": S.FOLDER_MIME, "trashed": True},
        {"id": "wrong-type", "name": "Cygnus", "mimeType": "application/octet-stream"},
        {"id": "wrong-name", "name": "cygnus", "mimeType": S.FOLDER_MIME},
    ]
    route = S.resolve_route(env={}, run=drive.run, colab_mydrive=tmp_path)
    assert route == S.Route("gdrive", "cygnus-id", "gdrive auto-detect")
    assert route.label == "gdrive CLI"
    assert [cmd[:3] for cmd in drive.calls] == [
        ["rclone", "listremotes", "--long"], ["rclone", "lsf", "test:Cygnus"],
        ["gdrive", "auth", "status"], ["gdrive", "readonly", "search"],
    ]
    drive.calls.clear()
    drive.logged_in = False
    assert S.resolve_route(env={}, run=drive.run, colab_mydrive=tmp_path) is None
    assert drive.calls[-1] == ["gdrive", "auth", "status"]

    def stderr_auth_run(cmd, **kw):
        if cmd[:3] == ["gdrive", "auth", "status"]:
            return _cp(out="", err="Authentication Status: Logged in\n")
        return drive.run(cmd, **kw)

    assert S.resolve_route(env={}, run=stderr_auth_run, colab_mydrive=tmp_path) == S.Route(
        "gdrive", "cygnus-id", "gdrive auto-detect")


def test_gdrive_explicit_id_and_name_and_ambiguous_or_missing_folders(tmp_path):
    drive = FakeDrive()
    assert S.resolve_route(env={"CYGNUS_DRIVE": "gdrive-cli:custom-id"}, run=drive.run) == (
        S.Route("gdrive", "custom-id", "CYGNUS_DRIVE"))
    assert drive.calls == []
    assert S.resolve_route(env={"CYGNUS_DRIVE": "gdrive-cli:Cygnus"}, run=drive.run).base == "cygnus-id"
    drive.search.append({"id": "other-cygnus-id", "name": "Cygnus", "mimeType": S.FOLDER_MIME})
    with pytest.raises(S.StorageError, match="multiple Cygnus folders visible via gdrive CLI"):
        S.resolve_route(env={}, run=drive.run, colab_mydrive=tmp_path)
    with pytest.raises(S.StorageError, match="multiple Cygnus folders"):
        S.resolve_route(env={"CYGNUS_DRIVE": "gdrive-cli:Cygnus"}, run=drive.run)
    drive.search.clear()
    assert S.resolve_route(env={}, run=drive.run, colab_mydrive=tmp_path) is None
    with pytest.raises(S.StorageError, match="no Cygnus folder"):
        S.resolve_route(env={"CYGNUS_DRIVE": "gdrive-cli:Cygnus"}, run=drive.run)


@pytest.mark.parametrize("kind,area", [
    ("path", ("colab_runs", "colab_run")),
    ("rclone", ("handbacks", "handback")),
    ("gdrive", ("cloud_runs", "cloud_run")),
])
def test_default_writer_areas(kind, area):
    assert S.default_area_for(kind) == area


def test_gdrive_upload_verifies_read_back_skips_identical_files_and_updates_location(tmp_path, monkeypatch):
    drive = FakeDrive()
    local = _tree(tmp_path / "local")
    (local / "empty").mkdir()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    index = tmp_path / "locations.jsonl"
    options = {"kind": "cloud_run", "producer": "test", "route": drive.route, "run": drive.run, "index": index}
    entry = S.upload(local, "cloud_runs/run", **options)
    assert entry["files"] == 3 and entry["writer"] == "gdrive CLI"
    assert S.visible(drive.route, "cloud_runs/run", run=drive.run)
    assert not S.visible(drive.route, "cloud_runs/missing", run=drive.run)
    assert S.folder_id(drive.route, "cloud_runs/run", run=drive.run) == entry["drive_folder_id"]
    assert S.folder_id(drive.route, "cloud_runs/run/empty", run=drive.run)
    assert S.read_index(index) == [entry]
    assert json.loads(S.read_bytes(drive.route, "cloud_runs/run/LOCATION.json", run=drive.run)) == entry
    listing = S.list_children(drive.route, "Cygnus/cloud_runs/run/batch/logs", run=drive.run)
    log = local / "batch/logs/a.log"
    assert listing == [{"Name": "a.log", "IsDir": False, "ID": listing[0]["ID"],
                        "Size": log.stat().st_size, "Sha256": hashlib.sha256(log.read_bytes()).hexdigest()}]
    assert ["gdrive", "readonly", "download", listing[0]["ID"]] not in [cmd[:4] for cmd in drive.calls]

    drive.calls.clear()
    again = S.upload(local, "cloud_runs/run", notes="second upload", **options)
    assert again["drive_folder_id"] == entry["drive_folder_id"]
    assert [cmd[2] for cmd in drive.calls if cmd[1] == "mutate"] == ["update"]

    drive.contents[listing[0]["ID"]] = b"altered"
    drive.rows[listing[0]["ID"]]["sha256Checksum"] = "?"
    drive.calls.clear()
    with pytest.raises(S.StorageError, match="immutable upload refused"):
        S.upload(local, "cloud_runs/run", **options)
    assert all(cmd[1] != "mutate" for cmd in drive.calls)
    assert S.read_index(index) == [again]


@pytest.mark.parametrize("damaged", ["ledger.sqlite", S.MANIFEST_NAME])
def test_gdrive_upload_rejects_failed_readback_before_recording_location(tmp_path, monkeypatch, damaged):
    drive = FakeDrive()
    drive.corrupt_uploads.add(damaged)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    local = _tree(tmp_path / "local")
    index = tmp_path / "locations.jsonl"
    with pytest.raises(S.StorageError, match="not read back identically"):
        S.upload(local, "cloud_runs/run", kind="cloud_run", producer="test", route=drive.route,
                 run=drive.run, index=index)
    assert not index.exists()
    assert not (local / S.LOCATION_FILE).exists()


def test_gdrive_refuses_duplicate_children_and_shortcuts(tmp_path):
    drive = FakeDrive()
    folder = drive.add(drive.route.base, "colab_runs")
    shortcut = drive.add(folder, "outside", b"")
    drive.rows[shortcut].update(mimeType=S.SHORTCUT_MIME, shortcutDetails={"targetId": "outside-cygnus"})
    with pytest.raises(S.StorageError, match="expected a Drive file"):
        S.read_bytes(drive.route, "colab_runs/outside", run=drive.run)
    drive.add(folder, "duplicates", b"one")
    drive.add(folder, "duplicates", b"two")
    with pytest.raises(S.StorageError, match="duplicate gdrive CLI child name"):
        S.list_children(drive.route, "colab_runs", run=drive.run)
    assert all(cmd[2] == "ls" for cmd in drive.calls)


@pytest.mark.parametrize("kind", ["path", "gdrive"])
def test_pull_resumes_and_leaves_destination_intact_on_checksum_failure(tmp_path, kind):
    drive = FakeDrive()
    names = {"good.bin": b"first", "nested/new.bin": b"second"}
    folder = drive.add(drive.route.base, "export")
    nested = drive.add(folder, "nested")
    drive.add(folder, "good.bin", names["good.bin"])
    product_id = drive.add(nested, "new.bin", b"damaged")
    remote = tmp_path / "Cygnus"
    source = remote / "export"
    (source / "nested").mkdir(parents=True)
    (source / "good.bin").write_bytes(names["good.bin"])
    (source / "nested/new.bin").write_bytes(b"damaged")
    write_manifest(source / S.MANIFEST_NAME,
                   {name: hashlib.sha256(data).hexdigest() for name, data in names.items()})
    drive.add(folder, S.MANIFEST_NAME, (source / S.MANIFEST_NAME).read_bytes())
    route = drive.route if kind == "gdrive" else S.Route("path", str(remote), "test")
    dest = tmp_path / "pull"
    (dest / "nested").mkdir(parents=True)
    verified = dest / "good.bin"
    verified.write_bytes(names["good.bin"])
    mtime = verified.stat().st_mtime_ns
    target = dest / "nested/new.bin"
    target.write_bytes(b"previous")

    with pytest.raises(S.StorageError, match="checksum mismatch for nested/new.bin"):
        S.pull("Cygnus/export/", dest, route=route, run=drive.run, workers=50)
    assert target.read_bytes() == b"previous"
    assert not list(dest.rglob("*.part.*"))

    drive.contents[product_id] = names["nested/new.bin"]
    (source / "nested/new.bin").write_bytes(names["nested/new.bin"])
    result = S.pull("export", dest, route=route, run=drive.run, workers=0)
    assert result == {"id": "export", "dest": str(dest), "route": route.label, "files": 2,
                      "pulled": ["nested/new.bin"], "skipped_verified": ["good.bin"],
                      "manifest_sha256": hashlib.sha256((source / S.MANIFEST_NAME).read_bytes()).hexdigest()}
    assert verified.stat().st_mtime_ns == mtime
    assert target.read_bytes() == names["nested/new.bin"]
    assert S.pull("export", dest, route=route, run=drive.run)["pulled"] == []


@pytest.mark.parametrize("name", ["../outside", "/absolute", "sub/../outside", "sub\\outside", "a\nb", "C:/x"])
def test_pull_rejects_unsafe_selection_and_manifest_names(tmp_path, name):
    source = tmp_path / "Cygnus/run"
    source.mkdir(parents=True)
    route = S.Route("path", str(source.parent), "test")
    dest = tmp_path / "dest"
    with pytest.raises(S.StorageError, match="unsafe relative path"):
        S.pull("run", dest, files=[name], route=route)
    if "\n" not in name:
        write_manifest(source / S.MANIFEST_NAME, {name: "0" * 64})
        with pytest.raises(S.StorageError, match="unsafe relative path"):
            S.pull("run", dest, route=route)
    assert not dest.exists()


def test_pull_can_use_a_selection_or_explicitly_allow_a_missing_manifest(tmp_path):
    source = tmp_path / "Cygnus/run"
    source.mkdir(parents=True)
    (source / "product").write_bytes(b"raw")
    route = S.Route("path", str(source.parent), "test")
    dest = tmp_path / "dest"
    with pytest.raises(S.StorageError, match="MANIFEST.sha256"):
        S.pull("run", dest, route=route)
    assert S.pull("run", dest, files=["product"], verify=False, route=route)["manifest_sha256"] is None
    assert S.pull("run", dest, verify=False, route=route)["pulled"] == ["product"]


def test_verified_pull_requires_a_manifest_even_for_selected_files(tmp_path):
    mount = tmp_path / "Cygnus"
    source = mount / "handbacks/no-manifest"
    source.mkdir(parents=True)
    (source / "REPORT.md").write_text("report")
    route = S.Route("path", str(mount), "test")
    dest = tmp_path / "dest"
    with pytest.raises(S.StorageError, match="MANIFEST.sha256"):
        S.pull("handbacks/no-manifest", dest, files=["REPORT.md"], verify=True, route=route)
    assert not dest.exists()


def test_mounted_reads_and_pulls_refuse_symlink_escape(tmp_path):
    source = tmp_path / "Cygnus/run"
    source.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_bytes(b"private")
    try:
        (source / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create directory symlinks")
    route = S.Route("path", str(source.parent), "test")
    with pytest.raises(S.StorageError, match="path leaves"):
        S.read_bytes(route, "run/linked/secret")
    data = b"archive data"
    (source / "secret").write_bytes(data)
    write_manifest(source / S.MANIFEST_NAME, {"secret": hashlib.sha256(data).hexdigest()})
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "secret").symlink_to(outside / "secret")
    with pytest.raises(S.StorageError, match="path leaves"):
        S.pull("run", dest, files=["secret"], route=route)
    assert (outside / "secret").read_bytes() == b"private"


def test_storage_ls_and_pull_cli_use_the_configured_mount(tmp_path, monkeypatch, capsys):
    source = tmp_path / "Cygnus/run"
    source.mkdir(parents=True)
    (source / "product").write_bytes(b"data")
    monkeypatch.setenv("CYGNUS_DRIVE", str(source.parent))
    assert S.main(["ls", "Cygnus/"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"Name": "run", "IsDir": True, "ID": None}]
    dest = tmp_path / "dest"
    assert S.main(["pull", "run", str(dest), "--file", "product", "--no-verify", "--workers", "2"]) == 0
    assert json.loads(capsys.readouterr().out)["pulled"] == ["product"]
    assert (dest / "product").read_bytes() == b"data"


def test_rclone_listing_normalizes_metadata_and_cat_keeps_binary_bytes():
    route = S.Route("rclone", "work:Cygnus", "test")

    def run(cmd, **kwargs):
        if cmd[1] == "lsjson":
            assert cmd[2:] == ["work:Cygnus", "--max-depth", "1"]
            return _cp(out=json.dumps([{"Name": "raw", "IsDir": False, "ID": "drive-id", "Size": 2,
                                        "Hashes": {"SHA-256": "A" * 64}}]))
        assert cmd[1:] == ["cat", "work:Cygnus/raw"]
        assert kwargs["text"] is False
        return _cp(out=b"\x00\xff")

    assert S.list_children(route, run=run) == [
        {"Name": "raw", "IsDir": False, "ID": "drive-id", "Size": 2, "Sha256": "a" * 64},
    ]
    assert S.read_bytes(route, "raw", run=run) == b"\x00\xff"


@pytest.mark.parametrize("count", [2, 51])
def test_rclone_pull_reads_bytes_and_bounds_listing_for_small_selections(tmp_path, count):
    products = {f"product-{i:02d}": bytes([i, 255]) for i in range(count)}
    manifest = b"".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
                        for name, data in products.items())
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd[1])
        if cmd[1] == "cat":
            assert kwargs["text"] is False
            assert cmd[2] == "work:Cygnus/export/MANIFEST.sha256"
            return _cp(out=manifest)
        assert cmd[1:3] == ["copy", "work:Cygnus/export"]
        assert cmd[cmd.index("--transfers") + 1] == cmd[cmd.index("--checkers") + 1] == "8"
        assert ("--no-traverse" in cmd) is (count <= 50)
        names = Path(cmd[cmd.index("--files-from-raw") + 1]).read_text().splitlines()
        assert names == list(products)
        stage = Path(cmd[3])
        stage.mkdir()
        for name in names:
            (stage / name).write_bytes(products[name])
        return _cp()

    route = S.Route("rclone", "work:Cygnus", "test")
    dest = tmp_path / "dest"
    assert S.pull("export", dest, route=route, run=run)["pulled"] == list(products)
    assert S.pull("export", dest, route=route, run=run)["skipped_verified"] == list(products)
    assert calls == ["cat", "copy", "cat"]
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == products
