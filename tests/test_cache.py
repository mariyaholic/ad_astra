"""Exercise the product cache and its Drive snapshots offline."""

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from test_storage import FakeDrive

from cygnus import cache, storage


def test_cache_root_uses_override_or_product_scratch(tmp_path, monkeypatch):
    override = tmp_path / "alternate"
    assert cache.cache_root({"CYGNUS_CACHE": str(override)}) == override
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    assert cache.cache_root({}) == tmp_path / "scratch/product_cache"


def test_lookup_and_materialize_verify_isolated_bytes(tmp_path):
    root = tmp_path / "cache"
    source = tmp_path / "source.fits"
    source.write_bytes(b"example data")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    request = {"url": "https://archive.example/signed?token=secret", "expected_sha256": digest.upper(),
               "root": root}
    assert cache.lookup("mast", "example", **request) is None
    meta = cache.store(source, "mast", "example", **request)
    blob = root / f"{meta['key']}.blob"
    sidecar = root / f"{meta['key']}.meta.json"
    assert "secret" not in sidecar.read_text()
    assert meta["sha256"] == digest and meta["bytes"] == 12
    assert meta["key"] == cache.cache_key("mast", "example", request["url"], digest)
    assert cache.lookup("mast", "example", **request, expected_bytes=12) == meta
    assert cache.lookup("mast", "example", url="https://other.example", root=root) is None
    assert cache.lookup("other-archive", "example", **request) is None
    assert cache.lookup("mast", "other-product", **request) is None

    dest = tmp_path / "science/product.fits"
    assert cache.materialize(dest, "mast", "example", **request, max_bytes=11) is None
    assert not dest.exists()
    assert cache.materialize(dest, "mast", "example", **request, max_bytes=12) == {**meta, "cache_hit": True}
    assert not dest.samefile(blob)
    dest.write_bytes(b"modified")
    source.write_bytes(b"replaced upstream")
    assert blob.read_bytes() == b"example data"
    assert cache.lookup("mast", "example", **request) == meta


def test_materialize_leaves_oversized_blob_mtime_alone(tmp_path):
    root = tmp_path / "cache"
    source = tmp_path / "product"
    source.write_bytes(b"x" * 2048)
    meta = cache.store(source, "mast", "large", root=root)
    blob = root / f"{meta['key']}.blob"
    os.utime(blob, (1, 1))
    last_used = blob.stat().st_mtime_ns

    dest = tmp_path / "materialized"
    assert cache.materialize(dest, "mast", "large", root=root, max_bytes=512) is None
    assert cache.lookup("mast", "large", root=root, max_bytes=512) is None
    assert blob.stat().st_mtime_ns == last_used
    assert not dest.exists()


def test_materialize_treats_a_locked_blob_as_a_miss(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    source = tmp_path / "product"
    source.write_bytes(b"product")
    cache.store(source, "mast", "locked", root=root)

    def locked(*args):
        raise PermissionError("blob locked")

    monkeypatch.setattr(cache, "_copy_atomic", locked)
    dest = tmp_path / "materialized"
    assert cache.materialize(dest, "mast", "locked", root=root) is None
    assert not dest.exists()


@pytest.mark.parametrize("damage", ["blob", "blob-missing", "sidecar", "sidecar-missing", "expected-bytes"])
def test_lookup_discards_corrupt_or_mismatched_pairs(tmp_path, damage):
    root = tmp_path / "cache"
    source = tmp_path / "product.fits"
    source.write_bytes(b"good")
    meta = cache.store(source, "mast", "product", root=root)
    blob = root / f"{meta['key']}.blob"
    sidecar = root / f"{meta['key']}.meta.json"
    options = {}
    if damage == "blob":
        blob.write_bytes(b"evil")
    elif damage == "blob-missing":
        blob.unlink()
    elif damage == "sidecar":
        sidecar.write_text('{"bytes": 4}')
    elif damage == "sidecar-missing":
        sidecar.unlink()
    else:
        options["expected_bytes"] = 5
    assert cache.lookup("mast", "product", root=root, **options) is None
    assert not blob.exists() and not sidecar.exists()


def test_store_refuses_bad_expected_hash_without_replacing_existing_entry(tmp_path):
    root = tmp_path / "cache"
    source = tmp_path / "product"
    source.write_bytes(b"correct")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    old = cache.store(source, "archive", "product", expected_sha256=digest, root=root)
    source.write_bytes(b"incorrect")
    with pytest.raises(ValueError, match="checksum mismatch"):
        cache.store(source, "archive", "product", expected_sha256=digest, root=root)
    with pytest.raises(ValueError, match="checksum mismatch"):
        cache.store(source, "archive", "new-product", expected_sha256=digest, root=root)
    assert cache.stats(root)["entries"] == 1
    assert cache.lookup("archive", "product", expected_sha256=digest, root=root) == old
    assert not list(root.glob(".store-*"))


def test_prune_uses_blob_mtime_and_lookup_refreshes_it(tmp_path):
    root = tmp_path / "cache"
    source = tmp_path / "product"
    source.write_bytes(b"1234")
    older = cache.store(source, "archive", "one", root=root)
    newer = cache.store(source, "archive", "two", root=root)
    os.utime(root / f"{older['key']}.blob", (1, 1))
    os.utime(root / f"{newer['key']}.blob", (2, 2))
    assert cache.stats(root) == {"root": str(root), "entries": 2, "bytes": 8}
    assert cache.lookup("archive", "one", root=root) == older
    assert cache.prune(4, root) == {"removed": [newer["key"]], "removed_bytes": 4, "remaining_bytes": 4}
    assert cache.lookup("archive", "two", root=root) is None
    assert cache.lookup("archive", "one", root=root) == older
    assert cache.stats(root)["bytes"] == 4


def test_prune_removes_orphan_receipts_and_stale_temporary_paths(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    orphan = root / f"{'a' * 64}.meta.json"
    orphan.write_text("{}")
    stale_store = root / ".store-dead"
    stale_store.mkdir()
    (stale_store / "incomplete").write_bytes(b"partial data")
    stale = [stale_store]
    for name in (".cache-x.part", ".hydrate-dead", ".sync-dead"):
        path = root / name
        path.touch()
        stale.append(path)
    for path in stale:
        os.utime(path, (1, 1))
    fresh = root / ".store-fresh"
    fresh.mkdir()

    cache.prune(0, root)

    assert not orphan.exists()
    assert all(not path.exists() for path in stale)
    assert fresh.is_dir()


def test_prune_keeps_stale_staging_paths_owned_by_a_live_process(tmp_path):
    with subprocess.Popen([sys.executable, "-c", "pass"]) as process:
        dead_pid = process.pid
    live_pid = os.getpid()
    live = [tmp_path / f".{kind}-pid{live_pid}-active" for kind in ("store", "hydrate", "sync")]
    live_part = tmp_path / f".cache-pid{live_pid}-active.part"
    dead = tmp_path / f".store-pid{dead_pid}-stale"
    unowned = tmp_path / ".store-legacy"
    for path in [*live, dead, unowned]:
        path.mkdir()
    live_part.touch()
    for path in [*live, live_part, dead, unowned]:
        os.utime(path, (1, 1))

    cache.prune(0, tmp_path, stale_age_s=0)

    assert all(path.is_dir() for path in live)
    assert live_part.is_file()
    assert not dead.exists() and not unowned.exists()


def test_concurrent_stores_keep_blob_and_sidecar_in_agreement(tmp_path):
    root = tmp_path / "cache"
    paths = [tmp_path / f"source-{i}" for i in range(4)]
    for i, path in enumerate(paths):
        path.write_bytes(bytes([i]) * (i + 1))
    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        stores = list(pool.map(partial(cache.store, archive="a", product_id="p", root=root), paths))
    assert cache.lookup("a", "p", root=root) in stores
    assert cache.stats(root)["entries"] == 1


@pytest.mark.parametrize("kind", ["path", "gdrive"])
def test_cache_snapshot_round_trip(tmp_path, monkeypatch, kind):
    root = tmp_path / "scratch/cache"
    restored = tmp_path / "restored"
    source = tmp_path / "product"
    source.write_bytes(b"archival product")
    meta = cache.store(source, "mast", "product", url="https://archive.example/product", root=root)
    ignored = cache.store(source, "mast", "corrupt", root=root)
    (root / f"{ignored['key']}.blob").write_bytes(b"changed")
    (root / "unrelated.txt").write_bytes(b"local scratch")
    mount = tmp_path / "Cygnus"
    mount.mkdir()
    drive = FakeDrive()
    route = drive.route if kind == "gdrive" else storage.Route("path", str(mount), "test")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    index = tmp_path / "locations.jsonl"

    entry = cache.sync_to_drive(route=route, root=root, index=index, run=drive.run)
    area, entry_kind = storage.default_area_for(kind)
    assert entry["id"].startswith(f"{area}/product-cache/snapshot-")
    assert entry["state"] == "uploaded" and entry["snapshot"] == entry["id"]
    assert entry["kind"] == entry_kind and entry["files"] == 2
    assert entry["local_copy"] is None
    drive.calls.clear()
    second = cache.sync_to_drive(route=route, root=root, index=index, run=drive.run)
    assert second["state"] == "unchanged" and second["snapshot"] == entry["id"]
    assert not any(cmd[1] == "mutate" for cmd in drive.calls)
    result = cache.hydrate_from_drive(entry["id"], route=route, root=restored, run=drive.run, workers=2)
    assert result["entries"] == 1 and result["files"] == 2
    assert result["manifest_sha256"] == entry["manifest_sha256"]
    assert cache.lookup("mast", "product", url="https://archive.example/product", root=restored) == meta
    assert cache.lookup("mast", "corrupt", root=restored) is None
    assert not (restored / "unrelated.txt").exists()
    assert storage.read_index(index)[0]["id"] == entry["id"]


def test_hydrate_prefers_the_newest_verified_child_to_a_legacy_base_snapshot(tmp_path):
    drive = FakeDrive()
    root = tmp_path / "cache"
    source = tmp_path / "product"
    base = "cloud_runs/shared-cache"
    index = tmp_path / "locations.jsonl"
    options = {"route": drive.route, "root": root, "index": index, "run": drive.run}
    source.write_bytes(b"product A")
    first = cache.store(source, "mast", "A", root=root)
    older = cache.sync_to_drive(base, **options)
    source.write_bytes(b"product B")
    second = cache.store(source, "mast", "B", root=root)
    newer = cache.sync_to_drive(base, **options)

    assert older["state"] == newer["state"] == "uploaded"
    assert older["snapshot"] != newer["snapshot"]
    assert all(entry["snapshot"].startswith(f"{base}/snapshot-") for entry in (older, newer))
    assert {entry["id"] for entry in storage.read_index(index)} == {older["id"], newer["id"]}

    area = storage.folder_id(drive.route, base, run=drive.run)
    for row in storage.list_children(drive.route, older["id"], run=drive.run):
        if row["Name"] != storage.LOCATION_FILE:
            drive.add(area, row["Name"], drive.contents[row["ID"]])
    broken = drive.add(area, "snapshot-broken")
    drive.add(broken, storage.LOCATION_FILE, b'{"created_utc":"2099-01-01T00:00:00Z"}')
    restored = tmp_path / "restored"
    result = cache.hydrate_from_drive(base, route=drive.route, root=restored, run=drive.run)

    assert result["id"] == newer["snapshot"] and result["entries"] == 2
    assert cache.lookup("mast", "A", root=restored) == first
    assert cache.lookup("mast", "B", root=restored) == second


@pytest.mark.parametrize("missing", ["index", "location", "corrupt_location"])
def test_sync_repairs_an_existing_snapshots_registration(tmp_path, monkeypatch, missing):
    mount = tmp_path / "Cygnus"
    root = tmp_path / "cache"
    source = tmp_path / "product"
    source.write_bytes(b"archival product")
    cache.store(source, "mast", "A", root=root)
    index = tmp_path / "locations.jsonl"
    monkeypatch.setattr(storage, "INDEX", index)
    route = storage.Route("path", str(mount), "test")
    entry = cache.sync_to_drive(route=route, root=root)
    location = mount / entry["id"] / storage.LOCATION_FILE
    if missing == "index":
        index.unlink()
    elif missing == "location":
        location.unlink()
    else:
        location.write_text("{bad json", encoding="utf-8")

    repaired = cache.sync_to_drive(route=route, root=root)

    assert repaired["state"] == "uploaded" and repaired["snapshot"] == entry["snapshot"]
    assert json.loads(location.read_text())["manifest_sha256"] == entry["manifest_sha256"]
    assert [row["id"] for row in storage.read_index(index)] == [entry["id"]]
    assert cache.sync_to_drive(route=route, root=root)["state"] == "unchanged"


def test_hydrate_rejects_invalid_pairs_even_when_transport_matches_manifest(tmp_path):
    source = tmp_path / "source.fits"
    source.write_bytes(b"original")
    mount = tmp_path / "Cygnus"
    snapshot = mount / "colab_runs/cache"
    meta = cache.store(source, "archive", "product", root=snapshot)
    sidecar = snapshot / f"{meta['key']}.meta.json"
    sidecar.write_text(json.dumps({**meta, "bytes": 1}))
    names = [f"{meta['key']}.blob", sidecar.name]
    manifest = {name: hashlib.sha256((snapshot / name).read_bytes()).hexdigest() for name in names}
    (snapshot / storage.MANIFEST_NAME).write_text(
        "".join(f"{digest}  {name}\n" for name, digest in manifest.items()))
    root = tmp_path / "restore"
    old = cache.store(source, "archive", "old-product", root=root)
    with pytest.raises(storage.StorageError, match="invalid product cache snapshot"):
        cache.hydrate_from_drive("colab_runs/cache", root=root, route=storage.Route("path", str(mount), "test"))
    assert cache.lookup("archive", "old-product", root=root) == old
    assert cache.stats(root)["entries"] == 1


def test_cache_cli_stats_and_prune(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CYGNUS_CACHE", str(tmp_path / "cache"))
    assert cache.main(["stats"]) == 0
    assert json.loads(capsys.readouterr().out)["entries"] == 0
    assert cache.main(["prune", "--max-mb", "0.25"]) == 0
    assert json.loads(capsys.readouterr().out)["remaining_bytes"] == 0
