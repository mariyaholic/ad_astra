"""Triage completed T2 handbacks with bounded, event-specific archive follow-up."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock
from urllib.parse import quote
from urllib.request import urlopen

from . import (spoc_index, t3_packets, triage_background, triage_closure, triage_ephemeris, triage_external,
               triage_forensics, triage_gaia_dr4, triage_gates, triage_revet, triage_sg1, triage_tesscut)
from .coordinates import sep_arcsec
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc
from .throttle import file_lock

EXOFOP_TOI_CSV = "https://exofop.ipac.caltech.edu/tess/json/tois.csv"
MAX_LC_BYTES = 16 * 1024**2
MAX_PRF_BYTES = t3_packets.MAX_PRF_BYTES
MAX_CSV_BYTES = 32 * 1024**2
LEDGER_SCHEMA = "cygnus.t2_triage_ledger/1"
PROGRESS_SCHEMA = "cygnus.t2_triage_progress/1"
STAGE_FILES = ("sky_record.json", "vetting/vetting.json", "event_null.json", "period_aliases.json")
BUCKETS = ("T3_PRIORITY_1", "TOP_INCONCLUSIVE", "KNOWN_OR_SECONDARY", "ARTIFACT_OR_WEAK")
CHECKS = {
    "gap": "Gap-edge and SAP/PDCSAP consistency",
    "background": "Background / centroid / pointing",
    "common_mode": "Common mode (same camera/CCD)",
    "variability": "Sinusoidal variability (Lomb-Scargle)",
    "secondary": "Secondary eclipse (circular aliases)",
    "siblings": "Sibling TOI ephemerides",
    "red_noise": "Red-noise significance",
    "detrending": "Detrending alternatives",
    "crowding": "Gaia neighbours able to mimic the depth",
}
_STATES = {"passed", "failed", "inconclusive", "not_tested"}
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_LC_ID = re.compile(r"tess[0-9]{13}-s([0-9]{4})-([0-9]{16})-[0-9]{4}-s_lc\.fits")
_HLSP_LC = {
    "QLP": re.compile(r"hlsp_qlp_tess_ffi_s(?P<sector>\d{4})-(?P<tic>\d{16})_tess_v(?P<version>\d+)_llc\.fits"),
    "TESS-SPOC": re.compile(r"hlsp_tess-spoc_tess_phot_(?P<tic>\d{16})-s(?P<sector>\d{4})_tess_v(?P<version>\d+)_lc\.fits"),
}
_TASOC_LC = re.compile(r"hlsp_tasoc_tess_(?P<kind>ffi|tpf)_tic(?P<tic>\d{11})-s(?P<sector>\d{4})-cam(?P<cam>[1-4])-ccd(?P<ccd>[1-4])-c(?P<cadence>0120|1800)_tess_v(?P<version>\d+)_cbv-lc\.fits")
_SECTOR = re.compile(r"(?:^|-)s([0-9]{1,4})(?:-|$)")
_NON_TESS_MISSION_PRODUCT = re.compile(
    r"^(?:mast__)?(?:ktwo\d+-c\d+|kplr\d+)[A-Za-z0-9_.-]*\.fits$",
    re.IGNORECASE,
)
_REJECTED_TOI = {"FP", "FA", "APC"}


@dataclass(frozen=True)
class Options:
    run_prf: bool = True
    exhaustive: bool = False
    max_held_out_sectors: int = 4
    top_inconclusive: int = 4
    purge_scratch: bool = True
    use_hlsp: bool = True
    revet_discovery: bool = True
    use_tesscut: bool = True
    use_external_archives: bool = True
    rederive_gates: bool = True
    use_gaia_dr4: bool = True
    # Suspected eclipsing-binary rule (see SuspectedEBRule).
    eb_max_period_days: float = 4.0
    eb_min_depth_ppm: float = 1000.0
    eb_max_half_phase_offset: float = 0.05
    # Background guard on discovery dips (see triage_background.BackgroundGuardRule).
    bkg_implied_fail_fraction: float = triage_background.DEFAULT_BACKGROUND_RULE.implied_fail_fraction
    bkg_implied_inconclusive_fraction: float = triage_background.DEFAULT_BACKGROUND_RULE.implied_inconclusive_fraction
    moving_object_lookup: bool = True
    moving_object_radius_arcsec: float = triage_background.DEFAULT_BACKGROUND_RULE.moving_object_radius_arcsec

    @property
    def eb_rule(self) -> "SuspectedEBRule":
        return SuspectedEBRule(self.eb_max_period_days, self.eb_min_depth_ppm, self.eb_max_half_phase_offset)

    @property
    def background_rule(self) -> triage_background.BackgroundGuardRule:
        """The SkyBoT lookup is an external archive, so it is off when external archives are."""
        return triage_background.BackgroundGuardRule(
            implied_fail_fraction=self.bkg_implied_fail_fraction,
            implied_inconclusive_fraction=self.bkg_implied_inconclusive_fraction,
            moving_object_lookup=self.moving_object_lookup and self.use_external_archives,
            moving_object_radius_arcsec=self.moving_object_radius_arcsec)


@dataclass(frozen=True)
class SuspectedEBRule:
    """Flag a host TOI as a suspected eclipsing binary from a deep dip near its phase 0.5.

    A dip fires the rule when the host TOI's period is below ``max_period_days``,
    the dip depth is at least ``min_depth_ppm``, the dip lies within
    ``max_half_phase_offset`` of the TOI's phase 0.5 and the one-sigma phase
    forecast bound is known and no wider than that offset. The defaults come from
    the 2026-12-08 swarm-2 inventory: on hosts with P < 4 d and dips of at least
    1,000 ppm, 14 of 42 dips sat within 0.05 of phase 0.5 against 4.2 expected,
    while the other 83 dips gave 8 against 8.3 expected. Roughly a third of the
    flags can therefore be chance coincidences; the flag records a suspicion,
    not an identification.
    """
    max_period_days: float = 4.0
    min_depth_ppm: float = 1000.0
    max_half_phase_offset: float = 0.05

    def validate(self):
        if not (math.isfinite(self.max_period_days) and self.max_period_days > 0
                and math.isfinite(self.min_depth_ppm) and self.min_depth_ppm >= 0
                and math.isfinite(self.max_half_phase_offset) and 0 < self.max_half_phase_offset <= 0.25):
            raise ValueError("Invalid suspected eclipsing-binary thresholds")
        return self


DEFAULT_EB_RULE = SuspectedEBRule()


class Interrupted(Exception):
    """A worker reached a checkpoint after the controller requested shutdown."""


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _tic(value):
    value = str(value).strip().removeprefix("TIC").strip()
    return int(value) if value.isdigit() and int(value) > 0 else None


def _epoch(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (AttributeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _parse_exofop(text: str) -> dict[int, list[dict]]:
    table = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not {"TIC ID", "TOI", "TFOPWG Disposition", "Epoch (BJD)", "Period (days)"} <= set(table.fieldnames or ()):
        raise ValueError("Unexpected ExoFOP TOI CSV header")
    rows = {}
    for row in table:
        tic = _tic(row["TIC ID"])
        if tic is None or not row["TOI"]:
            continue
        rows.setdefault(tic, []).append({
            "toi": row["TOI"].strip(), "disp": (row["TFOPWG Disposition"] or "").strip().upper(),
            "period_days": _number(row["Period (days)"]), "t0_bjd": _number(row["Epoch (BJD)"]),
            "duration_h": _number(row.get("Duration (hours)")), "depth_ppm": _number(row.get("Depth (ppm)")),
            "epoch_err_days": _number(row.get("Epoch (BJD) err")),
            "period_err_days": _number(row.get("Period (days) err")),
            "comments": row.get("Comments"), "row": row,
        })
    if not rows:
        raise ValueError("ExoFOP TOI CSV has no usable rows")
    return rows


def fetch_exofop_tois(cache: Path, *, max_age_hours: float = 24) -> tuple[dict, dict]:
    """Use a checksum-verified snapshot within its refresh window."""
    receipt_path = cache.with_suffix(".receipt.json")
    receipt = _read(receipt_path, {})
    if (max_age_hours > 0 and cache.is_file() and receipt.get("url") == EXOFOP_TOI_CSV
            and receipt.get("sha256") == sha256_file(cache)
            and 0 <= (datetime.now(timezone.utc) - _epoch(receipt.get("retrieved_utc"))).total_seconds()
            <= max_age_hours * 3600):
        return _parse_exofop(cache.read_text(encoding="utf-8-sig")), receipt
    from .throttle import wait as throttle

    throttle(EXOFOP_TOI_CSV)
    with urlopen(EXOFOP_TOI_CSV, timeout=30) as response:
        raw = response.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise ValueError("ExoFOP TOI CSV exceeds the cache byte limit")
    contents = raw.decode("utf-8-sig")
    rows = _parse_exofop(contents)
    atomic_write_text(cache, contents)
    receipt = {"url": EXOFOP_TOI_CSV, "archive": "ExoFOP-TESS", "retrieved_utc": now_utc(),
               "sha256": sha256_file(cache), "n_rows": sum(map(len, rows.values()))}
    atomic_write_json(receipt_path, receipt)
    return rows, receipt


def _capsules(roots):
    for root in roots:
        for directory, subdirs, filenames in os.walk(root):
            if "HANDBACK.json" in filenames:
                yield Path(directory)
                subdirs.clear()
            else:
                subdirs[:] = sorted(name for name in subdirs if name not in {"targets", "products", "scratch"})


def _t2_rows(handback):
    for slug, status in handback.get("targets", {}).items():
        if (_SLUG.fullmatch(slug) and status.get("status") == "completed"
                and status.get("earned") == "T2"):
            yield slug


def _discovery_footprint(record, vet):
    """Retain every discovery product and explicit sector, flagging unknown footprints."""
    events = vet.get("events", [])
    explicit = {}
    products = set()
    sectors = set()
    unknown = []
    for event in events:
        product = event.get("product")
        sector = event.get("sector")
        if isinstance(product, str) and product:
            products.add(product)
        if type(sector) is int and sector > 0:
            sectors.add(sector)
            if isinstance(product, str) and product:
                explicit.setdefault(product, set()).add(sector)
        elif _sector(product) is None and not (
            isinstance(product, str) and _NON_TESS_MISSION_PRODUCT.fullmatch(product)
        ):
            unknown.append("event without an identifiable sector")
    for item in record.get("products", []):
        product = item.get("id", item.get("product_id")) if isinstance(item, dict) else None
        if isinstance(product, str) and product:
            products.add(product)
        else:
            unknown.append("product without an identifier")
    for product in products:
        sector = _sector(product)
        if sector is not None and sector > 0:
            sectors.add(sector)
        elif product not in explicit and not _NON_TESS_MISSION_PRODUCT.fullmatch(product):
            unknown.append("product without an identifiable sector: " + product)
    if not sectors:
        unknown.append("no discovery sectors identified")
    return {"product_ids": sorted(products), "sectors": sorted(sectors),
            "complete": not unknown, "unknown": sorted(set(unknown))}


def _stage_listing(capsule: Path, slug: str):
    """Return the plain files of ``targets/<slug>/T2`` and its ``vetting`` folder, or None.

    A stage qualifies only when no folder from the capsule down is a symlink and
    each stage file is a regular file, so every path stays inside the capsule.
    The check uses one ``lstat`` per folder and one listing per folder; resolving
    every file path cost a Drive lookup per path component on a Colab mount.
    """
    import stat as _stat

    stage = capsule / "targets" / slug / "T2"
    for folder in (capsule / "targets", capsule / "targets" / slug, stage):
        try:
            if not _stat.S_ISDIR(os.lstat(folder).st_mode):
                return None
        except OSError:
            return None
    files, vetting_dir = {}, False
    try:
        with os.scandir(stage) as entries:
            for entry in entries:
                files[entry.name] = entry.is_file(follow_symlinks=False)
                vetting_dir = vetting_dir or (entry.name == "vetting" and entry.is_dir(follow_symlinks=False))
        if vetting_dir:
            with os.scandir(stage / "vetting") as entries:
                files.update({"vetting/" + entry.name: entry.is_file(follow_symlinks=False) for entry in entries})
    except OSError:
        return None
    if not all(files.get(name) for name in STAGE_FILES):
        return None
    return {name for name, regular in files.items() if regular}


def _read_hashed(path: Path, default=None):
    """Read one JSON file once and return it with the SHA-256 of the bytes read."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return default, None
    return json.loads(data.decode("utf-8")), hashlib.sha256(data).hexdigest()


def _mirror_stage(stage: Path, listing: set, mirror_dir: Path, preread: dict) -> Path:
    """Copy the stage files triage reads to local disk and return the local stage folder.

    Triage reads only the four stage files, ``SOURCE_ROW.json``,
    ``event_census.json`` and the bounded astrometry JSON files declared in the
    vetting record. Copying those bytes once from a Drive mount makes every
    later inventory, hash and triage read local. Contents and hashes are
    unchanged; a missing or oversized astrometry file is left out, which the
    readers already treat as unavailable.
    """
    key = hashlib.sha256(str(stage).encode("utf-8")).hexdigest()[:24]
    local = mirror_dir / key / "T2"
    blobs = dict(preread)
    for name in (*STAGE_FILES, "SOURCE_ROW.json", "event_census.json"):
        if name not in blobs and name in listing:
            blobs[name] = (stage / name).read_bytes()
    vet = json.loads(blobs["vetting/vetting.json"].decode("utf-8"))
    for name in _astrometry_files(vet):
        if name in blobs or ".." in Path(name).parts:
            continue
        if name not in listing:
            try:
                folder_ok = all(not os.path.islink(stage.joinpath(*Path(name).parts[:i]))
                                for i in range(1, len(Path(name).parts) + 1))
                if not folder_ok or not (stage / name).is_file() or (stage / name).stat().st_size > 65536:
                    continue
            except OSError:
                continue
        data = (stage / name).read_bytes()
        if len(data) <= 65536:
            blobs[name] = data
    for name, data in blobs.items():
        target = local / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.tmp")
        temp.write_bytes(data)
        os.replace(temp, target)
    return local


def discover_targets(handbacks_dirs, *, peer_plans_dir: Path | None = None, progress=None,
                     mirror_dir: Path | None = None) -> list[dict]:
    """Read compact T2 summaries from completed sweep and recovery capsules.

    Peer plans supply source metadata for a matching capsule ID. A plan alone
    supplies neither a completed T2 result nor an observed sector.
    """
    targets = []
    capsules = sorted(set(_capsules(handbacks_dirs)))
    if progress:
        progress(f"Found {len(capsules)} handback capsule(s); reading T2 stages.")
    for done, capsule in enumerate(capsules, 1):
        if progress and done % 10 == 0:
            progress(f"Read {done}/{len(capsules)} handback capsule(s), {len(targets)} T2 stage(s) so far.")
        manifest_path = capsule / "HANDBACK.json"
        if manifest_path.is_symlink():
            continue
        handback, digest = _read_hashed(manifest_path)
        lineage_path = capsule / "LINEAGE.json"
        lineage = _read(lineage_path, {}).get("targets", {}) if not lineage_path.is_symlink() else {}
        hid = handback.get("id", capsule.name)
        # No folder below the capsule is a symlink (_stage_listing), so one resolve suffices.
        capsule_real = capsule.resolve()
        plan_path = peer_plans_dir / hid / "PLAN.json" if peer_plans_dir and _SLUG.fullmatch(hid) else None
        peer = _read(plan_path, {}).get("targets", {}) if plan_path else {}
        for slug in _t2_rows(handback):
            stage = capsule / "targets" / slug / "T2"
            listing = _stage_listing(capsule, slug)
            if listing is None:
                continue
            record_bytes = (stage / "sky_record.json").read_bytes()
            record, record_sha = json.loads(record_bytes.decode("utf-8")), hashlib.sha256(record_bytes).hexdigest()
            if record.get("status") != "completed":
                continue
            position = next(iter(record.get("targets", [])), {})
            vetting_bytes = (stage / "vetting/vetting.json").read_bytes()
            vetting, vetting_sha = json.loads(vetting_bytes.decode("utf-8")), hashlib.sha256(vetting_bytes).hexdigest()
            footprint = _discovery_footprint(record, vetting)
            footprint.update({"handback": hid, "slug": slug, "handback_sha256": digest,
                              "sky_record_sha256": record_sha, "vetting_sha256": vetting_sha})
            preread = {"sky_record.json": record_bytes, "vetting/vetting.json": vetting_bytes}
            stage_source = {}
            if "SOURCE_ROW.json" in listing:
                preread["SOURCE_ROW.json"] = (stage / "SOURCE_ROW.json").read_bytes()
                stage_source = json.loads(preread["SOURCE_ROW.json"].decode("utf-8"))
            lineage_row = lineage.get(slug, {})
            peer_row = peer.get(slug, {})
            source = {**peer_row, **lineage_row, **stage_source}
            catalog_keys = ("depth_ppm", "t0_bjd", "period_days")
            catalog = next((row for row in (lineage_row, stage_source, peer_row)
                            if any(k in row for k in catalog_keys)), {})
            tic = _tic(source.get("tic") or position.get("tic"))
            name = position.get("name") or source.get("name") or slug
            targets.append({
                "slug": slug, "name": name, "tic": tic,
                "ra_deg": _number(position.get("ra_deg", source.get("ra_deg"))),
                "dec_deg": _number(position.get("dec_deg", source.get("dec_deg"))),
                "frame": position.get("frame"), "epoch": position.get("epoch"),
                "position_source": position.get("position_source"),
                "tmag": _number(source.get("tmag")), "source_row": source,
                "catalog_depth_ppm": _number(catalog.get("depth_ppm")),
                "catalog_t0_bjd": _number(catalog.get("t0_bjd")),
                "catalog_period_days": _number(catalog.get("period_days")),
                "handback": hid, "stage": str(capsule_real / "targets" / slug / "T2"),
                "packed_utc": handback.get("packed_utc") or handback.get("verified_utc"),
                "handback_sha256": digest, "discovery_footprint": footprint,
                "_listing": listing, "_preread": preread,
            })

    if progress:
        progress(f"Discovered {len(targets)} T2 stage(s) in {len(capsules)} handback capsule(s).")
    # Keep the newest completed capsule and unify every slug observed for a TIC.
    tics_by_slug = {}
    for target in targets:
        if target["tic"]:
            tics_by_slug.setdefault(target["slug"], set()).add(target["tic"])
    unique = {}
    for target in sorted(targets, key=lambda row: (_epoch(row["packed_utc"]), row["stage"]), reverse=True):
        tic, slug = target["tic"], target["slug"]
        known = tics_by_slug.get(slug, set())
        if tic is None and len(known) == 1:
            target["tic"] = next(iter(known))
        prior = unique.setdefault(_key(target), dict(target, identity_slugs=[], discovery_footprints=[]))
        if slug not in prior["identity_slugs"]:
            prior["identity_slugs"].append(slug)
        prior["discovery_footprints"].append(target["discovery_footprint"])
        prior.pop("discovery_footprint", None)
    kept = list(unique.values())
    for done, target in enumerate(kept, 1):
        listing, preread = target.pop("_listing"), target.pop("_preread")
        if mirror_dir is not None:
            target["source_stage"] = target["stage"]
            target["stage"] = str(_mirror_stage(Path(target["stage"]), listing, Path(mirror_dir), preread))
            if progress and (done % 25 == 0 or done == len(kept)):
                progress(f"Copied {done}/{len(kept)} T2 stage(s) to local disk.")
    return kept


def _astrometry_files(vet):
    """Return bounded stage-relative JSON references declared by vetted events."""
    files = {}
    for event in vet.get("events", []):
        descriptor = (event.get("difference_image") or {}).get("astrometry_validation")
        if not isinstance(descriptor, dict):
            continue
        name, digest = descriptor.get("path"), descriptor.get("sha256")
        if (isinstance(name, str) and re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+[.]json", name)
                and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)):
            files[name] = digest
    return files


def sync_drive_summaries(paths, dest: Path) -> list[Path]:
    """Resolve the Cygnus route and pull only verified capsule summary files."""
    from . import storage

    route = storage.require_route()
    local = []
    for path in dict.fromkeys(map(storage.logical, paths)):
        if route.kind == "path":
            directory = storage._inside(Path(route.base), path)
            if directory.is_dir():
                # Read required files in place on a mounted route.
                local.append(directory)
            continue

        # Handback collections contain direct capsules or a handbacks subfolder.
        folders = deque([(path, 0)])
        while folders:
            rel, depth = folders.popleft()
            entries = storage.list_children(route, rel)
            if any(row["Name"] == "HANDBACK.json" and not row["IsDir"] for row in entries):
                handback_text = storage.read_bytes(route, f"{rel}/HANDBACK.json").decode("utf-8")
                manifest = json.loads(handback_text)
                slugs = list(_t2_rows(manifest))
                if not slugs:
                    continue
                directory = dest / rel
                capsule_manifest = storage._read_pull_manifest(
                    storage.read_bytes(route, f"{rel}/MANIFEST.sha256"),
                )
                names = ["LINEAGE.json"] if "LINEAGE.json" in capsule_manifest else []
                for slug in slugs:
                    prefix = f"targets/{slug}/T2/"
                    if all(prefix + name in capsule_manifest for name in STAGE_FILES):
                        names.extend(prefix + name for name in (*STAGE_FILES, "SOURCE_ROW.json", "event_census.json")
                                     if prefix + name in capsule_manifest)
                # The handback receipt is excluded from the capsule manifest.
                storage.pull(rel, directory, files=names, route=route)
                optional = set()
                listings = {}
                for slug in slugs:
                    prefix = f"targets/{slug}/T2/"
                    vet = _read(directory / prefix / "vetting/vetting.json", {})
                    for name, digest in _astrometry_files(vet).items():
                        key = prefix + name
                        if capsule_manifest.get(key) != digest:
                            continue
                        parent, _, filename = key.rpartition("/")
                        if parent not in listings:
                            listings[parent] = {row["Name"]: row for row in storage.list_children(route, f"{rel}/{parent}")}
                        item = listings[parent].get(filename) or {}
                        size = _number(item.get("Size"))
                        if not item.get("IsDir") and size is not None and 0 < size <= 65536:
                            optional.add(key)
                if optional:
                    storage.pull(rel, directory, files=sorted(optional), route=route)
                atomic_write_text(directory / "HANDBACK.json", handback_text)
                local.append(directory)
            elif depth < 3:
                for row in entries:
                    name = row["Name"]
                    if row["IsDir"] and _SLUG.fullmatch(name) and (
                        depth == 0 or name == "handbacks" or name.startswith(("cloud-", "t1-recovery-", "sweep-1000-"))
                    ):
                        folders.append((f"{rel}/{name}", depth + 1))
    return local


def _sector(product):
    from .triage_gaia_hlsp import identity as gaia_identity

    if identity := _hlsp_identity(str(product)) or gaia_identity(str(product)):
        return identity[2]
    m = _SECTOR.search(str(product))
    return int(m[1]) if m else None


def _state(value):
    if isinstance(value, dict):
        value = value.get("state")
    if isinstance(value, (tuple, list)):
        value = next(iter(value), None)
    return value if isinstance(value, str) and value in _STATES else "not_tested"


def _phase_assessment(mid, row, wanted, duration_h):
    """Assess phase with an unknown-covariance bound and explicit ambiguous states."""
    period, epoch = _number(row.get("period_days")), _number(row.get("t0_bjd"))
    if period is None or period <= 0 or epoch is None:
        return {"state": "uncertain", "reason": "missing ephemeris"}
    cycles = (mid - epoch) / period - wanted
    cycle = round(cycles)
    offset = abs(cycles - cycle) * period
    event_duration = _number(duration_h)
    catalog_duration = _number(row.get("duration_h"))
    if (event_duration is None or event_duration <= 0 or event_duration / 24 >= 0.1 * period
            or catalog_duration is not None and (catalog_duration <= 0 or catalog_duration / 24 >= 0.1 * period)):
        return {"state": "uncertain", "reason": "invalid or poorly resolved transit duration",
                "offset_days": offset}
    # A midpoint coincidence must lie inside a transit-scale window; a fixed
    # percentage of period would wrongly expand the window for long periods.
    window = 0.5 * max(event_duration, catalog_duration or event_duration) / 24
    epoch_error = _number(row.get("epoch_err_days"))
    period_error = _number(row.get("period_err_days"))
    missing = epoch_error is None or period_error is None or epoch_error < 0 or period_error < 0
    # The epoch/period covariance is unavailable. Summing the one-sigma
    # contributions bounds every correlation rather than assuming independence.
    error = None if missing else epoch_error + abs(cycle + wanted) * period_error
    assessment = {"offset_days": offset, "nominal_window_days": window,
                  "forecast_sigma_days": error, "uncertainty_model": "sum bound; covariance unknown"}
    if missing:
        state = "match" if offset <= math.ulp(mid) else "uncertain"
        reason = "missing ephemeris uncertainty"
    elif 3 * error >= 0.1 * period or (offset <= window and 3 * error > window):
        state, reason = "uncertain", "forecast uncertainty spans a substantial phase range"
    elif offset <= window:
        state, reason = "match", "nominal ephemeris overlap"
    elif offset <= 0.5 * (event_duration + (catalog_duration or event_duration)) / 24 + 3 * error:
        state, reason = "uncertain", "forecast uncertainty overlaps the event"
    else:
        state, reason = "clear", "forecast does not overlap the event"
    return {**assessment, "state": state, "reason": reason}


def _phase_hit(mid, row, wanted, duration_h):
    assessment = _phase_assessment(mid, row, wanted, duration_h)
    return assessment.get("offset_days") if assessment["state"] == "match" else None


def _event_phase(mid, row):
    """Phase of a midpoint in one TOI ephemeris, with a one-sigma forecast bound in phase units.

    The bound sums the epoch and cycle-scaled period errors because their
    covariance is unavailable, as in ``_phase_assessment``. It is None when the
    catalogue gives no usable errors.
    """
    period, epoch = _number(row.get("period_days")), _number(row.get("t0_bjd"))
    mid = _number(mid)
    if mid is None or period is None or period <= 0 or epoch is None:
        return None
    cycles = (mid - epoch) / period
    cycle = round(cycles)
    epoch_error, period_error = _number(row.get("epoch_err_days")), _number(row.get("period_err_days"))
    sigma = (None if epoch_error is None or period_error is None or epoch_error < 0 or period_error < 0
             else (epoch_error + abs(cycle) * period_error) / period)
    return {"toi": row.get("toi"), "period_days": period, "event_phase": cycles % 1.0,
            "phase_sigma": sigma, "cycle": cycle}


def _own_toi(name, siblings):
    match = re.fullmatch(r"TOI[- ](\d+(?:\.\d+)?)", str(name or ""), re.IGNORECASE)
    return next((row for row in siblings if match and _number(row.get("toi")) == _number(match[1])), None)


def secondary_review(mid, duration_h, depth_ppm, siblings, own=None, rule=DEFAULT_EB_RULE) -> dict:
    """Phase one dip against every host TOI and apply the suspected eclipsing-binary rule.

    The phase-only secondary model runs for each TOI with an ephemeris. The
    reference phase is the target's own TOI, or the lowest-numbered sibling when
    the target has none. Only a dip that fires ``rule`` sets ``suspected_eb``.
    """
    rows = sorted((row for row in siblings if _event_phase(mid, row) is not None),
                  key=lambda row: (_number(row.get("toi")) is None, _number(row.get("toi")) or 0))
    event = {"mid_bjd": mid, "duration_h": duration_h, "depth_ppm": depth_ppm}
    models, flags = [], []
    for row in rows:
        phase = _event_phase(mid, row)
        model = triage_revet.evaluate_secondary_eclipse_model(None, event, row)
        models.append({**phase, "phase_assessment": model.get("phase_assessment"),
                       "delta_from_half": model.get("delta_from_half"),
                       "min_abs_e_cos_omega": model.get("min_abs_e_cos_omega")})
        offset = abs(phase["event_phase"] - 0.5)
        depth = _number(depth_ppm)
        if (phase["period_days"] < rule.max_period_days and depth is not None and depth >= rule.min_depth_ppm
                and offset <= rule.max_half_phase_offset and phase["phase_sigma"] is not None
                and phase["phase_sigma"] <= rule.max_half_phase_offset):
            flags.append({"toi": row.get("toi"), "disp": row.get("disp"), "period_days": phase["period_days"],
                          "event_phase": phase["event_phase"], "phase_sigma": phase["phase_sigma"],
                          "depth_ppm": depth, "half_phase_offset": offset})
    reference = next((m for m in models if own is not None and m["toi"] == own.get("toi")), None)
    reference = reference or (models[0] if models else None)
    return {
        "event_phase": reference["event_phase"] if reference else None,
        "phase_sigma": reference["phase_sigma"] if reference else None,
        "phase_reference_toi": reference["toi"] if reference else None,
        "secondary_assessment": reference["phase_assessment"] if reference else None,
        "secondary_models": models,
        "suspected_eb": min(flags, key=lambda flag: flag["half_phase_offset"]) if flags else None,
        "suspected_eb_rule": asdict(rule),
    }


def _match_null(product, mid, duration, nulls):
    matches = []
    for row in nulls:
        value = _number(row.get("event_bjd"))
        if (row.get("product") != product or value is None or abs(value - mid) > duration / 48
                or row.get("observed", {}).get("state") != "measured"):
            continue
        null = row.get("null", {})
        k, n = null.get("n_exceed"), null.get("n_covered")
        if type(k) is int and type(n) is int and 0 <= k <= n:
            matches.append((abs(value - mid), k, n, _state(row.get("injection"))))
    if matches:
        _, k, n, inj = min(matches)
        return k, n, inj
    return None, None, "not_tested"


def _measure_gate(event, sky_checks, nulls, siblings, own, rule=DEFAULT_EB_RULE):
    fit = event.get("fit") or {}
    mid, duration, depth, error = (_number(fit.get(key)) for key in
                                  ("mid_bjd", "duration_h", "depth_ppm", "depth_err_ppm"))
    if mid is None or mid < 2_400_000 or not duration or duration <= 0 or depth is None:
        return None
    label, product = event.get("label"), event.get("product")
    states = {key: _state(event.get("checks", {}).get(name)) for key, name in CHECKS.items()}
    difference = event.get("difference_image") or {}
    loc = _state(sky_checks.get(f"Vetting difference-image localization ({label})",
                                event.get("checks", {}).get("Difference-image centroid", difference)))
    displacement = _number(difference.get("oot_offset_over_sigma"))
    if displacement is None:
        displacement = _number(difference.get("bootstrap_ratio") or difference.get("displacement_sigma"))
    if displacement is not None and displacement >= 3 and loc == "passed":
        loc = "inconclusive"
    k, n, injection = _match_null(product, mid, duration, nulls)
    quality = event.get("quality") or {}
    flags = quality.get("flags_within_pad") or {}
    scatter = sum(flags.get(name, 0) for name in ("scattered light", "scattered light 2"))
    background = event.get("empirical", {}).get("SAP_BKG", {}).get("z")
    states["scattered_light"] = ("failed" if scatter and abs(_number(background) or 0) >= 5
                                 else "inconclusive" if scatter else
                                 "passed" if "flags_within_pad" in quality else "not_tested")
    collision = {"primary": [], "secondary": []}
    uncertain = []
    for row in siblings:
        for key, phase in (("primary", 0), ("secondary", 0.5)):
            assessment = _phase_assessment(mid, row, phase, duration)
            if assessment["state"] == "match":
                collision[key].append({"toi": row["toi"], "offset_days": assessment["offset_days"],
                                       "disp": row["disp"]})
            elif assessment["state"] == "uncertain":
                uncertain.append({"toi": row["toi"], "kind": key, **assessment})
    review = secondary_review(mid, duration, depth, siblings, own, rule)
    if review["suspected_eb"]:
        # A deep dip at a short-period host's phase 0.5 is the host's secondary eclipse until shown otherwise.
        states["secondary"] = "failed"
    snr = depth / error if error and error > 0 else 0.0
    clean_null = k == 0 and n >= 20
    acceptable_null = n is not None and n >= 20 and k / n <= 0.05
    failed = next((code for key, code in (
        ("gap", "closed_gap_artifact"), ("scattered_light", "closed_scattered_light"),
    ) if states[key] == "failed"), None)
    known = None
    rejected_catalog_source = own and own["disp"] in _REJECTED_TOI
    if collision["primary"]:
        known = "closed_known_toi"
    elif any(row["disp"] in {"EB", "NEB"} for row in collision["secondary"]):
        known = "closed_secondary_eb"

    if (known or rejected_catalog_source or collision["secondary"] or uncertain
            or states["siblings"] == "failed" or states["secondary"] == "failed"):
        bucket = "KNOWN_OR_SECONDARY"
    elif (failed or loc == "failed" or snr < 4 or any(states[k] == "failed" for k in
          ("background", "common_mode", "variability", "red_noise", "detrending"))):
        bucket = "ARTIFACT_OR_WEAK"
    elif loc == "passed" and acceptable_null and states["background"] == "passed":
        bucket = "T3_PRIORITY_1"
    elif loc == "inconclusive" and clean_null and all(
        states[key] == "passed" for key in ("background", "gap", "scattered_light")
    ):
        bucket = "TOP_INCONCLUSIVE"
    else:
        bucket = "ARTIFACT_OR_WEAK"
    return {
        "label": label, "product": product, "mid_bjd": mid, "duration_h": duration,
        "depth_ppm": depth, "depth_err_ppm": error, "snr": snr, "localization": loc,
        "displacement_sigma": displacement, "checks": states, "phase_collisions": collision,
        "uncertain_ephemerides": uncertain,
        "null_exceed": k, "null_covered": n, "injection": injection, "clean_null": clean_null,
        "bucket": bucket, "closure": failed or known,
        "exofop_disposition": own["disp"] if own else None, **review,
    }


def _source_inputs(stage: Path) -> dict:
    files = {name: sha256_file(stage / name) for name in STAGE_FILES}
    for optional in ("SOURCE_ROW.json", "event_census.json"):
        source = stage / optional
        if source.is_file() and not source.is_symlink():
            files[source.name] = sha256_file(source)
    for name, expected in _astrometry_files(_read(stage / "vetting/vetting.json", {})).items():
        source = (stage / name).resolve()
        if source.is_relative_to(stage.resolve()) and source.is_file() and source.stat().st_size <= 65536:
            digest = sha256_file(source)
            if digest == expected:
                files[name] = digest
    return files


def build_inventory(targets, catalog, *, spoc_db: Path, eb_rule: SuspectedEBRule = DEFAULT_EB_RULE) -> list[dict]:
    """Rank every T2 by its strongest admissible defining event."""
    from . import triage_forensics

    inventory = []
    for target in targets:
        stage = Path(target["stage"])
        sky, vet, null, aliases = (_read(stage / name) for name in STAGE_FILES)
        siblings = catalog.get(target["tic"], [])
        name = re.fullmatch(r"TOI[- ](\d+(?:\.\d+)?)", target["name"], re.IGNORECASE)
        own = next((row for row in siblings if name and _number(row["toi"]) == _number(name[1])), None)
        products = {p.get("id", p.get("product_id")) for p in sky.get("products", [])} - {None}
        candidates = aliases.get("candidates", [])
        reference = vet.get("reference") or {}
        reference_fit = reference.get("fit") or {}
        reference_duration = (_number(reference_fit.get("duration_h"))
                              or _number(target.get("source_row", {}).get("duration_h")) or 3.0)
        reconstructed = triage_forensics.reconstruct_screen_groups(candidates, vet.get("events", []), reference_duration)
        sky_checks = {c["name"]: c["state"] for c in sky.get("checks", [])}
        prior = sky_checks.get("Event-time prior art", "not_tested")
        events = []
        exclusions = Counter()
        source_inputs = _source_inputs(stage)
        census = _read(stage / "event_census.json", None) if "event_census.json" in source_inputs else None
        census_count = triage_forensics.check_census_count(sky, census)
        if census_count["state"] != "passed":
            exclusions["screen_census_count_unverified"] += 1
        for ev in vet.get("events", []):
            product = ev.get("product")
            products.add(product)
            fit = ev.get("fit") or {}
            mid, duration = _number(fit.get("mid_bjd")), _number(fit.get("duration_h"))
            if ev.get("label") in sky.get("rejected_events", []):
                exclusions["rejected_event"] += 1
                continue
            if (not ev.get("label") or mid is None or not duration
                    or type(fit.get("n_in")) is not int or fit["n_in"] < 4):
                exclusions["missing_fit_or_insufficient_cadences"] += 1
                continue
            if ev.get("label") not in reconstructed and not any(row.get("product") == product and (
                (epoch := _number(row.get("event_bjd"))) is not None and abs(epoch - mid) <= duration / 48
            ) for row in candidates):
                exclusions["no_matching_product_and_epoch_in_alias_table"] += 1
                continue
            result = _measure_gate(ev, sky_checks, null.get("events", []), siblings, own, eb_rule.validate())
            if result:
                difference = ev.get("difference_image") or {}
                result["displacement_arcsec"] = _number(difference.get("offset_from_oot_centroid_arcsec"))
                members = reconstructed.get(ev.get("label"))
                if members is None:
                    members = [row for row in candidates if isinstance(row, dict)
                               and row.get("product") == product
                               and (epoch := _number(row.get("event_bjd"))) is not None
                               and abs(epoch - result["mid_bjd"]) <= result["duration_h"] / 48]
                result["screen_event_bjds"] = [row["event_bjd"] for row in members]
                result["screen_events_fully_covered"] = bool(members) and all(
                    abs(row["event_bjd"] - result["mid_bjd"]) <= result["duration_h"] / 48 for row in members)
                result["forensics"] = triage_forensics.assess_event(
                    result, source_sha256=source_inputs["vetting/vetting.json"],
                    census=census, census_sha256=source_inputs.get("event_census.json"))
                # Historical labels record weak or position-only gates. Keep
                # their history, but require source-bound proof for new work.
                result["legacy_closure"] = result["closure"]
                result["closure"] = result["forensics"]["disposition"]
                result["period_eligible"] = (result["closure"] is None and result["screen_events_fully_covered"]
                    and result["depth_ppm"] > 0
                    and result["localization"] != "failed"
                    and result["checks"]["gap"] != "failed"
                    and result["checks"]["scattered_light"] != "failed")
                events.append(result)
            else:
                exclusions["invalid_measured_event"] += 1
        footprints = target.get("discovery_footprints") or [_discovery_footprint(sky, vet)]
        sectors = {sector for footprint in footprints for sector in footprint["sectors"]}
        products.update(product for footprint in footprints for product in footprint["product_ids"])
        footprint_complete = all(footprint["complete"] for footprint in footprints)
        # Every alias event must be represented in the vetted events. Otherwise
        # an unexamined event could be hidden by a closure of the selected one.
        unmatched_aliases = 0
        reconstructed_rows = {id(row) for members in reconstructed.values() for row in members}
        for row in candidates:
            mid = _number(row.get("event_bjd")) if isinstance(row, dict) else None
            if id(row) not in reconstructed_rows and (mid is None or not any(
                event.get("product") == row.get("product")
                and abs(event["mid_bjd"] - mid) <= event["duration_h"] / 48
                for event in events
            )):
                unmatched_aliases += 1
        if unmatched_aliases:
            exclusions["alias_event_without_vetted_match"] += unmatched_aliases
        # A fallback proximity join must be one-to-one; otherwise its identity
        # is ambiguous even if every row has at least one nearby fit.
        if not reconstructed:
            pairs = [(i, j) for i, row in enumerate(candidates) if isinstance(row, dict)
                     and (mid := _number(row.get("event_bjd"))) is not None
                     for j, event in enumerate(events)
                     if event.get("product") == row.get("product")
                     and abs(event["mid_bjd"] - mid) <= event["duration_h"] / 48]
            if any(sum(i == pair[0] for pair in pairs) > 1 for i in range(len(candidates))) or any(
                sum(j == pair[1] for pair in pairs) > 1 for j in range(len(events))
            ):
                exclusions["ambiguous_fallback_alias_binding"] += 1
        if len({event.get("label") for event in events}) != len(events):
            exclusions["duplicate_vetted_event_label"] += 1
        for event in events:
            if not event["screen_events_fully_covered"] and event["closure"] != "closed_artifact_guard":
                exclusions["screen_group_outside_fitted_window"] += 1
        # The census is generated from persistent screen events before the
        # alias step. Alias/vet consistency alone can omit those events.
        if isinstance(census, list):
            for row in census:
                mid = _number(row.get("t_mid")) if isinstance(row, dict) else None
                if mid is None or not any(isinstance(candidate, dict)
                    and candidate.get("product") == row.get("product")
                    and (epoch := _number(candidate.get("event_bjd"))) is not None
                    and abs(epoch - mid) < 1e-8 for candidate in candidates
                ):
                    exclusions["screen_census_event_without_alias"] += 1
            for candidate in candidates:
                epoch = _number(candidate.get("event_bjd")) if isinstance(candidate, dict) else None
                if epoch is None or not any(isinstance(row, dict)
                    and row.get("product") == candidate.get("product")
                    and (mid := _number(row.get("t_mid"))) is not None
                    and abs(epoch - mid) < 1e-8 for row in census
                ):
                    exclusions["alias_without_screen_census_event"] += 1
        else:
            exclusions["missing_event_census"] += 1
        # An empty vet list alone does not establish an empty upstream screen.
        no_persistent_check = any(
            check.get("name") == "Pointing and quality census per event"
            and check.get("state") == "not_tested"
            and "no persistent screen event outside the veto" in str(check.get("note", "")).lower()
            for check in sky.get("checks", []) if isinstance(check, dict)
        )
        empty_verified = (vet.get("events") == [] and candidates == [] and census == []
                          and no_persistent_check and "event_census.json" in source_inputs)
        census_complete = (bool(vet.get("events")) and not exclusions) or empty_verified
        forensic_review = triage_forensics.assess_target(
            event_count=len(vet.get("events", [])), alias_count=len(candidates),
            exclusions=dict(exclusions), identity_slugs=target.get("identity_slugs"),
            footprints=footprints, source_inputs=source_inputs,
            source_census_complete=census_complete,
            tic=target.get("tic"),
        )
        forensic_review["screen_census_count"] = census_count
        # A clean event can outrank other events from the same TIC. A known or
        # rejected event cannot close a TIC with a separate unresolved event.
        events.sort(key=lambda ev: (ev["closure"] is not None, (ev.get("depth_ppm") or 0) <= 0,
                                    not ev["period_eligible"], BUCKETS.index(ev["bucket"]),
                                    not ev["clean_null"], -ev["snr"], ev["mid_bjd"], ev["label"] or ""))
        best = events[0] if events else None
        extra = {}
        if target["tic"] and footprint_complete:
            for row in spoc_index.lookup_spoc_lcs(target["tic"], max_products=4096, db_path=spoc_db):
                match = _LC_ID.fullmatch(row["product_id"])
                if (match and int(match[1]) == row["sector"] and int(match[2]) == target["tic"]
                        and row["sector"] not in sectors):
                    extra.setdefault(row["sector"], row["product_id"])
        inventory.append({
            **target, "bucket": best["bucket"] if best else "ARTIFACT_OR_WEAK",
            "best_event": best, "events": events, "catalog_tois": siblings, "event_time_prior_art": prior,
            "event_time_prior_art_note": next((c.get("note") for c in sky.get("checks", [])
                                               if c["name"] == "Event-time prior art"), None),
            "event_exclusions": dict(exclusions), "discovery_forensics": forensic_review,
            "used_sectors": sorted(sectors), "products": sorted(products - {None}),
            "discovery_footprint_complete": footprint_complete,
            "held_out_products": [{"sector": sec, "product_id": pid} for sec, pid in sorted(extra.items())],
            "inputs": source_inputs,
        })
    return sorted(inventory, key=lambda target: (
        BUCKETS.index(target["bucket"]), not (target["best_event"] or {}).get("clean_null"),
        -len(target["held_out_products"]), -(target["best_event"] or {}).get("snr", 0), target["slug"],
    ))


def _checkpoint(stop: Event):
    if stop.is_set():
        raise Interrupted


def _hlsp_identity(pid):
    """Parse the pipeline, TIC, sector, release and canonical MAST path."""
    for pipeline, pattern in _HLSP_LC.items():
        match = pattern.fullmatch(pid)
        if match:
            tic, sector = match["tic"], match["sector"]
            folder = f"{pipeline.lower()}/s{sector}/"
            if pipeline == "TESS-SPOC":
                folder += "target/"
            folder += "/".join(tic[i:i + 4] for i in range(0, 16, 4))
            return pipeline, int(tic), int(sector), int(match["version"]), f"{folder}/{pid}"
    from .triage_hlsp import hlsp_identity

    if extended := hlsp_identity(pid):
        return extended
    match = _TASOC_LC.fullmatch(pid)
    if match:
        tic, sector = int(match["tic"]), int(match["sector"])
        chunks = "/".join(f"{tic:016d}"[i:i + 4] for i in range(0, 16, 4))
        path = f"tasoc/s{sector:04d}/c{match['cadence']}/{chunks}/{pid}"
        return "TASOC", tic, sector, int(match["version"]), path
    return None


def _query_hlsp(filters, columns):
    from .multi.steps import query_mast_caom_get

    return query_mast_caom_get(filters, columns=columns)


def _discover_hlsp(target, receipt):
    """Choose one exact light curve per unused sector, preferring TESS-SPOC over QLP."""
    filters = {"target_name": str(target["tic"]), "provenance_name": list(_HLSP_LC)}
    columns = "target_name,provenance_name,sequence_number,dataURL"
    receipt.update(endpoint="https://mast.stsci.edu/api/v0/invoke", service="Mast.Caom.Filtered",
                   filters=filters, columns=columns, queried_utc=now_utc())
    rows = _query_hlsp(filters, columns)
    selected = {}
    used = set(target["used_sectors"])
    for row in rows:
        uri = str(row["dataURL"])
        pid = uri.rsplit("/", 1)[-1]
        identity = _hlsp_identity(pid)
        if identity is None:
            if pid.endswith(("lc.fits", "lc.fits.gz")) or not pid.endswith(".fits"):
                raise ValueError(f"Unrecognized MAST light curve metadata for TIC {target['tic']}")
            continue
        pipeline, tic, sector, version, path = identity
        if (row["provenance_name"] != pipeline or tic != target["tic"] or _tic(row["target_name"]) != tic
                or sector != row["sequence_number"] or sector < 1 or uri != f"mast:HLSP/{path}"):
            raise ValueError(f"Inconsistent MAST metadata for {pid}")
        if sector in used:
            continue
        priority = (pipeline != "TESS-SPOC", -version, pid)
        if sector not in selected or priority < selected[sector][0]:
            selected[sector] = priority, {"product_id": pid, "pipeline": pipeline, "sector": sector, "data_uri": uri}
    products = [selected[sector][1] for sector in sorted(selected)]
    receipt.update(state="completed", n_rows=len(rows), products=products,
                   rows_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    return products


def _discover_extended_hlsp(target, receipt):
    """Inventory and validate available exact-TIC pipeline product metadata."""
    pipelines = ["GSFC-ELEANOR-LITE", "CDIPS", "PATHOS", "TASOC", "TGLC"]
    filters = {"target_name": str(target["tic"]), "provenance_name": pipelines}
    columns = "target_name,provenance_name,sequence_number,dataURL"
    receipt.update(endpoint="https://mast.stsci.edu/api/v0/invoke", service="Mast.Caom.Filtered",
                   filters=filters, columns=columns, queried_utc=now_utc())
    rows = _query_hlsp(filters, columns)
    selected, unvalidated = {}, []
    for row in rows:
        uri = str(row["dataURL"])
        pid = uri.rsplit("/", 1)[-1]
        from .triage_gaia_hlsp import identity as gaia_identity

        identity = _hlsp_identity(pid)
        gaia = gaia_identity(pid)
        if not identity and not gaia:
            unvalidated.append({"provenance_name": row["provenance_name"], "data_uri": uri,
                                "reason": "product convention or crossmatch not validated"})
            continue
        pipeline, source_id, sector, version, path = identity or gaia
        if (row["provenance_name"] != pipeline or (identity and source_id != target["tic"])
                or _tic(row["target_name"]) != target["tic"] or sector != row["sequence_number"]
                or sector < 1 or uri != f"mast:HLSP/{path}"):
            raise ValueError(f"Inconsistent MAST metadata for {pid}")
        if sector in target["used_sectors"]:
            continue
        match = _TASOC_LC.fullmatch(pid)
        priority = ({"TASOC": 0, "CDIPS": 1, "TGLC": 2, "GSFC-ELEANOR-LITE": 3, "PATHOS": 4}.get(pipeline, 9), -version,
                    int(match["cadence"]) if match else 0, pid)
        key = sector
        selected.setdefault(key, []).append((priority, {"product_id": pid, "pipeline": pipeline, "sector": sector,
                                                       "data_uri": uri, "tic": target["tic"]}))
    products = []
    for key in sorted(selected):
        choices = [item for _, item in sorted(selected[key], key=lambda pair: pair[0])]
        products.append({**choices[0], "alternatives": choices[1:]})
    receipt.update(state="completed", n_rows=len(rows), products=products, unvalidated=unvalidated,
                   rows_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    return products


def _fetch_product(product: str, destination: Path, cap: int) -> dict:
    urls = spoc_index.spoc_urls_for_product(product)
    from .triage_gaia_hlsp import identity as gaia_identity

    identity = _hlsp_identity(product) or gaia_identity(product)
    if identity:
        rel = identity[-1]
        urls = ["https://archive.stsci.edu/hlsps/" + rel,
                "https://mast.stsci.edu/api/v0.1/Download/file?uri=" + quote("mast:HLSP/" + rel, safe="")]
    if not urls:
        raise ValueError("Unrecognized TESS product ID")
    url, receipt = spoc_index.fetch_spoc_product(urls, destination, timeout_s=30, max_bytes=cap)
    if receipt.get("truncated") or not destination.is_file() or destination.stat().st_size > cap:
        raise ValueError("TESS product exceeds its byte cap")
    return {"product_id": product, "archive": "MAST", "url": url, "bytes": receipt["bytes"],
            "sha256": receipt["sha256"], "retrieved_utc": now_utc()}


class NoUsablePhotometry(ValueError):
    """The identified, readable product has no cadences passing the science mask."""


def _load_spoc(path, target, sector):
    """Validate one sector and map the pipeline's corrected flux to the vetting interface."""
    from types import SimpleNamespace

    import numpy as np
    from astropy.io import fits

    from .triage_gaia_hlsp import identity as gaia_identity
    from .triage_gaia_hlsp import load as load_gaia_hlsp

    if gaia_identity(path.name):
        return load_gaia_hlsp(path, target, sector)
    from .triage_hlsp import load_hlsp

    if extended := load_hlsp(path, target, sector):
        return extended
    identity = _hlsp_identity(path.name)
    pipeline = identity[0] if identity else "SPOC"
    corrected = "KSPSAP_FLUX" if pipeline == "QLP" else "FLUX_CORR" if pipeline == "TASOC" else "PDCSAP_FLUX"
    with fits.open(path, memmap=True) as hdus:
        header, primary, tab = hdus[1].header, hdus[0].header, hdus[1].data
        if pipeline == "QLP" and "DET_FLUX" in tab.names:
            if "KSPSAP_FLUX" in tab.names:
                raise ValueError("Ambiguous QLP corrected-flux columns")
            if (sector < 56 or primary.get("ORIGIN") != "MIT/QLP" or "DET_FLUX_ERR" not in tab.names
                    or hdus[1].columns["DET_FLUX"].unit is not None
                    or hdus[1].columns["DET_FLUX_ERR"].unit is not None
                    or hdus[1].columns["SAP_FLUX"].unit is not None):
                raise ValueError("Unverified QLP DET_FLUX product convention")
            corrected = "DET_FLUX"
        if (primary.get("TICID") != target["tic"] or primary.get("SECTOR") != sector
                or (identity and identity[1:3] != (target["tic"], sector))
                or header.get("TIMESYS") != "TDB" or header.get("TIMEUNIT") != "d"
                or header.get("TIMEREF") != "SOLARSYSTEM" or header.get("BJDREFI") != 2457000):
            raise ValueError("Unexpected TESS TIC, sector or time convention")
        ref = header["BJDREFI"] + header.get("BJDREFF", 0) + header.get("TIMEZERO", 0)
        t = np.asarray(tab["TIME"], float) + ref
        q = np.asarray(tab["QUALITY"], int)
        if pipeline == "TASOC":
            units = {column.name: column.unit for column in hdus[1].columns}
            if (units.get("FLUX_RAW") != "e-/s" or units.get("FLUX_CORR") != "ppm"
                    or units.get("FLUX_CORR_ERR") != "ppm" or "PIXEL_QUALITY" not in tab.names):
                raise ValueError("Unexpected TASOC flux units or quality columns")
            q = np.where((q == 0) & (np.asarray(tab["PIXEL_QUALITY"], int) == 0), 0, 1)
            cols = {"SAP_FLUX": np.asarray(tab["FLUX_RAW"], float),
                    "PDCSAP_FLUX": 1 + np.asarray(tab[corrected], float) / 1e6,
                    "PDCSAP_FLUX_ERR": np.asarray(tab["FLUX_CORR_ERR"], float) / 1e6,
                    "SAP_BKG": np.asarray(tab["FLUX_BKG"], float)}
        else:
            cols = {"SAP_FLUX": np.asarray(tab["SAP_FLUX"], float),
                    "PDCSAP_FLUX": np.asarray(tab[corrected], float)}
            for key, source in (("PDCSAP_FLUX_ERR", corrected + "_ERR"), ("SAP_BKG", "SAP_BKG"),
                                ("MOM_CENTR1", "MOM_CENTR1"), ("MOM_CENTR2", "MOM_CENTR2"),
                                ("POS_CORR1", "POS_CORR1"), ("POS_CORR2", "POS_CORR2")):
                if source in tab.names:
                    cols[key] = np.asarray(tab[source], float)
        meta = {key: primary.get(key) for key in ("ORIGIN", "PROCVER", "DATA_REL", "CAMERA", "CCD", "DATE-OBS", "DATE-END")}
        # SPOC and TESS-SPOC store SAP_BKG as the background model summed over the optimal aperture, in e-/s.
        aperture_sum = (pipeline in triage_background.APERTURE_SUM_PIPELINES
                        and all(name in tab.names and hdus[1].columns[name].unit == "e-/s"
                                for name in ("SAP_FLUX", "SAP_BKG")))
        n_pixels = None
        if aperture_sum and len(hdus) > 2:
            n_pixels = _number(hdus[2].header.get("NPIXSAP"))
        timedel = _number(header.get("TIMEDEL"))
        meta.update(corrected_flux=corrected, quality_mask="QUALITY == 0 and PIXEL_QUALITY == 0" if pipeline == "TASOC" else "QUALITY == 0", pipeline=pipeline, TIMEDEL=timedel,
                    bjd_reference_days=ref, TIMESYS=header["TIMESYS"], TIMEREF=header["TIMEREF"])
        if corrected == "DET_FLUX":
            meta["flux_units"] = "FITS columns omit units; SAP_FLUX and DET_FLUX normalized separately by median"
            meta["corrected_flux_provenance"] = "QLP S56+ detrended DET_FLUX; DET_FLUX_ERR is its error column"
    idx = np.argsort(t, kind="stable")
    t, q, cols = t[idx], q[idx], {key: col[idx] for key, col in cols.items()}
    spacing = np.diff(t[np.isfinite(t)])
    cadence = float(np.median(spacing) * 86400) if spacing.size >= 30 else 0
    expected = ((120, 1800) if pipeline == "TASOC" else (200, 600, 1800)) if identity else (120,)
    if not any(abs(cadence - nominal) < 0.05 * nominal for nominal in expected):
        raise ValueError("Light curve cadence falls outside the supported range for this product")
    if identity and (timedel is None or abs(timedel * 86400 - cadence) > 0.05 * cadence):
        raise ValueError("FFI header cadence disagrees with time sampling")
    meta["cadence_s"] = cadence
    ok = np.isfinite(t) & (q == 0)
    for key in ("SAP_FLUX", "PDCSAP_FLUX"):
        ok &= np.isfinite(cols[key]) & (cols[key] > 0)
    if not np.any(ok):
        raise NoUsablePhotometry(f"0/{len(t)} cadences have finite time, clean quality and positive raw and corrected flux")
    meta.update(first_good_bjd_tdb=float(t[ok][0]), last_good_bjd_tdb=float(t[ok][-1]))
    aperture = None
    if aperture_sum:
        aperture = {"background": "aperture_sum", "flux_e_s": float(np.median(cols["SAP_FLUX"][ok])),
                    "n_pixels": n_pixels}
        meta.update(aperture_flux_e_s=aperture["flux_e_s"], aperture_pixels=n_pixels)
    for key in ("SAP_FLUX", "PDCSAP_FLUX"):
        scale = np.median(cols[key][ok])
        cols[key] /= scale
        if key == "PDCSAP_FLUX" and "PDCSAP_FLUX_ERR" in cols:
            cols["PDCSAP_FLUX_ERR"] /= scale
    return SimpleNamespace(t=t, q=q, ok=ok, col=cols, pipeline=pipeline, aperture=aperture,
                           analysis_quality=np.where(ok, 0, 1)), meta


def _series(lc, key):
    err = lc.col.get(f"{key}_ERR")
    return lc.t, lc.col[key], err if err is not None else lc.t * float("nan"), lc.ok


def _event_guards(lc, tmid, duration, measure):
    import numpy as np

    from .campaign.vet import flank_gap_and_sap_guard, robust_sigma

    pdc = measure(_series(lc, "PDCSAP_FLUX"), tmid, duration, None)
    sap = measure(_series(lc, "SAP_FLUX"), tmid, duration, None)
    gap = flank_gap_and_sap_guard(lc, tmid, duration, pdc.get("depth_ppm"), sap.get("depth_ppm"))
    if "depth_ppm" not in sap and gap["state"] == "passed":
        gap.update(state="inconclusive", note="SAP depth is unavailable.")
    delta = np.abs(lc.t - tmid)
    qlp = getattr(lc, "pipeline", None) in {"QLP", "TASOC", "TGLC", "CDIPS", "GSFC-ELEANOR-LITE", "PATHOS"}
    # QLP has additional pipeline-specific flags. Use any flagged cadence as a veto.
    flagged = lc.q != 0 if qlp else (lc.q & (2048 | 4096)) != 0
    scatter = int(np.count_nonzero((delta <= duration) & flagged))
    state = "inconclusive" if scatter else "not_tested"
    z = None
    if "SAP_BKG" in lc.col:
        bkg = lc.col["SAP_BKG"]
        inside = (delta <= duration / 2) & lc.ok & np.isfinite(bkg)
        flank = (delta > duration) & (delta <= 3 * duration) & lc.ok & np.isfinite(bkg)
        if inside.sum() >= 3 and flank.sum() >= 10:
            noise = robust_sigma(bkg[flank])
            if noise > 0:
                z = float((np.median(bkg[inside]) - np.median(bkg[flank])) / noise)
                state = ("failed" if not qlp and scatter and abs(z) >= 5 else
                         "inconclusive" if scatter or abs(z) >= 3 else "passed")
    if getattr(lc, "pipeline", None) == "CDIPS" and state == "passed":
        state = "not_tested"  # CDIPS IRQ flags do not include TESS cadence-quality flags.
    return {"gap_sap": gap, "scattered_light": {"state": state, "flagged": scatter, "background_z": z},
            "sap_depth_ppm": sap.get("depth_ppm")}


GUARD_CHECKS = ("gap", "scattered_light", "background", "red_noise")
ENGINEERING_SERIES = ("SAP_BKG", "MOM_CENTR1", "MOM_CENTR2", "POS_CORR1", "POS_CORR2")


def _discovery_guard(lc, event, *, seed=0, target=None, rule=None, lookup=None):
    """Measure the screen's artifact checks on the discovery event with the screen's own rules.

    Gap-edge and SAP/PDCSAP consistency and scattered light come from the same
    guard triage applies to held-out windows. Background, centroid and pointing
    use ``campaign.vet.empirical``: each engineering series' in-box shift at the
    event against random epochs of the same light curve, passed below 3 robust
    sigma, failed at 5 or more. Red-noise significance uses the screen's PDCSAP
    rule (passed at 7, failed below 4). States are local to this light curve.

    The background state also carries two checks from ``triage_background``
    (``rule`` sets their thresholds): the dip depth against the flux shift the
    in-dip background change implies, and a SkyBoT lookup of known moving
    objects near ``target`` at the dip time (``lookup`` replaces the service in
    tests). The lookup has its own ``moving_object`` state; an outage leaves it
    ``not_tested`` and never passes the background check.
    """
    from .campaign.vet import empirical

    rule = rule or triage_background.DEFAULT_BACKGROUND_RULE
    tmid = float(event["mid_bjd"])
    duration = float(event["duration_h"]) / 24
    guards = _event_guards(lc, tmid, duration, t3_packets._measure_window)
    series = {"PDCSAP": lc.col["PDCSAP_FLUX"]}
    series.update({name: lc.col[name] for name in ENGINEERING_SERIES if name in lc.col})
    half_window = max(1.5 * duration, duration / 2 + 0.6)
    emp = empirical(lc, series, tmid, duration, half_window, [tmid], seed=seed)
    engineering = {name: row["z"] for name, row in emp.items()
                   if name in ENGINEERING_SERIES and row.get("z") is not None}
    worst = max(engineering.values(), key=abs) if engineering else None
    scatter = ("not_tested" if worst is None else "passed" if abs(worst) < 3
               else "inconclusive" if abs(worst) < 5 else "failed")
    sap_depth = _number(guards.get("sap_depth_ppm"))
    depth = sap_depth if sap_depth is not None and sap_depth > 0 else _number(event.get("depth_ppm"))
    implied = triage_background.implied_shift_check(lc, tmid, duration, depth, rule)
    implied["depth_source"] = "SAP" if depth is not None and depth == sap_depth else "event"
    moving = triage_background.moving_object_check(target, tmid, float(event["duration_h"]),
                                                   _number(event.get("depth_ppm")) or depth, rule, lookup)
    change_snr = _number(implied.get("background_change_snr"))
    rose = (change_snr >= rule.min_change_snr if change_snr is not None
            else (_number(engineering.get("SAP_BKG")) or 0) >= 1)
    background = triage_background.combine_background(scatter, implied, moving, rose)
    zf = emp.get("PDCSAP", {}).get("z")
    red_noise = "not_tested" if zf is None else "passed" if -zf >= 7 else "inconclusive" if -zf >= 4 else "failed"
    return {
        "states": {"gap": guards["gap_sap"]["state"], "scattered_light": guards["scattered_light"]["state"],
                   "background": background, "red_noise": red_noise, "moving_object": moving["state"]},
        "gap_sap": guards["gap_sap"], "scattered_light": guards["scattered_light"],
        "sap_depth_ppm": guards.get("sap_depth_ppm"),
        "engineering_z": engineering, "pdcsap_z": zf,
        "background_scatter": {"state": scatter, "worst_z": worst},
        "background_implied_shift": implied, "moving_objects": moving,
        "n_random_epochs": emp.get("PDCSAP", {}).get("n_random"),
        "missing_series": [name for name in ENGINEERING_SERIES if name not in lc.col],
        "note": "Local tests on the discovery light curve; z values are against random epochs of the same light "
                "curve, not Gaussian significances.",
    }


def _nearest_catalog(mid, duration_h, siblings):
    matches = []
    for row in siblings:
        for name, phase in (("primary", 0), ("half_period", 0.5)):
            assessment = _phase_assessment(mid, row, phase, duration_h)
            if assessment["state"] != "clear":
                matches.append({"toi": row["toi"], "kind": name, **assessment})
    return matches


def _sliding_boxes(lc, event, siblings, stop):
    """Rank distinct local box dips with two covered flanks and full flank scatter."""
    import numpy as np

    duration = min(0.5, max(0.04, event["duration_h"] / 24))
    series = _series(lc, "PDCSAP_FLUX")
    times = lc.t[lc.ok]
    dips = []
    for i, mid in enumerate(np.arange(times[0] + duration, times[-1] - duration, duration / 3)):
        if i % 128 == 0:
            _checkpoint(stop)
        value = t3_packets._measure_window(series, mid, duration, None)
        if value["state"] == "detected" and value["depth_ppm"] >= 300:
            dips.append(dict(value, mid_bjd=float(mid)))
    dips.sort(key=lambda row: -row["snr"])
    keep = []
    for dip in dips:
        mid = dip["mid_bjd"]
        if any(abs(mid - other["mid_bjd"]) < 1.5 * duration for other in keep):
            continue
        guards = _event_guards(lc, mid, duration, t3_packets._measure_window)
        keep.append({**dip, "catalog_matches": _nearest_catalog(mid, duration * 24, siblings), **guards})
        if len(keep) == 32:
            break
    return keep


def _clean_guards(row):
    return all(row[key]["state"] == "passed" for key in ("gap_sap", "scattered_light"))


def _catalog_phase_recovery(lc, event, row, siblings, series, start, end):
    """Test fixed discovery phase for a catalog orbit without asserting event identity."""
    period, epoch = _number(row.get("period_days")), _number(row.get("t0_bjd"))
    epoch_err, period_err = _number(row.get("epoch_err_days")), _number(row.get("period_err_days"))
    mid, duration_h, depth = (_number(event.get(key)) for key in ("mid_bjd", "duration_h", "depth_ppm"))
    result = {"state": "not_tested", "ambiguous_repeat": False, "trials": [],
              "note": "Needs an exact catalog ephemeris, uncertainties and a positive measured event."}
    if (period is None or period <= 0 or epoch is None or epoch_err is None or epoch_err < 0
            or period_err is None or period_err < 0 or mid is None or duration_h is None
            or duration_h <= 0 or depth is None or depth <= 0):
        return result
    duration = duration_h / 24
    catalog_duration = _number(row.get("duration_h"))
    if (duration >= 0.1 * period or catalog_duration is None or catalog_duration <= 0
            or catalog_duration / 24 >= 0.1 * period):
        result["note"] = "The discovery and catalog durations must be positive and below one tenth of the period."
        return result
    event_cycle = round((mid - epoch) / period)
    first = math.ceil((start - mid) / period)
    last = math.floor((end - mid) / period)
    truncated = last - first + 1 > 128
    result.update(state="inconclusive", period_days=period, phase=((mid - epoch) / period) % 1,
                  duration_days=duration, truncated=truncated,
                  note="Fixed discovery-phase windows assume its fitted duration; timing and catalog identity remain uncertain.")
    if truncated:
        result["note"] += " The 128-window budget was exceeded."
    for delta_cycle in range(first, min(last + 1, first + 128)):
        if delta_cycle == 0:
            continue
        predicted = mid + delta_cycle * period
        cycle = event_cycle + delta_cycle
        bound = epoch_err + max(abs(cycle), abs(event_cycle), abs(delta_cycle)) * period_err
        trial = {"cycle": cycle, "predicted_bjd_tdb": predicted, "forecast_sigma_bound_days": bound}
        if 3 * bound > duration / 2:
            result["trials"].append({**trial, "state": "uncertain_ephemeris"})
            continue
        primary = [{"toi": sibling["toi"], **assessment}
                   for sibling in siblings
                   if (assessment := _phase_assessment(predicted, sibling, 0, duration_h))["state"] != "clear"]
        if primary:
            result["trials"].append({**trial, "state": "primary_contamination", "catalog_primaries": primary})
            continue
        measurement = t3_packets._measure_window(series, predicted, duration, depth)
        trial.update(measurement)
        if measurement["state"] == "detected":
            guards = _event_guards(lc, predicted, duration, t3_packets._measure_window)
            trial["guards"] = guards
            background = _number(guards.get("scattered_light", {}).get("background_z"))
            trial["guarded_detection"] = (_clean_guards(guards) and background is not None and abs(background) < 3)
        result["trials"].append(trial)
    clean = sum(bool(trial.get("guarded_detection")) for trial in result["trials"])
    contradicted = any(trial["state"] in {"ruled_out", "inconsistent_dip"} for trial in result["trials"])
    result["clean_detections"] = clean
    result["ambiguous_repeat"] = clean >= 2 and not contradicted and not truncated
    if result["ambiguous_repeat"]:
        result["note"] += " Two guarded repeats at the catalog phase leave the source ambiguous."
    return result


def _catalog_recovery(lc, event, siblings, dips):
    """Measure predicted TOI primaries and look for repeats with a coherent phase shift."""
    series = _series(lc, "PDCSAP_FLUX")
    start, end = lc.t[lc.ok][[0, -1]]
    results = []
    for row in siblings:
        period, epoch, depth = row["period_days"], row["t0_bjd"], row["depth_ppm"]
        duration = (row.get("duration_h") or 2.5) / 24
        if not period or period <= duration or epoch is None:
            continue
        first = math.ceil((start - epoch) / period)
        stop = math.floor((end - epoch) / period) + 1
        trials = [dict(t3_packets._measure_window(series, epoch + k * period, duration, depth),
                       bjd_tdb=epoch + k * period) for k in range(first, min(stop, first + 512))]
        offsets = []
        for dip in dips:
            k = round((dip["mid_bjd"] - epoch) / period)
            shift = dip["mid_bjd"] - (epoch + k * period)
            if (_clean_guards(dip) and not dip["catalog_matches"] and depth and depth > 0
                    and 0.4 <= dip["depth_ppm"] / depth <= 2.5 and 1.5 * duration < abs(shift) <= 0.2 * period):
                offsets.append((k, shift))
        event_k = round((event["mid_bjd"] - epoch) / period)
        event_shift = event["mid_bjd"] - (epoch + event_k * period)
        matches = [(k, shift) for k, shift in offsets if abs(shift - event_shift) <= duration / 2]
        unique_cycles = {k for k, _ in matches}
        drift = (len(unique_cycles) >= 2 and first + 512 >= stop
                 and sum(v["state"] == "ruled_out" for v in trials) >= 2
                 and all(v["state"] != "detected" for v in trials)
                 and depth and 0.4 <= event["depth_ppm"] / depth <= 2.5)
        results.append({"toi": row["toi"], "trials": trials, "coherent_offset_days": event_shift if drift else None,
                        "shifted_cycles": sorted(unique_cycles), "truncated": first + 512 < stop,
                        "phase_diagnostic": _catalog_phase_recovery(lc, event, row, siblings, series, start, end),
                        "drift_candidate": bool(drift),
                        "identity_note": ("Coherent offset alone does not identify the discovery event with this TOI."
                                          if drift else None),
                        "state": "inconclusive" if drift else "passed" if any(
                            v["state"] == "detected" for v in trials) else "inconclusive"})
    return results


def analyze_sector(path, provenance, target, aliases, stop, *, loader=None):
    """Analyze and release one sector's calibrated arrays before the next download."""
    from .campaign.vet import sinusoidal_variability_guard

    if loader is not None:
        lc, header = loader(path, target, provenance["sector"])
    else:
        lc, header = _load_spoc(path, target, provenance["sector"])
    event, siblings = target["best_event"], target["catalog_tois"]
    dips = _sliding_boxes(lc, event, siblings, stop)
    _checkpoint(stop)
    variability = sinusoidal_variability_guard(lc, siblings)
    item = {**provenance, "mission": "TESS", "instrument": provenance.get("pipeline", "TESS SPOC 120-s"),
            "time_bjd_tdb": lc.t, "flux": lc.col["PDCSAP_FLUX"],
            "flux_err": lc.col.get("PDCSAP_FLUX_ERR"), "quality": getattr(lc, "analysis_quality", lc.q)}
    effective_aliases = aliases if event.get("period_eligible", True) else {"candidates": []}
    if not event.get("period_eligible", True):
        independent = {"ran": False, "state": "not_tested", "tested_epochs": [],
                       "note": "Discovery event is not period-eligible; held-out search ran period-blind."}
    elif provenance.get("pipeline") in {*_HLSP_LC, "TASOC", "CDIPS", "TGLC", "GSFC-ELEANOR-LITE", "PATHOS", "TESScut-FFI"} and event["duration_h"] * 3600 < 5 * header["cadence_s"]:
        independent = {"ran": False, "state": "not_tested", "tested_epochs": [],
                       "note": "The discovery duration spans fewer than five FFI cadences. "
                               "An exposure-integrated model is needed to compare depths."}
    else:
        independent = t3_packets.check_independent_sky(
            target, defining_events=[dict(event, fit=event)], period_aliases=effective_aliases,
            discovery_products=target["products"], discovery_sectors=target["used_sectors"],
            adapters={"MAST": [item]}, max_products=1,
        )
    for trial in independent["tested_epochs"]:
        if trial["state"] != "detected":
            continue
        mid = trial["predicted_bjd_tdb"]
        trial["guards"] = _event_guards(lc, mid, trial["duration_days"], t3_packets._measure_window)
        trial["catalog_matches"] = _nearest_catalog(mid, trial["duration_days"] * 24, siblings)
    from .t2_independent import phase_diagnostics

    if (event.get("period_eligible", True) and event.get("product") and event.get("mid_bjd")
            and header.get("cadence_s") and event["duration_h"] * 3600 >= 5 * header["cadence_s"]):
        periods = t3_packets._periods_for_event(effective_aliases, event["product"], event["mid_bjd"], event["duration_h"] / 24)
        shape = phase_diagnostics(lc, event, periods, t3_packets._measure_window, lambda: _checkpoint(stop))
    else:
        shape = {"state": "not_tested", "note": "Period-ineligible event, missing identity, or fewer than five cadences per duration."}
    return {**provenance, "headers": header, "time_standard": (
        "BJD_TDB (inferred from documented BTJD convention)" if "inferred" in header.get("time_scale", "") else "BJD_TDB"),
            "cadence_s": header.get("cadence_s", 120),
            "n_good": int(lc.ok.sum()), "sliding_dips": dips, "variability": variability,
            "catalog_recovery": _catalog_recovery(lc, event, siblings, dips), "independent": independent,
            "phase_diagnostics": shape}


def _held_out(target, aliases, scratch, options, stop, products):
    from .triage_gaia_hlsp import identity as gaia_identity

    results = []
    for product in products[:options.max_held_out_sectors]:
        attempts = []
        for candidate in [product, *product.get("alternatives", [])]:
            _checkpoint(stop)
            pid, sector = candidate["product_id"], candidate["sector"]
            spoc, hlsp, gaia = _LC_ID.fullmatch(pid), _hlsp_identity(pid), gaia_identity(pid)
            identity = hlsp[1:3] if hlsp else None
            if (gaia and candidate.get("tic") == target["tic"] and candidate.get("pipeline") == gaia[0]
                    and candidate.get("data_uri") == "mast:HLSP/" + gaia[-1]):
                identity = target["tic"], gaia[2]
            if spoc:
                identity = int(spoc[2]), int(spoc[1])
            if identity != (target["tic"], sector) or sector in target["used_sectors"]:
                attempts.append({**candidate, "error": "Product identity or sector conflicts with the discovery footprint"})
                continue
            path = scratch / pid
            provenance = {}
            try:
                provenance = _fetch_product(pid, path, MAX_LC_BYTES)
                _checkpoint(stop)
                result = analyze_sector(path, {**provenance, **candidate}, target, aliases, stop)
                if attempts:
                    result["previous_attempts"] = attempts
                results.append(result)
                break
            except NoUsablePhotometry as exc:
                attempts.append({**provenance, **candidate, "photometry_state": "not_tested", "reason": str(exc)})
            except (ImportError, OSError, RuntimeError, ValueError, KeyError) as exc:
                attempts.append({**provenance, **candidate, "error": f"{type(exc).__name__}: {exc}"})
            finally:
                if options.purge_scratch:
                    path.unlink(missing_ok=True)
        else:
            if attempts and all(a.get("photometry_state") == "not_tested" for a in attempts):
                results.append({**attempts[0], "reason": "no_usable_photometry", "attempts": attempts})
            else:
                results.append({**product, "error": "All selected products failed validation or retrieval",
                                "attempts": attempts})
    return results


def _held_out_decision(results, event):
    if any(row["state"] == "failed" for result in results for row in result.get("catalog_recovery", [])):
        return "closed_ephemeris_drift", False
    if any(row.get("drift_candidate") or row.get("phase_diagnostic", {}).get("ambiguous_repeat")
           for result in results for row in result.get("catalog_recovery", [])):
        # A coherent catalog-phase sequence leaves the discovery identity unresolved.
        return None, False
    clean, vetoed, _ = _held_out_periods(results, event)
    # A catalog collision in a repeat window alone does not identify the discovery dip.
    return None, bool(clean - vetoed)


def _held_out_periods(results, event):
    """Guarded held-out repeats, periods barred from repeating, and periods the data refute.

    ``vetoed`` also holds aliases whose only replication was an artifact or a
    truncated prediction; those bar a repeat but do not refute the alias.
    ``refuted`` holds only measured ruled-out or inconsistent windows.
    """
    vetoed = set()
    refuted = set()
    clean = set()
    for result in results:
        independent = result.get("independent", {})
        if independent.get("truncated_aliases"):
            vetoed.update(row["period_days"] for row in independent["truncated_aliases"])
        for trial in independent.get("tested_epochs", []):
            period = trial["period_days"]
            if trial["state"] in {"ruled_out", "inconsistent_dip"}:
                vetoed.add(period)
                refuted.add(period)
            if trial["state"] != "detected":
                continue
            guard = trial["guards"]
            if (trial["catalog_matches"] or result["variability"]["state"] != "passed"
                    or not _clean_guards(guard)):
                # An artifact in the held-out data invalidates this replication only.
                vetoed.add(period)
                continue
            duration = event["duration_h"] / 24
            if any(abs(dip["mid_bjd"] - trial["predicted_bjd_tdb"]) <= duration / 2 and _clean_guards(dip)
                   for dip in result["sliding_dips"]):
                clean.add(period)
    return clean, vetoed, refuted


def _gaia_field(target, event, out):
    """Fetch a bounded Gaia DR3 census, trying ESA then the GAVO DR3 mirror."""
    from urllib.parse import urlencode

    from .throttle import wait as throttle

    ra, dec = _number(target.get("ra_deg")), _number(target.get("dec_deg"))
    if ra is None or dec is None or not (0 <= ra < 360 and -90 <= dec <= 90):
        return None
    center = f"POINT('ICRS',{ra:.9f},{dec:.9f})"
    endpoints = (("https://gea.esac.esa.int/tap-server/tap/sync", "gaiadr3.gaia_source"),
                 ("https://dc.g-vo.org/tap/sync", "gaia.dr3lite"))
    attempts = []
    receipt_path = out / "gaia_dr3.receipt.json"
    record = {"archive": "Gaia DR3", "reference_epoch": "J2016.0", "frame": "ICRS",
              "query_center": {"ra_deg": ra, "dec_deg": dec, "epoch": target.get("epoch")},
              "radius_deg": 0.017, "row_limit": 100, "byte_limit": 1024**2,
              "identity_note": "A positional association is provisional without an exact Gaia identifier.",
              "attempts": attempts}
    for endpoint, table in endpoints:
        query = (
            "SELECT TOP 100 source_id,ra,dec,pmra,pmdec,phot_g_mean_mag AS g, "
            f"DISTANCE(POINT('ICRS',ra,dec),{center}) AS separation "
            f"FROM {table} WHERE 1=CONTAINS(POINT('ICRS',ra,dec),"
            f"CIRCLE('ICRS',{ra:.9f},{dec:.9f},0.017)) ORDER BY separation"
        )
        url = f"{endpoint}?{urlencode({'REQUEST': 'doQuery', 'LANG': 'ADQL', 'FORMAT': 'csv', 'QUERY': query})}"
        attempt = {"endpoint": endpoint, "table": table, "query": query, "retrieved_utc": now_utc()}
        attempts.append(attempt)
        try:
            throttle(endpoint)
            with urlopen(url, timeout=25) as response:
                attempt["http_status"] = getattr(response, "status", None)
                attempt["http_date"] = getattr(response, "headers", {}).get("Date")
                body = response.read(1024**2 + 1)
            attempt.update(bytes_read=len(body), body_sha256=hashlib.sha256(body).hexdigest(),
                           body_complete=len(body) <= 1024**2)
            if len(body) > 1024**2:
                raise ValueError("Gaia census exceeds its byte cap")
            text = body.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text))
            if not {"source_id", "separation", "ra", "dec", "pmra", "pmdec"} <= set(reader.fieldnames or ()):
                raise ValueError("Invalid Gaia census response")
            rows = list(reader)
            if len(rows) > 100:
                raise ValueError("Gaia census exceeds its row cap")
            seen = set()
            for row in rows:
                sid = str(row.get("source_id") or "")
                row_ra, row_dec, separation = (_number(row.get(key)) for key in ("ra", "dec", "separation"))
                if (not re.fullmatch(r"[0-9]+", sid) or sid in seen or row_ra is None or row_dec is None
                        or separation is None or not (0 <= row_ra < 360 and -90 <= row_dec <= 90)
                        or not 0 <= separation <= 0.01701):
                    raise ValueError("Invalid Gaia census row")
                seen.add(sid)
                # Recompute angular distance for identity rather than trusting the server's ordering.
                row["_separation_arcsec"] = sep_arcsec(ra, dec, row_ra, row_dec)
                if row["_separation_arcsec"] > 0.01701 * 3600:
                    raise ValueError("Gaia census row outside the query cone")
            rows.sort(key=lambda row: (row["_separation_arcsec"], int(row["source_id"])))
            attempt.update(status="ok", rows=len(rows))
            record.update(endpoint=endpoint, query=query, retrieved_utc=attempt["retrieved_utc"])
            if not rows or len(rows) >= 100:
                record["status"] = "inconclusive_empty_or_row_limit"
                atomic_write_json(receipt_path, record)
                return None
            known = str(target.get("source_row", {}).get("gaia_dr3_id") or "").strip()
            primary = next((row for row in rows if row["source_id"] == known), None) if known else rows[0]
            if (primary is None or primary["_separation_arcsec"] > 3
                    or (not known and len(rows) > 1 and rows[1]["_separation_arcsec"] < 3)):
                record["status"] = "inconclusive_identity"
                atomic_write_json(receipt_path, record)
                return None
            field = out / "gaia_dr3.csv"
            atomic_write_text(field, text)
            record.update(status="ok", sha256=sha256_file(field), target_gaia=primary["source_id"],
                          target_separation_arcsec=primary["_separation_arcsec"],
                          match_method="exact Gaia DR3 ID and position" if known else "unique position within 3 arcsec")
            atomic_write_json(receipt_path, record)
            event["gaia_neighbours"] = {"state": "done", "target_gaia": primary["source_id"],
                                        "source_file": field.name,
                                        "neighbours": [{"source_id": row["source_id"]} for row in rows if row is not primary]}
            return field
        except (OSError, RuntimeError, ValueError, UnicodeError, csv.Error) as exc:
            attempt.update(status="error", error=f"{type(exc).__name__}: {exc}")
            atomic_write_json(receipt_path, record)
    raise OSError("Gaia DR3 census unavailable from both ESA and GAVO; see gaia_dr3.receipt.json")


def _gaia_dr4_alias_check(target, event, aliases, held, census):
    """Map the target to Gaia DR4, record catalogue context and test surviving aliases on DR4 epochs."""
    dr3 = (str(target.get("source_row", {}).get("gaia_dr3_id") or "").strip()
           or str((census or {}).get("target_gaia") or (event.get("gaia_neighbours") or {}).get("target_gaia") or ""))
    identity = triage_gaia_dr4.dr4_identity(dr3)
    record = {"identity": identity, "state": identity["state"]}
    if identity["state"] != "passed":
        record["retryable"] = bool(identity.get("retryable"))
        return record
    record["context"] = triage_gaia_dr4.dr4_context(identity["dr4_source_id"])
    _, _, refuted = _held_out_periods(held, event) if held else (set(), set(), set())
    rows = [row for row in triage_gaia_dr4.alias_rows_for_event(
                aliases, event["product"], event["mid_bjd"], event["duration_h"] / 24)
            if row["period_days"] not in refuted]
    record["tess_refuted_periods"] = sorted(refuted)
    if not rows:
        record.update(state="not_tested", note="No allowed alias with a divisor survives the TESS checks.")
        return record
    photometry = triage_gaia_dr4.fetch_epoch_photometry(identity["dr4_source_id"])
    record["photometry"] = {k: v for k, v in photometry.items() if k not in ("time_bjd_tdb", "flux")}
    if photometry["state"] != "passed":
        record.update(state=photometry["state"], retryable=bool(photometry.get("retryable")))
        return record
    test = triage_gaia_dr4.alias_window_test(
        photometry["time_bjd_tdb"], photometry["flux"], event_bjd=event["mid_bjd"],
        duration_days=event["duration_h"] / 24, depth_ppm=event["depth_ppm"], aliases=rows)
    record.update(alias_test=test, state=test["state"])
    return record


def _crowding_census(target, event, out):
    """Reuse the PRF Gaia census or fetch one, then count sources able to mimic the event depth."""
    field = out / "gaia_dr3.csv"
    census = dict(event.get("gaia_neighbours") or {})
    if not (field.is_file() and census.get("target_gaia")):
        census_event = {}
        if _gaia_field(target, census_event, out) is None:
            return {"state": "inconclusive", "note": "Gaia census identity or row-count check failed; see gaia_dr3.receipt.json."}
        census = census_event.get("gaia_neighbours") or {}
    result = triage_gates.crowding_from_census(field, census.get("target_gaia"), event.get("depth_ppm"))
    result.update(source_file=field.name, source_sha256=sha256_file(field), target_gaia=census.get("target_gaia"))
    return result


def _validated_wcs_bound(stage, vetted, product_id, event_bjd, product_sha256):
    """Verify a source-bound, externally vetted astrometry measurement in the T2 inputs.

    The descriptor lives in the input-hashed vetting event. Its bounded JSON
    evidence file must match its digest and bind to this TPF and event epoch.
    """
    from urllib.parse import urlsplit

    descriptor = (vetted.get("difference_image") or {}).get("astrometry_validation") or {}
    try:
        rel, digest = descriptor["path"], descriptor["sha256"]
        if not isinstance(rel, str) or not re.fullmatch(r"[a-f0-9]{64}", str(digest)):
            return None
        stage = Path(stage).resolve()
        path = (stage / rel).resolve()
        if not path.is_relative_to(stage) or not path.is_file() or path.stat().st_size > 65536:
            return None
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            return None
        evidence = json.loads(raw)
        if not isinstance(evidence, dict):
            return None
        bound = _number(evidence.get("upper_bound_pix"))
        epoch = _number(evidence.get("event_bjd_tdb"))
        confidence = _number(evidence.get("confidence"))
        url = urlsplit(evidence.get("source_url", ""))
        if (evidence.get("kind") != "measured" or evidence.get("tpf_product_id") != product_id
                or not re.fullmatch(r"[a-f0-9]{64}", str(product_sha256))
                or evidence.get("tpf_sha256") != product_sha256 or epoch is None or abs(epoch - event_bjd) > 1e-7 or bound is None or bound <= 0
                or confidence is None or not .9973 <= confidence < 1
                or evidence.get("independent_astrometric_solution") is not True
                or evidence.get("includes_wcs_systematics") is not True
                or evidence.get("includes_proper_motion_uncertainty") is not True
                or url.scheme != "https" or not url.hostname or url.username or url.password
                or not all(isinstance(evidence.get(k), str) and evidence[k].strip()
                           for k in ("provider", "method", "solution_id", "source_product_id"))):
            return None
        provenance = {key: evidence[key] for key in ("provider", "source_url", "method", "solution_id", "source_product_id")}
        provenance.update(kind="measured", product_id=product_id, product_sha256=product_sha256,
                          event_bjd_tdb=epoch, confidence=confidence, evidence_sha256=digest)
        return {"wcs_error_bound_pix": bound, "wcs_error_provenance": provenance}
    except (OSError, KeyError, TypeError, ValueError, UnicodeError):
        return None


def _load_gaia_neighbors_from_csv(path: Path) -> list[dict]:
    """Read projected Gaia neighbor coordinates and proper motions from gaia_dr3.csv."""
    neighbors = []
    with path.open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            sid = str(row.get("source_id") or "").strip()
            ra = _number(row.get("ra"))
            dec = _number(row.get("dec"))
            if not sid or ra is None or dec is None:
                continue
            neighbors.append({
                "source_id": sid,
                "ra_deg": ra,
                "dec_deg": dec,
                "pmra": _number(row.get("pmra")) or 0.0,
                "pmdec": _number(row.get("pmdec")) or 0.0,
                "phot_g_mean_mag": _number(row.get("g")),
                "epoch": 2016.0,
            })
    return neighbors


def _prf_fit(root, target, event, out, scratch, options, stop):
    import numpy as np

    from .analysis.prf import fit_deficit, source_model
    from .cloud_diagnostics import _prf as profile_packet

    pid = event.get("product")
    match = _LC_ID.fullmatch(pid or "")
    has_spoc = bool(match and int(match[2]) == target["tic"])
    can_tesscut = bool(
        options.use_tesscut
        and _number(target.get("ra_deg")) is not None
        and _number(target.get("dec_deg")) is not None
    )
    if not has_spoc and not can_tesscut:
        return {"state": "not_tested", "note": "No exact SPOC TPF identity or sky coordinates for PRF fit."}

    input_errors = []
    deterministic_notes = []
    baseline_inputs = {}
    used_source_kind = ["spoc_tpf"]

    def load_pixels(tgt, vetted):
        _checkpoint(stop)
        vetted = dict(vetted)
        gaia_path = (vetted.get("gaia_neighbours") or {}).get("source_file")
        census = (root / gaia_path).resolve() if gaia_path else None
        use_census = census and census.is_relative_to(root.resolve()) and census.is_file()
        pixels = None
        try:
            if not use_census and _gaia_field(target, vetted, out) is None:
                return None
            gaia_id = (vetted.get("gaia_neighbours") or {}).get("target_gaia")
            if gaia_id:
                from .t2_independent import gaia_quality
                from .throttle import wait as throttle

                throttle("https://gaia.aip.de/tap/sync")
                quality = gaia_quality(gaia_id, urlopen, now_utc())
                atomic_write_json(out / "gaia_dr3_quality.receipt.json", quality)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            input_errors.append(f"{type(exc).__name__}: {exc}")
            return None

        if has_spoc:
            product = pid.replace("_lc.fits", "_tp.fits")
            path = scratch / product
            try:
                rec = _fetch_product(product, path, MAX_PRF_BYTES)
                _checkpoint(stop)
                pixels = t3_packets._tpf_inputs(root if use_census else out, path, tgt, vetted, dict(rec, id=product))
                if pixels:
                    pixels["provenance"]["url"] = rec["url"]
                    baseline_inputs.update(baseline=pixels.get("baseline"), target_gaia=gaia_id,
                                           localization=vetted.get("difference_image") or {})
                    wcs = _validated_wcs_bound(target["stage"], vetted, product, event["mid_bjd"], rec.get("sha256"))
                    if wcs:
                        baseline_inputs.update(wcs)
                    used_source_kind[0] = "spoc_tpf"
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                input_errors.append(f"{type(exc).__name__}: {exc}")
            finally:
                if options.purge_scratch:
                    path.unlink(missing_ok=True)

        if pixels is None and can_tesscut:
            sector = _sector(pid) or (target.get("used_sectors") or [None])[0]
            if sector is None:
                sec_res = triage_tesscut.query_tesscut_sectors(target["ra_deg"], target["dec_deg"])
                if sec_res.get("sectors"):
                    sector = sec_res["sectors"][0]
            if sector is not None:
                cutout = triage_tesscut.fetch_tesscut_cutout(
                    target["ra_deg"], target["dec_deg"], sector, scratch / "tesscut",
                )
                if cutout.get("state") == "passed":
                    gaia_csv = census if use_census else (out / "gaia_dr3.csv")
                    gaia_neighbors = _load_gaia_neighbors_from_csv(gaia_csv) if gaia_csv.is_file() else []
                    # Exclude primary target from neighbor list if matched.
                    if gaia_id:
                        gaia_neighbors = [n for n in gaia_neighbors if n["source_id"] != str(gaia_id)]
                    try:
                        tess_pixels = triage_tesscut.extract_tesscut_prf_inputs(
                            cutout["path"], tgt, event, gaia_neighbors, provenance=cutout,
                        )
                        if len(tess_pixels.get("positions", {})) >= 2:
                            pixels = tess_pixels
                            baseline_inputs.update(
                                baseline=pixels.get("baseline"),
                                target_gaia=gaia_id,
                                localization=pixels.get("localization") or {},
                            )
                            wcs = _validated_wcs_bound(
                                target["stage"], vetted, cutout["product_id"], event["mid_bjd"], cutout.get("sha256"),
                            )
                            if wcs:
                                baseline_inputs.update(wcs)
                            used_source_kind[0] = "tesscut_ffi"
                            input_errors.clear()
                            deterministic_notes.clear()
                        else:
                            input_errors.clear()
                            deterministic_notes.append("TESScut cutout lacks a projected Gaia neighbor for PRF comparison.")
                    except ValueError as exc:
                        # Deterministic pixel/cadence/coordinate limitations are not retryable archive errors.
                        input_errors.clear()
                        deterministic_notes.append(f"{type(exc).__name__}: {exc}")
                    except (OSError, RuntimeError) as exc:
                        input_errors.append(f"{type(exc).__name__}: {exc}")
                    finally:
                        if options.purge_scratch and cutout.get("path"):
                            Path(cutout["path"]).unlink(missing_ok=True)
                elif cutout.get("error"):
                    err_text = str(cutout["error"])
                    if err_text.startswith("ValueError:"):
                        input_errors.clear()
                        deterministic_notes.append(err_text)
                    else:
                        input_errors.append(err_text)
        return pixels

    def load_calibration(_, vetted, pixels):
        calibration = vetted.get("prf_calibration")
        if calibration is not None or not pixels.get("detector"):
            return calibration
        _checkpoint(stop)
        try:
            return t3_packets._mast_prf(pixels["detector"])
        except OSError as exc:
            input_errors.append(f"{type(exc).__name__}: {exc}")
            return None

    definition = {**target, "defining_events": {event["label"]: event["mid_bjd"]}}
    built = t3_packets.build_prf_packet_from_stage(
        out, Path(target["stage"]), out, target=definition, tpf_loader=load_pixels, prf_loader=load_calibration,
    )
    if not built["built"]:
        note = input_errors[0] if input_errors else (deterministic_notes[0] if deterministic_notes else built["reason"])
        return {"state": "not_tested", "note": note,
                "retryable": bool(input_errors)}
    packet = built["packet"]
    result = profile_packet(out, packet, definition)
    if not result["ran"]:
        return {**result, "packet": packet, "source_kind": used_source_kind[0]}
    # Cross-check the single-source result against a positive deficit with an
    # additive background plane and the same registration and model floors.
    with np.load(out / packet["path"], allow_pickle=False) as data:
        diff, sigma, prf = (data[k] for k in ("difference", "sigma", "prf"))
    y, x = np.indices(diff.shape, dtype=float)
    plane = [np.ones_like(diff), x - x.mean(), y - y.mean()]
    models = {
        name: [source_model(prf, diff.shape, x0 + dx, y0 + dy) for dx, dy in packet["shifts"]]
        for name, (x0, y0) in packet["positions"].items()
    }
    profiled = {}
    for floor in packet["floors"]:
        _checkpoint(stop)
        base = fit_deficit(diff, sigma, plane, floor=floor)["chi2"]
        scores = {}
        for name, templates in models.items():
            fits = [fit_deficit(diff, sigma, [*plane, model], floor=floor) for model in templates]
            scores[name] = min((fit["chi2"] for fit in fits if fit["amplitudes"][-1] > 0), default=base)
        profiled[str(floor)] = {"chi2": scores, "background_only_chi2": base,
                                "best": min(scores, key=scores.get)}
    report = {**result, "packet": packet, "planar_background": profiled, "source_kind": used_source_kind[0]}
    if _prf_disposition(report, target["name"]) == "neighbor_preferred":
        from .analysis.prf import neighbor_flux_budget

        winner = next(iter(profiled.values()))["best"]
        assignment = _neighbor_association(packet, target, winner, baseline_inputs)
        report["neighbor_association"] = assignment
        if baseline_inputs.get("baseline") is not None:
            report["neighbor_flux_budget"] = neighbor_flux_budget(
                baseline_inputs["baseline"], diff, sigma, models, plane, winner, packet["floors"])
    return report


def _neighbor_association(packet, target, winner, inputs):
    """Check source identity and centroid with an explicit measured WCS error bound."""
    claimed = str((target.get("source_row") or {}).get("gaia_dr3_id") or "").strip()
    result = {"state": "inconclusive", "winner": winner, "target_gaia": inputs.get("target_gaia"),
              "note": "Centroid and PRF use the same pixel data; this is not an independent observation."}
    matched = re.fullmatch(r"Gaia DR3 ([0-9]+)", str(winner))
    if (not re.fullmatch(r"[0-9]+", claimed) or claimed != str(inputs.get("target_gaia"))
            or not matched or matched[1] == claimed):
        return dict(result, reason="distinct exact Gaia DR3 target and neighbor identities required")
    positions = packet.get("positions")
    target_name = target.get("name")
    if not isinstance(positions, dict) or target_name not in positions or winner not in positions:
        return dict(result, reason="the target and named neighbor must both be in the fitted field")
    shifts = packet.get("shifts")
    loc = inputs.get("localization") or {}
    centroid, errors = loc.get("diff_centroid_xy"), loc.get("bootstrap_sigma_pix")
    def vector(v):
        return (isinstance(v, (list, tuple)) and len(v) == 2
                and all(_number(x) is not None for x in v))
    if loc.get("state") != "done" or not vector(centroid) or not vector(errors):
        return dict(result, reason="difference centroid or its bootstrap errors are unavailable")
    centroid = [float(x) for x in centroid]
    errors = [float(x) for x in errors]
    if min(errors) <= 0 or not isinstance(shifts, (list, tuple)) or not shifts or not all(vector(v) for v in shifts):
        return dict(result, reason="invalid centroid uncertainty or registration grid")
    if not all(vector(xy) for xy in positions.values()):
        return dict(result, reason="invalid projected source positions")
    wcs_bound = _number(inputs.get("wcs_error_bound_pix"))
    wcs_provenance = inputs.get("wcs_error_provenance")
    source = packet.get("provenance") or {}
    wcs_epoch = _number(wcs_provenance.get("event_bjd_tdb")) if isinstance(wcs_provenance, dict) else None
    event_epoch = _number(packet.get("event_bjd"))
    if (wcs_bound is None or wcs_bound <= 0 or not isinstance(wcs_provenance, dict)
            or wcs_provenance.get("kind") != "measured" or not source.get("product_id")
            or wcs_provenance.get("product_id") != source.get("product_id")
            or not re.fullmatch(r"[a-f0-9]{64}", str(source.get("sha256") or ""))
            or wcs_provenance.get("product_sha256") != source.get("sha256")
            or not re.fullmatch(r"[a-f0-9]{64}", str(wcs_provenance.get("evidence_sha256") or ""))
            or wcs_epoch is None or event_epoch is None or abs(wcs_epoch - event_epoch) > 1e-7
            or not all(wcs_provenance.get(k) for k in ("provider", "source_url", "method", "solution_id", "source_product_id"))):
        return dict(result, reason="source-bound measured WCS and proper-motion error bound is unavailable")
    uncertainty = math.hypot(*errors) + max(math.hypot(*(float(x) for x in shift)) for shift in shifts) + wcs_bound
    distances = {name: math.dist(centroid, [float(x) for x in xy]) for name, xy in positions.items()}
    competitors = [d for name, d in distances.items() if name != winner]
    if competitors and distances[winner] <= uncertainty and min(competitors) > 3 * uncertainty:
        result["state"] = "passed"
    return dict(result, centroid_xy=centroid, bootstrap_sigma_pix=errors, error_bound_pix=uncertainty,
                wcs_error_bound_pix=wcs_bound, wcs_error_provenance=wcs_provenance, source_distances_pix=distances)


def _prf_disposition(prf, name):
    """Use a stable preference across model floors as a diagnostic for a neighbor."""
    profile = prf.get("result", {})
    single_source = list(profile.get("per_floor", {}).values())
    planar = list(prf.get("planar_background", {}).values())
    floors = [*single_source, *planar]
    winners = {floor["best"] for floor in floors}
    if len(single_source) < 2 or len(planar) < 2 or len(winners) != 1 or profile.get("preference_flips"):
        return "inconclusive"
    winner = next(iter(winners))
    if any(f["background_only_chi2"] - f["chi2"][winner] < 25 for f in planar):
        return "inconclusive"
    if winner != name and all(f["chi2"][name] - f["chi2"][winner] >= 25 for f in floors):
        return "neighbor_preferred"
    if winner == name and all(min(v for source, v in f["chi2"].items() if source != name)
                              - f["chi2"][name] >= 25 for f in floors):
        return "target_preferred"
    return "inconclusive"


def _supports_variability(results, event):
    """Require the discovery warning and a repeat at the same modulation timescale."""
    if event["checks"]["variability"] != "failed":
        return False
    for result in results:
        variability = result.get("variability", {})
        modulation = variability.get("peak_period_days")
        if variability.get("state") != "failed" or not modulation:
            continue
        for trial in result["independent"]["tested_epochs"]:
            if trial["state"] == "detected" and any(
                abs(trial["period_days"] - period) <= 0.03 * period for period in (modulation, modulation / 2)
            ):
                return True
    return False


def _tesscut_held_out(target, aliases, scratch, options, stop, sectors):
    """Fetch and analyze unsearched TESScut FFI cutout light curves up to max_held_out_sectors."""
    results = []
    for sector in sectors:
        _checkpoint(stop)
        cutout = triage_tesscut.fetch_tesscut_cutout(
            target["ra_deg"], target["dec_deg"], sector, scratch / "tesscut_lc",
        )
        if cutout.get("state") != "passed":
            err_msg = str(cutout.get("error") or "TESScut cutout retrieval failed")
            if err_msg.startswith("ValueError:"):
                results.append({
                    "sector": sector,
                    "pipeline": "TESScut-FFI",
                    "source_kind": "tesscut_ffi",
                    "product_id": cutout.get("product_id") or f"tesscut-s{int(sector):04d}",
                    "archive": "MAST-TESScut",
                    "photometry_state": "not_tested",
                    "reason": "no_usable_photometry",
                    "note": err_msg,
                })
            else:
                results.append({
                    "sector": sector,
                    "pipeline": "TESScut-FFI",
                    "source_kind": "tesscut_ffi",
                    "product_id": cutout.get("product_id") or f"tesscut-s{int(sector):04d}",
                    "archive": "MAST-TESScut",
                    "error": err_msg,
                })
            continue
        path = Path(cutout["path"])
        prov = {
            "product_id": cutout["product_id"],
            "pipeline": "TESScut-FFI",
            "sector": int(sector),
            "archive": cutout.get("archive", "MAST-TESScut"),
            "url": cutout.get("url"),
            "sha256": cutout.get("sha256"),
            "retrieved_utc": cutout.get("retrieved_utc"),
            "source_kind": "tesscut_ffi",
        }
        try:
            def _load_cutout(p, tgt, sec, *, _prov=prov):
                return triage_tesscut.extract_tesscut_lightcurve(p, tgt, sec, provenance=_prov)

            res = analyze_sector(path, prov, target, aliases, stop, loader=_load_cutout)
            results.append(res)
        except ValueError as exc:
            # Deterministic insufficient/unusable cadence or bounds error yields no usable photometry.
            results.append({
                **prov,
                "photometry_state": "not_tested",
                "reason": "no_usable_photometry",
                "note": str(exc),
            })
        except (ImportError, OSError, RuntimeError, KeyError) as exc:
            results.append({**prov, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            if options.purge_scratch:
                path.unlink(missing_ok=True)
    return results


def _stage_b(target, aliases, scratch, options, stop):
    event = target["best_event"]
    products = target["held_out_products"]
    hlsp = {"state": "not_tested"}
    search = {"availability": "not_tested", "hlsp": hlsp, "indexed_unused_sectors": len(products)}
    if not event:
        search["reason"] = "no_defining_event"
    elif event["closure"]:
        search["reason"] = "discovery_event_closed"
    elif event["depth_ppm"] <= 0:
        search["reason"] = "nonpositive_discovery_depth"
    elif not event.get("period_eligible", True) and not options.exhaustive:
        search["reason"] = "discovery_artifact_warning"
    elif not target["follow_held_out"] or not options.max_held_out_sectors:
        search["reason"] = "outside_followup_budget"
    elif not target["tic"] or not target.get("discovery_footprint_complete", bool(target["used_sectors"])):
        search["reason"] = "missing_identity_or_discovery_footprint"
    else:
        if not products and options.use_hlsp:
            try:
                products = _discover_hlsp(target, hlsp)
            except (ImportError, KeyError, OSError, RuntimeError, ValueError) as exc:
                hlsp.update(error=f"{type(exc).__name__}: {exc}")
                search["reason"] = "archive_lookup_error"
                return [], search
        if not products and options.use_hlsp:
            extended = search["extended_hlsp"] = {"state": "not_tested"}
            try:
                products = _discover_extended_hlsp(target, extended)
            except (ImportError, KeyError, OSError, RuntimeError, ValueError) as exc:
                extended.update(error=f"{type(exc).__name__}: {exc}")
                search["reason"] = "archive_lookup_error"
                return [], search
        held = []
        if products:
            held = _held_out(target, aliases, scratch, options, stop, products)

        remaining_budget = options.max_held_out_sectors - len(held)
        if (options.use_tesscut and remaining_budget > 0
                and _number(target.get("ra_deg")) is not None
                and _number(target.get("dec_deg")) is not None):
            tesscut_sec_res = triage_tesscut.query_tesscut_sectors(target["ra_deg"], target["dec_deg"])
            search["tesscut_sectors"] = tesscut_sec_res
            if tesscut_sec_res.get("state") == "passed":
                already_searched = set(target.get("used_sectors") or [])
                already_searched.update(
                    item["sector"] for item in held if isinstance(item.get("sector"), int)
                )
                unused_tesscut = sorted(
                    {int(s) for s in tesscut_sec_res.get("sectors", []) if isinstance(s, int)}
                    - already_searched
                )
                search["tesscut_unused_sectors"] = unused_tesscut
                if unused_tesscut:
                    tesscut_held = _tesscut_held_out(
                        target, aliases, scratch, options, stop, unused_tesscut[:remaining_budget],
                    )
                    held.extend(tesscut_held)
                    searched_after = already_searched | {
                        item["sector"] for item in tesscut_held
                        if isinstance(item.get("sector"), int) and "error" not in item
                    }
                    search["tesscut_unused_sectors"] = sorted(
                        {int(s) for s in tesscut_sec_res.get("sectors", []) if isinstance(s, int)}
                        - searched_after
                    )
            elif tesscut_sec_res.get("error"):
                search["reason"] = "archive_lookup_error"
                return held, search

        if held:
            search["availability"] = "available"
            return held, search
        if search.get("extended_hlsp", {}).get("unvalidated"):
            search.update(availability="not_tested", reason="unvalidated_extended_products")
        else:
            search.update(availability="no_independent_data", reason="no_unused_sector_in_sources_searched")
    return [], search


def _load_discovery_lc_cached(product_id, sector, target, scratch, cache, purge_scratch):
    """Fetch and load a discovery LC once per product ID across Stage A+ checks."""
    if product_id in cache:
        return cache[product_id]
    sec = sector if sector is not None else _sector(product_id)
    if sec is None:
        used = target.get("used_sectors") or []
        if len(used) == 1:
            sec = used[0]
    if sec is None:
        return None
    dest = scratch / product_id
    try:
        prov = _fetch_product(product_id, dest, MAX_LC_BYTES)
        lc, _meta = _load_spoc(dest, target, sec)
        prov["sector"] = sec
        cache[product_id] = (lc, prov)
        return lc, prov
    finally:
        if purge_scratch:
            dest.unlink(missing_ok=True)


def _event_order(ev):
    """Open, positive, period-eligible, best-bucket, clean, high-S/N events first."""
    return (ev.get("closure") is not None, (ev.get("depth_ppm") or 0) <= 0, not ev.get("period_eligible", True),
            BUCKETS.index(ev.get("bucket", "ARTIFACT_OR_WEAK")), not ev.get("clean_null", False),
            -(ev.get("snr") or 0.0), ev.get("mid_bjd") or 0.0, ev.get("label") or "")


def _apply_closure_rules(target, options, lc_loader):
    """Closure rules 1, 3 and 4 (approved 2026-12-09); rule 2 lives in ``triage_ephemeris``.

    1. Close dips that refit one catalogue TOI ephemeris landing on its catalogue epoch.
    3. Close an open dip that duplicates a closed event on the same light curve.
    4. Run the discovery artifact guard on every other open positive dip that has none,
       and re-derive its bucket from the measured checks.
    Rules 1 and 3 run again after rule 4 can reorder events. Every rule only closes
    events or fills checks the screen left untested.
    """
    receipt = {"version": CLOSURE_RULES}
    refit = triage_closure.self_refit_closures(target["events"], target.get("catalog_tois"))
    receipt["self_refit"] = refit
    events = triage_closure.apply_closures(target["events"], refit["closures"])
    events, inherited = triage_closure.inherit_closures(events)
    receipt["inherited"] = inherited
    guarded = []
    best_key = None
    events.sort(key=_event_order)
    if events:
        best_key = (events[0].get("label"), events[0].get("product"))
    for i, ev in enumerate(events):
        checks = ev.get("checks") or {}
        if (ev.get("closure") or (ev.get("depth_ppm") or 0) <= 0 or not ev.get("product")
                or not ev.get("duration_h") or ev.get("mid_bjd") is None
                or (ev.get("label"), ev.get("product")) == best_key
                or any(checks.get(key) not in (None, "not_tested") for key in GUARD_CHECKS)):
            continue
        row = {"label": ev.get("label"), "product": ev["product"], "mid_bjd": ev["mid_bjd"]}
        try:
            loaded = lc_loader(ev["product"], _sector(ev["product"]), target)
            if loaded is None:
                guarded.append(dict(row, states={}, note="Discovery light curve unavailable for this product."))
                continue
            guard = _discovery_guard(loaded[0], ev, seed=int(target.get("tic") or 0) % 2**31,
                                     target=target, rule=options.background_rule)
        except (OSError, RuntimeError, ValueError) as exc:
            guarded.append(dict(row, states={}, error=f"{type(exc).__name__}: {exc}"))
            continue
        filled = dict(checks)
        for key, state in guard["states"].items():
            if filled.get(key) in (None, "not_tested"):
                filled[key] = state
        bucket = triage_gates.rederive_bucket(
            frozen_bucket=ev.get("bucket", "ARTIFACT_OR_WEAK"), snr=ev.get("snr"),
            localization=ev.get("localization") or "not_tested", checks=filled,
            null_exceed=ev.get("null_exceed"), null_covered=ev.get("null_covered"))
        failed = any(filled.get(key) == "failed" for key in ("gap", "scattered_light"))
        events[i] = dict(ev, checks=filled, bucket=bucket,
                         period_eligible=bool(ev.get("period_eligible", True) and not failed))
        guarded.append(dict(row, states=guard["states"], bucket=bucket, sha256=loaded[1].get("sha256")))
    receipt["screen_dip_guards"] = guarded
    events, inherited_after = triage_closure.inherit_closures(events)
    receipt["inherited"] += inherited_after
    events.sort(key=_event_order)
    if events:
        target.update(events=events, best_event=events[0], bucket=events[0]["bucket"])
    receipt["closed_events"] = len(refit["closures"]) + len(receipt["inherited"])
    return receipt


def _sg1_known_events(target, scratch, shared_external_cache):
    """Open positive events whose mid-time lies inside a same-TIC TOI transit on its SG1-refit ephemeris.

    One stale catalogue period displaces every transit of the known planet by the same drift, so each
    of them can survive the catalogue comparison as a residual event (TOI-2648.01: six events 9-19 min
    from the refit transits). The ExoFOP receipt and SG1 tables share the external-archive caches.
    """
    try:
        receipt = triage_external.query_exofop_target(target["tic"], scratch / "external_cache")
        if receipt.get("state") != "passed":
            return []
        best = target["best_event"] or {}
        sg1 = triage_sg1.review(event={k: best.get(k) for k in ("mid_bjd", "duration_h", "depth_ppm")},
                                exofop_receipt=receipt,
                                cache_dir=(shared_external_cache or scratch / "external_cache") / "sg1")
    except (OSError, RuntimeError, ValueError):
        return []
    matches = []
    for eph in sg1.get("ephemerides", []):
        refit = eph.get("refit") or {}
        if refit.get("state") != "passed" or not eph.get("duration_h"):
            continue
        for ev in target["events"]:
            if ev["closure"] or ev["depth_ppm"] <= 0 or not ev.get("period_eligible", True) or ev.get("mid_bjd") is None:
                continue
            verdict = triage_sg1.assess_event(refit, event_bjd=ev["mid_bjd"], event_duration_h=ev.get("duration_h") or 0.0,
                                              toi_duration_h=eph["duration_h"])
            if verdict["state"] == "match":
                matches.append({"label": ev["label"], "product": ev["product"], "mid_bjd": ev["mid_bjd"],
                                "toi": eph["toi"], "residual_min": verdict["residual_days"] * 1440,
                                "forecast_sigma_min": verdict["forecast_sigma_days"] * 1440})
    return matches


def _triage_target(root, target, cycle, out, scratch, options, stop, emit, catalog_receipt, *,
                   shared_external_cache=None):
    _checkpoint(stop)
    emit("triage_gate")
    target = dict(target)
    stage = Path(target["stage"])
    current_inputs = _source_inputs(stage)
    # An older frozen inventory did not read the optional pointing census.
    if "discovery_forensics" not in target and "event_census.json" not in target["inputs"]:
        current_inputs.pop("event_census.json", None)
    if current_inputs != target["inputs"]:
        raise ValueError("T2 inputs changed after inventory")
    evidence = target.get("discovery_forensics", {})
    revet_receipt = None
    discovery_followup = None
    lc_cache = {}

    def _lc_loader(product_id, sector, tgt):
        _checkpoint(stop)
        return _load_discovery_lc_cached(product_id, sector, tgt, scratch, lc_cache, options.purge_scratch)

    needs_revet = bool(
        options.revet_discovery
        and (
            evidence.get("blocks_target_closure")
            or any(v > 0 for v in (target.get("event_exclusions") or {}).values())
            or target.get("best_event") is None
            or (target.get("best_event", {}).get("depth_ppm", 0) <= 0)
            or (target.get("best_event") is not None and not target.get("best_event", {}).get("period_eligible", True))
        )
    )
    if needs_revet:
        revet_receipt = triage_revet.revet_discovery_events(target, stage, lc_loader=_lc_loader, stop=stop)
        evidence = triage_forensics.assess_revetted_target(evidence, revet_receipt)
        target["discovery_forensics"] = evidence
        if revet_receipt.get("state") == "passed" and not revet_receipt.get("retryable"):
            target["event_exclusions"] = evidence.get("event_exclusions") or {}
            revet_by_key = {
                (rev.get("label"), rev.get("product")): rev
                for rev in [
                    *revet_receipt.get("revetted_events", []),
                    *revet_receipt.get("open_events", []),
                ]
                if isinstance(rev, dict) and rev.get("label") and rev.get("product")
            }
            updated_events = []
            seen_keys = set()
            for ev in target.get("events", []):
                ev_key = (ev.get("label"), ev.get("product"))
                seen_keys.add(ev_key)
                rev = revet_by_key.get(ev_key)
                if rev:
                    rev_depth = _number(rev.get("depth_ppm"))
                    rev_err = _number(rev.get("depth_err_ppm"))
                    updated = dict(ev)
                    if rev.get("closure") and not ev.get("closure"):
                        updated.update({
                            "closure": rev["closure"],
                            "forensics": rev.get("forensics", ev.get("forensics")),
                            "period_eligible": False,
                        })
                    elif (not ev.get("closure") and rev_depth is not None and rev_err is not None and rev_err > 0
                            and (ev.get("depth_ppm", 0) <= 0 or not ev.get("screen_events_fully_covered"))):
                        # Replace uncovered or nonpositive legacy fit with covered box fit from Stage A+.
                        updated.update({
                            "mid_bjd": rev.get("mid_bjd", ev.get("mid_bjd")),
                            "duration_h": rev.get("duration_h", ev.get("duration_h")),
                            "depth_ppm": rev_depth,
                            "depth_err_ppm": rev_err,
                            "snr": rev_depth / rev_err,
                            "n_in": rev.get("n_in", ev.get("n_in")),
                            "screen_event_bjds": rev.get("screen_event_bjds", ev.get("screen_event_bjds")),
                            "screen_events_fully_covered": bool(rev.get("screen_events_fully_covered", True)),
                            "forensics": rev.get("forensics", ev.get("forensics")),
                            "period_eligible": (
                                rev_depth > 0
                                and bool(rev.get("screen_events_fully_covered", True))
                                and updated.get("localization") != "failed"
                                and updated.get("checks", {}).get("gap") != "failed"
                                and updated.get("checks", {}).get("scattered_light") != "failed"
                            ),
                        })
                    updated_events.append(updated)
                else:
                    updated_events.append(ev)

            for rev_key, rev in revet_by_key.items():
                if rev_key in seen_keys:
                    continue
                rev_depth = _number(rev.get("depth_ppm"))
                rev_err = _number(rev.get("depth_err_ppm"))
                if rev_depth is None:
                    continue
                snr = (rev_depth / rev_err) if (rev_err and rev_err > 0) else 0.0
                loc_state = rev.get("localization") or "not_tested"
                gap_default = "passed" if (rev_depth > 0 and rev.get("screen_events_fully_covered")) else "not_tested"
                new_ev = {
                    "label": rev.get("label"),
                    "product": rev.get("product"),
                    "mid_bjd": rev.get("mid_bjd"),
                    "duration_h": rev.get("duration_h"),
                    "depth_ppm": rev_depth,
                    "depth_err_ppm": rev_err,
                    "n_in": rev.get("n_in"),
                    "snr": snr,
                    "localization": loc_state,
                    "displacement_sigma": rev.get("displacement_sigma"),
                    "displacement_arcsec": rev.get("displacement_arcsec"),
                    "checks": {k: "not_tested" for k in CHECKS} | {"scattered_light": "not_tested"},
                    "clean_null": False,
                    "null_exceed": None,
                    "null_covered": None,
                    "injection": "not_tested",
                    "bucket": "TOP_INCONCLUSIVE" if (rev_depth > 0 and loc_state == "inconclusive") else "ARTIFACT_OR_WEAK",
                    "closure": rev.get("closure"),
                    "forensics": rev.get("forensics"),
                    "screen_event_bjds": rev.get("screen_event_bjds", []),
                    "screen_events_fully_covered": bool(rev.get("screen_events_fully_covered", False)),
                    "period_eligible": (
                        rev.get("closure") is None
                        and bool(rev.get("screen_events_fully_covered", False))
                        and rev_depth > 0
                        and loc_state != "failed"
                    ),
                }
                if gap_default == "passed":
                    new_ev["checks"]["gap"] = "not_tested"
                updated_events.append(new_ev)

            if updated_events:
                updated_events.sort(key=lambda ev: (
                    ev.get("closure") is not None,
                    (ev.get("depth_ppm") or 0) <= 0,
                    not ev.get("period_eligible", True),
                    BUCKETS.index(ev.get("bucket", "ARTIFACT_OR_WEAK")),
                    not ev.get("clean_null", False),
                    -(ev.get("snr") or 0.0),
                    ev.get("mid_bjd") or 0.0,
                    ev.get("label") or "",
                ))
                target.update(events=updated_events, best_event=updated_events[0], bucket=updated_events[0]["bucket"])

    timing = {"state": "not_tested", "events": [], "note": "No open defining event for the exact-TIC comparison."}
    if any(not ev["closure"] and ev["depth_ppm"] > 0 for ev in target["events"]):
        timing = triage_ephemeris.review(target)
        known = {(r["label"], r["product"], r["mid_bjd"]) for r in timing["events"] if r["state"] == "failed"}
        if known:
            events = [dict(ev, closure="closed_known_ephemeris")
                      if (not ev["closure"] and ev["depth_ppm"] > 0 and ev.get("period_eligible", True)
                          and (ev["label"], ev["product"], ev["mid_bjd"]) in known) else ev
                      for ev in target["events"]]
            events.sort(key=lambda ev: (
                ev["closure"] is not None,
                (ev.get("depth_ppm") or 0) <= 0,
                not ev.get("period_eligible", True),
                BUCKETS.index(ev.get("bucket", "ARTIFACT_OR_WEAK")),
                not ev.get("clean_null", False),
                -(ev.get("snr") or 0.0),
                ev.get("mid_bjd") or 0.0,
                ev.get("label") or "",
            ))
            target.update(events=events, best_event=events[0], bucket=events[0]["bucket"])
    sg1_event_closures = []
    if (options.rederive_gates and options.use_external_archives and target.get("tic")
            and any(not ev["closure"] and ev["depth_ppm"] > 0 for ev in target["events"])):
        sg1_event_closures = _sg1_known_events(target, scratch, shared_external_cache)
        if sg1_event_closures:
            known = {(m["label"], m["product"], m["mid_bjd"]) for m in sg1_event_closures}
            events = [dict(ev, closure="closed_known_ephemeris")
                      if (ev["label"], ev["product"], ev["mid_bjd"]) in known else ev
                      for ev in target["events"]]
            events.sort(key=_event_order)
            target.update(events=events, best_event=events[0], bucket=events[0]["bucket"])
        timing["sg1_event_closures"] = sg1_event_closures
    if options.rederive_gates and target.get("events"):
        timing["closure_rules"] = _apply_closure_rules(target, options, _lc_loader)
    eb_rule = options.eb_rule.validate()
    own_toi = _own_toi(target.get("name"), target.get("catalog_tois") or [])
    for ev in target["events"]:
        # Events from an older inventory or added by the re-vet carry no phase review yet.
        if "suspected_eb" not in ev:
            ev.update(secondary_review(ev.get("mid_bjd"), ev.get("duration_h"), ev.get("depth_ppm"),
                                       target.get("catalog_tois") or [], own_toi, eb_rule))
            if ev["suspected_eb"] and isinstance(ev.get("checks"), dict):
                ev["checks"]["secondary"] = "failed"
    event = target["best_event"]
    disposition = event["closure"] if event else evidence.get("target_disposition")
    if (not disposition and revet_receipt is not None and revet_receipt.get("all_events_closed")
            and not evidence.get("blocks_target_closure") and not revet_receipt.get("retryable")
            and revet_receipt.get("closing_disposition")):
        disposition = revet_receipt["closing_disposition"]
    nonpositive_review = None
    if (not disposition and options.revet_discovery
            and (event is None or (event.get("depth_ppm") or 0) <= 0)):
        nonpositive_review = triage_forensics.assess_nonpositive_target(
            target["events"], revet_receipt, evidence,
        )
        if nonpositive_review and nonpositive_review.get("disposition") == "closed_nonpositive_depth":
            disposition = "closed_nonpositive_depth"

    prf = {"state": "not_tested", "note": "The calibrated PRF check was outside this target's gate."}
    follow = target["follow_held_out"] and event is not None
    repeated = False
    aliases = _read(stage / "period_aliases.json")
    stage_b_aliases = aliases if (event and event.get("period_eligible", True)) else {"candidates": []}
    periods = (t3_packets._periods_for_event(aliases, event["product"], event["mid_bjd"], event["duration_h"] / 24)
               if event and event.get("period_eligible", True) else [])
    if follow and not disposition:
        emit("held_out")
    held, search = _stage_b(target, stage_b_aliases, scratch, options, stop)
    if held:
        held_disposition, repeated = _held_out_decision(held, event)
        disposition = disposition or held_disposition
    _checkpoint(stop)

    # Covered local null/injection & secondary eclipse check for surviving positive events with gaps.
    if (not disposition and options.revet_discovery and event is not None and event.get("depth_ppm", 0) > 0
            and (not event.get("clean_null") or event.get("injection") != "passed"
                 or event.get("checks", {}).get("secondary") == "failed")):
        prod_id = event.get("product")
        if prod_id:
            try:
                loaded = _lc_loader(prod_id, _sector(prod_id), target)
                if loaded is not None:
                    disc_lc, disc_prov = loaded
                    known_rows = [
                        row for row in target.get("catalog_tois", [])
                        if row.get("t0_bjd") is not None and row.get("period_days") is not None
                    ]
                    null_inj = triage_revet.run_covered_local_null_and_injection(
                        disc_lc, event, known_ephemeris=known_rows or None,
                    )
                    sec_models = []
                    for row in known_rows:
                        sec_models.append({
                            "toi": row.get("toi"),
                            **triage_revet.evaluate_secondary_eclipse_model(disc_lc, event, row),
                        })
                    discovery_followup = {
                        "product_id": prod_id,
                        "sha256": disc_prov.get("sha256"),
                        "null_and_injection": null_inj,
                        "secondary_models": sec_models,
                    }
            except (OSError, RuntimeError, ValueError) as exc:
                discovery_followup = {"product_id": prod_id, "state": "not_tested", "error": f"{type(exc).__name__}: {exc}"}

    discovery_guard = None
    # The guard fills checks the screen never ran; it does not re-run checks the screen passed.
    if (not disposition and options.rederive_gates and event is not None and event.get("depth_ppm", 0) > 0
            and event.get("product") and event.get("duration_h")
            and any(event.get("checks", {}).get(key) in (None, "not_tested") for key in GUARD_CHECKS)):
        try:
            loaded = _lc_loader(event["product"], _sector(event["product"]), target)
            if loaded is None:
                discovery_guard = {"states": {}, "note": "Discovery light curve unavailable for this product."}
            else:
                discovery_guard = _discovery_guard(loaded[0], event, seed=int(target.get("tic") or 0) % 2**31,
                                                   target=target, rule=options.background_rule)
                discovery_guard.update(product_id=event["product"], sha256=loaded[1].get("sha256"))
        except (OSError, RuntimeError, ValueError) as exc:
            discovery_guard = {"states": {}, "error": f"{type(exc).__name__}: {exc}"}
    _checkpoint(stop)

    loc = event["localization"] if event else "not_tested"
    # Every surviving positive-depth event is eligible for a calibrated PRF attempt.
    want_prf = options.run_prf and event is not None and event["depth_ppm"] > 0
    if not disposition and want_prf:
        emit("prf_fit")
        try:
            prf = _prf_fit(root, target, event, out, scratch, options, stop)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            prf = {"state": "not_tested", "retryable": True, "note": f"{type(exc).__name__}: {exc}"}
        preference = _prf_disposition(prf, target["name"])
        prf["preference"] = preference
        if preference == "neighbor_preferred":
            if (event.get("period_eligible", True) and _state(prf.get("neighbor_flux_budget")) == "passed"
                    and _state(prf.get("neighbor_association")) == "passed"):
                disposition = "closed_prf_blend"
            else:
                prf["closure_note"] = "The source association or the measured TESS flux budget is unresolved."
    _checkpoint(stop)

    external_checks = None
    tesscut_sectors_receipt = search.get("tesscut_sectors")
    if not disposition and options.use_external_archives and event is not None and event["depth_ppm"] > 0:
        ext_cache = scratch / "external_cache"
        external_checks = triage_external.run_external_archive_checks(
            target, event, ext_cache, shared_cache_dir=shared_external_cache,
        )
        timing["external_ephemerides"] = triage_ephemeris.compare_external_ephemerides(
            target["events"],
            external_checks.get("exofop_target"),
            external_checks.get("exoclock"),
        )
    sg1 = sg1_identity = None
    if (not disposition and options.rederive_gates and external_checks is not None
            and (external_checks.get("exofop_target") or {}).get("state") == "passed"):
        # Alias periods carry no uncertainty, so their repeat tests report not_tested.
        alias_rows = [{"period_days": period, "period_err_days": None} for period in periods]
        try:
            sg1 = triage_sg1.review(event=event, exofop_receipt=external_checks["exofop_target"],
                                    cache_dir=(shared_external_cache or scratch / "external_cache") / "sg1",
                                    aliases=alias_rows)
        except (OSError, RuntimeError, ValueError) as exc:
            sg1 = {"state": "not_tested", "error": f"{type(exc).__name__}: {exc}"}
        sg1_identity = triage_sg1.event_identity(sg1)
        if sg1_identity["matches"] and event.get("period_eligible", True):
            disposition = "closed_known_ephemeris"
            timing["sg1_refit_match"] = sg1_identity["matches"]
    _checkpoint(stop)
    if (not disposition and options.use_tesscut and not held
            and search.get("reason") == "no_unused_sector_in_sources_searched"
            and _number(target.get("ra_deg")) is not None and _number(target.get("dec_deg")) is not None):
        tesscut_sectors_receipt = search.get("tesscut_sectors") or triage_tesscut.query_tesscut_sectors(target["ra_deg"], target["dec_deg"])
    elif (not disposition and options.exhaustive and options.use_tesscut and options.use_hlsp
          and follow and event is not None and event["depth_ppm"] > 0
          and _number(target.get("ra_deg")) is not None and _number(target.get("dec_deg")) is not None):
        # Verify HLSP, extended HLSP, and TESScut sectors when certifying archival ceiling.
        if search.get("hlsp", {}).get("state") == "not_tested" and target.get("tic"):
            try:
                _discover_hlsp(target, search["hlsp"])
            except (ImportError, KeyError, OSError, RuntimeError, ValueError) as exc:
                search["hlsp"]["error"] = f"{type(exc).__name__}: {exc}"
        if "extended_hlsp" not in search and target.get("tic"):
            ext_receipt = search["extended_hlsp"] = {"state": "not_tested"}
            try:
                _discover_extended_hlsp(target, ext_receipt)
            except (ImportError, KeyError, OSError, RuntimeError, ValueError) as exc:
                ext_receipt["error"] = f"{type(exc).__name__}: {exc}"
        tesscut_sectors_receipt = search.get("tesscut_sectors") or triage_tesscut.query_tesscut_sectors(target["ra_deg"], target["dec_deg"])

    crowding_census = None
    if (not disposition and options.rederive_gates and event is not None and event["depth_ppm"] > 0
            and event["checks"].get("crowding") != "passed"):
        try:
            crowding_census = _crowding_census(target, event, out)
        except (OSError, RuntimeError, ValueError) as exc:
            crowding_census = {"state": "not_tested", "note": f"{type(exc).__name__}: {exc}"}
        imaging = (((external_checks or {}).get("exofop_target") or {}).get("data") or {}).get("imaging")
        if imaging is not None:
            # Context for companions inside Gaia resolution; the crowding gate stays the Gaia census.
            crowding_census["high_resolution_imaging"] = triage_external.imaging_companion_limit(
                imaging, event["depth_ppm"])

    gaia_dr4 = None
    if (not disposition and options.use_gaia_dr4 and event is not None and event["depth_ppm"] > 0
            and event.get("period_eligible", True) and len(periods) > 0):
        try:
            gaia_dr4 = _gaia_dr4_alias_check(target, event, stage_b_aliases, held, crowding_census)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            gaia_dr4 = {"state": "inconclusive", "retryable": True, "note": f"{type(exc).__name__}: {exc}"}

    emit("dispose")
    errors = [item["error"] for item in held if "error" in item]
    errors.extend(err for item in held for err in item.get("independent", {}).get("archive_errors", []))
    if "error" in search["hlsp"]:
        errors.append(search["hlsp"]["error"])
    if "error" in search.get("extended_hlsp", {}):
        errors.append(search["extended_hlsp"]["error"])
    if "error" in search.get("tesscut_sectors", {}):
        errors.append(search["tesscut_sectors"]["error"])
    if prf.get("retryable"):
        errors.append(prf["note"])
    if revet_receipt is not None and revet_receipt.get("retryable"):
        errors.extend(revet_receipt.get("errors", []))
    errors.extend(f"NASA {table}: {r['error']}" for table, r in timing.get("catalogues", {}).items() if "error" in r)

    event_disposition = disposition
    closed_event_keys = {(ev.get("label"), ev.get("product")) for ev in target["events"] if ev.get("closure")}
    other_events = (
        len(target["identity_slugs"]) > 1
        or any(other != event and not other.get("closure") for other in target["events"])
        or any(
            isinstance(open_ev, dict)
            and not open_ev.get("closure")
            and (
                event is None
                or (open_ev.get("label"), open_ev.get("product")) != (event.get("label"), event.get("product"))
            )
            and (open_ev.get("label"), open_ev.get("product")) not in closed_event_keys
            for open_ev in ((revet_receipt or {}).get("open_events") or [])
        )
    )
    if (revet_receipt is not None and revet_receipt.get("all_events_closed") and not evidence.get("blocks_target_closure")) or nonpositive_review is not None:
        other_events = False
    if disposition and (other_events or evidence.get("blocks_target_closure")):
        disposition = None
    suspected = [ev for ev in target["events"] if ev.get("suspected_eb")]
    open_dips = [ev for ev in target["events"] if not ev.get("closure") and (ev.get("depth_ppm") or 0) > 0]
    eb_review = None
    if suspected:
        eb_review = {
            "state": "flagged", "rule": asdict(eb_rule),
            "tois": sorted({str(ev["suspected_eb"]["toi"]) for ev in suspected}),
            "events": [{"label": ev.get("label"), "product": ev.get("product"), "mid_bjd": ev.get("mid_bjd"),
                        **ev["suspected_eb"]} for ev in suspected],
            "closes_target": False,
        }
        # Close only when every open positive dip is explained as a host secondary. The flag
        # replaces the detection-floor, archival-ceiling and held outcomes; earlier closures stand.
        if (not disposition and open_dips and all(ev.get("suspected_eb") for ev in open_dips)
                and not evidence.get("blocks_target_closure") and len(target.get("identity_slugs") or ()) <= 1):
            disposition = "closed_suspected_eb_secondary"
            eb_review["closes_target"] = True
    floor_review = None
    if options.rederive_gates and not disposition and event is not None and (event.get("depth_ppm") or 0) > 0:
        known_keys = {(ev.get("label"), ev.get("product")) for ev in target["events"]}
        extra = [ev for ev in ((revet_receipt or {}).get("open_events") or [])
                 if isinstance(ev, dict) and (ev.get("label"), ev.get("product")) not in known_keys]
        floor_review = triage_gates.detection_floor_closure(
            [*target["events"], *extra], repeated=repeated,
            blocks_closure=bool(evidence.get("blocks_target_closure")),
            revet_retryable=bool((revet_receipt or {}).get("retryable")))
        if floor_review["state"] == "closed":
            disposition = floor_review["disposition"]
    prf_on_target = prf.get("preference") == "target_preferred"
    repeat_timing = []
    if repeated:
        for sector in held:
            for trial in sector.get("independent", {}).get("tested_epochs", []):
                if trial["state"] == "detected":
                    window = {"product": sector["product_id"], "label": "held_out_window",
                              "mid_bjd": trial["predicted_bjd_tdb"], "duration_h": event["duration_h"]}
                    repeat_timing.append(triage_ephemeris.assess_event(window, timing.get("catalogues", {})))
    timing["held_out_windows"] = repeat_timing
    reviewed = (target["event_time_prior_art"] == "passed" and timing["state"] == "passed"
                and all(r["state"] == "passed" for r in repeat_timing))
    gate_sources = {}
    time_review = followup_gate = None
    gate_conflicts_pending = {}
    if options.rederive_gates and event is not None:
        # The screen review never returns "passed"; triage examines the items it defers.
        stale_twins = triage_gates.stale_ephemeris_twins(event, target.get("catalog_tois"))
        time_review = triage_gates.triage_time_review(
            upstream_state=target["event_time_prior_art"], upstream_note=target.get("event_time_prior_art_note"),
            timing=timing, repeat_timing=repeat_timing, event=event,
            stale_twins=stale_twins, sg1_identity=sg1_identity)
        time_review["stale_ephemeris_twins"] = stale_twins
        if reviewed and not time_review["reviewed"] and (stale_twins or (sg1_identity or {}).get("uncertain")):
            # A frozen pass does not stand against an open same-TIC ephemeris question.
            reviewed = False
            gate_conflicts_pending = {"reviewed_event_time_prior_art": time_review["note"]}
        if not reviewed and time_review["reviewed"]:
            reviewed = True
            gate_sources["reviewed_event_time_prior_art"] = "triage exact-TIC, external-ephemeris and repeat-window review"
        followup_gate = triage_gates.followup_null_gate(discovery_followup)
    review_state = "not_tested" if timing["state"] == "not_tested" else "inconclusive"
    if reviewed:
        review_state = "passed"
    elif timing["state"] == "failed" or any(row["state"] == "failed" for row in repeat_timing):
        review_state = "failed"
    frozen_checks = dict(event["checks"]) if event else {}
    merged_checks, filled_checks, check_conflicts = triage_gates.merge_check_states(
        frozen_checks, (discovery_guard or {}).get("states") if options.rederive_gates else None)
    loc_for_bucket = "passed" if (loc == "passed" or (loc != "failed" and prf_on_target)) else loc
    bucket = target["bucket"]
    if options.rederive_gates and event is not None:
        null_k, null_n = triage_gates.bucket_null_counts(followup_gate, event)
        bucket = triage_gates.rederive_bucket(
            frozen_bucket=target["bucket"], snr=event.get("snr"), localization=loc_for_bucket, checks=merged_checks,
            null_exceed=null_k, null_covered=null_n)
    gates = {
        "admissible_discovery_bucket": bucket in BUCKETS[:2],
        "clean_discovery_null": bool(event and (event["clean_null"] or (followup_gate or {}).get("clean_null"))),
        "injection_recovery": bool(event and (event["injection"] == "passed"
                                              or (followup_gate or {}).get("injection") == "passed")),
        "reviewed_event_time_prior_art": reviewed,
        "discovery_artifact_guards": bool(event and merged_checks.get("gap") == merged_checks.get("scattered_light")
                                          == "passed"),
        "localization": loc == "passed" or (loc != "failed" and prf_on_target),
        # A relative PRF preference does not certify census completeness or flux dilution.
        "crowding": bool(event and (event["checks"]["crowding"] == "passed"
                                    or (crowding_census or {}).get("state") == "passed")),
        "one_preselected_alias": len(periods) == 1,
        "guarded_independent_repeat": repeated,
    }
    alias_test = (gaia_dr4 or {}).get("alias_test") or {}
    if len(periods) > 1 and alias_test.get("state") == "passed":
        selected = alias_test["selected_period_days"]
        gates["one_preselected_alias"] = True
        gate_sources["one_preselected_alias"] = (
            f"Gaia DR4 epoch photometry and TESS held-out vetoes leave one alias ({selected:.6g} d)")
        clean, barred, _ = _held_out_periods(held, event) if held else (set(), set(), set())
        clean -= barred
        # With the alias chosen from data, a TESS repeat must be at that alias.
        gates["guarded_independent_repeat"] = selected in clean or alias_test.get("selected_state") == "supported"
        if gates["guarded_independent_repeat"]:
            gate_sources["guarded_independent_repeat"] = (
                "TESS held-out repeat at the selected alias" if selected in clean
                else "Gaia DR4 epoch photometry dip at the selected alias in at least two visits")
    # A frozen screen pass does not stand against triage's own measurement of the same event.
    gate_conflicts = dict(gate_conflicts_pending)
    for key, note in check_conflicts.items():
        gate_conflicts[f"check:{key}"] = note
    if target["bucket"] in BUCKETS[:2] and bucket not in BUCKETS[:2]:
        gate_conflicts["admissible_discovery_bucket"] = (
            f"inventory bucket {target['bucket']}; triage-measured checks give {bucket}")
    if target["bucket"] not in BUCKETS[:2] and bucket in BUCKETS[:2]:
        gate_sources["admissible_discovery_bucket"] = (
            f"bucket rule on triage-measured checks ({target['bucket']} -> {bucket})")
    if (event is not None and not (frozen_checks.get("gap") == frozen_checks.get("scattered_light") == "passed")
            and gates["discovery_artifact_guards"]):
        gate_sources["discovery_artifact_guards"] = "triage gap-edge, SAP/PDCSAP and scattered-light guard"
    measured = followup_gate or {}
    if event is not None and event["clean_null"] and measured.get("exceedances"):
        gates["clean_discovery_null"] = False
        gate_conflicts["clean_discovery_null"] = (
            f"screen null passed; triage covered null has {measured['exceedances']}/{measured['n_trials']} "
            "trial exceedances")
    if event is not None and event["injection"] == "passed" and measured.get("injection") == "failed":
        gates["injection_recovery"] = False
        gate_conflicts["injection_recovery"] = (
            f"screen injection passed; triage recovered {measured['recovered']}/{measured['injected']} "
            f"(< {triage_gates.MIN_RECOVERY:.0%})")
    if event is not None and not event["clean_null"] and gates["clean_discovery_null"]:
        gate_sources["clean_discovery_null"] = followup_gate["source"]
    if event is not None and event["injection"] != "passed" and gates["injection_recovery"]:
        gate_sources["injection_recovery"] = followup_gate["source"]
    if event is not None and event["checks"]["crowding"] != "passed" and gates["crowding"]:
        gate_sources["crowding"] = "triage Gaia census at the event depth"
    finished = now_utc()
    archival_watermark = None
    if disposition:
        tier = "closed"
    elif errors:
        tier, disposition = "incomplete", "incomplete_archive"
    elif not event_disposition and all(gates.values()):
        tier, disposition = "T3", "promoted_t3"
    else:
        tier = "T2"
        searched_sectors = set(target.get("used_sectors") or [])
        searched_sectors.update(
            item["sector"] for item in held
            if isinstance(item.get("sector"), int) and "error" not in item
        )
        available_sectors = set(searched_sectors)
        available_sectors.update(item["sector"] for item in target.get("held_out_products", []) if isinstance(item.get("sector"), int))
        for hlsp_key in ("hlsp", "extended_hlsp"):
            for item in (search.get(hlsp_key) or {}).get("products", []):
                if isinstance(item.get("sector"), int):
                    available_sectors.add(item["sector"])
        if tesscut_sectors_receipt and tesscut_sectors_receipt.get("state") == "passed":
            available_sectors.update(int(s) for s in tesscut_sectors_receipt.get("sectors", []))
        unused_tess_sectors = sorted(available_sectors - searched_sectors)
        tesscut_ok = (tesscut_sectors_receipt is not None and tesscut_sectors_receipt.get("state") == "passed")
        at_ceiling = (
            options.exhaustive
            and follow
            and not unused_tess_sectors
            and target.get("discovery_footprint_complete", False)
            and event is not None
            and event.get("depth_ppm", 0) > 0
            and not evidence.get("blocks_target_closure")
            and options.use_hlsp
            and options.use_external_archives
            and external_checks is not None
            and not external_checks.get("archive_errors")
            and search.get("availability") in {"no_independent_data", "available"}
            and search.get("reason") != "archive_lookup_error"
            and (not search.get("extended_hlsp", {}).get("unvalidated"))
            and (not options.use_tesscut or tesscut_ok)
        )
        if at_ceiling:
            disposition = "t2_archival_ceiling"
            archival_watermark = {
                "searched_tess_sectors": sorted(searched_sectors),
                "available_tess_sectors": sorted(available_sectors),
                "latest_available_tess_sector": max(available_sectors) if available_sectors else None,
                "searched_archives": external_checks.get("searched_archives", []),
                "recorded_utc": finished,
                "gaia_dr4": ("retryable" if (gaia_dr4 or {}).get("retryable") else (gaia_dr4 or {}).get("state")),
            }
        else:
            disposition = "t2_held_inconclusive"
    transition = {"batch": cycle, "from_tier": "T2", "to_tier": tier, "disposition": disposition, "utc": finished}
    # Frozen inventories retain the original catalog values in the source row.
    source = target.get("source_row", {})
    if event is None:
        catalog_depth = _number(target.get("catalog_depth_ppm", source.get("depth_ppm")))
        depth = catalog_depth if catalog_depth is not None and catalog_depth > 0 else None
        error = None
        mid = _number(target.get("catalog_t0_bjd", source.get("t0_bjd")))
    else:
        depth, error, mid = (event.get(key) for key in ("depth_ppm", "depth_err_ppm", "mid_bjd"))
    period = _number(target.get("catalog_period_days", source.get("period_days")))
    summary = {
        **{key: target[key] for key in ("slug", "name", "tic", "ra_deg", "dec_deg", "frame", "epoch", "tmag")},
        "batch": cycle, "time_scale": "BJD_TDB", "loc": loc, "source_url": (
            f"https://exofop.ipac.caltech.edu/tess/target.php?id={target['tic']}" if target["tic"] else None),
        "depth_ppm": depth, "depth_err_ppm": error, "event_bjd": mid, "period_days": period,
        "tier": tier, "disposition": disposition,
        "prior_tier": "T2", "transitions": [transition] if tier != "incomplete" else [],
    }
    diagnostics = {
        "bucket": target["bucket"], "availability": search["availability"], "reason": search.get("reason"),
        "indexed_unused_sectors": search["indexed_unused_sectors"],
        "hlsp_unused_sectors": len(search["hlsp"]["products"]) if "products" in search["hlsp"] else None,
        "extended_hlsp_unused_sectors": len(search["extended_hlsp"]["products"])
        if "products" in search.get("extended_hlsp", {}) else None,
        "attempted_sectors": len(held), "analyzed_sectors": sum("independent" in item for item in held),
        "event_alias_count": len(periods), "guarded_repeat": repeated, "prf_state": _state(prf),
        "event_time_prior_art": target["event_time_prior_art"], "exact_tic_timing": timing["state"],
        "reviewed_event_time_prior_art": review_state, "event_disposition": event_disposition,
        "variability_period_agreement": bool(held and _supports_variability(held, event)),
        "unmet_promotion_gates": [key for key, passed in gates.items() if not passed],
        "unmet_gate_routes": triage_gates.classify_unmet(gates),
        "gate_sources": gate_sources,
        "gate_conflicts": gate_conflicts,
        "rederived_bucket": bucket,
        "filled_checks": filled_checks,
        # Phase of the best dip in its reference host TOI ephemeris; telemetry stays unchanged.
        **{key: event.get(key) if event else None for key in
           ("event_phase", "phase_sigma", "phase_reference_toi", "secondary_assessment")},
    }
    if archival_watermark is not None:
        diagnostics["archival_watermark"] = archival_watermark
    result_doc = {
        "schema": "cygnus.t2_triage_target/1", "from_tier": "T2",
        "to_tier": tier if tier != "incomplete" else "T2", "disposition": disposition,
        "transitions": summary["transitions"], "target": summary, "bucket": target["bucket"],
        "discovery": {key: value for key, value in target.items() if key != "stage"},
        "exact_event_time_prior_art": timing, "exofop": catalog_receipt, "held_out": held,
        "held_out_search": search, "diagnostics": diagnostics,
        "options": asdict(options), "prf": prf, "errors": errors,
    }
    if revet_receipt is not None:
        result_doc["discovery_revet"] = revet_receipt
    if nonpositive_review is not None:
        result_doc["nonpositive_closure"] = nonpositive_review
    if eb_review is not None:
        result_doc["suspected_eb"] = eb_review
        diagnostics["suspected_eb_tois"] = eb_review["tois"]
    if floor_review is not None:
        result_doc["detection_floor"] = floor_review
        diagnostics["detection_floor_state"] = floor_review["state"]
    if discovery_followup is not None:
        result_doc["discovery_followup"] = discovery_followup
    if external_checks is not None:
        result_doc["external_archives"] = external_checks
    if tesscut_sectors_receipt is not None:
        result_doc["tesscut_sectors"] = tesscut_sectors_receipt
    if archival_watermark is not None:
        result_doc["archival_watermark"] = archival_watermark
    if time_review is not None:
        result_doc["triage_time_review"] = time_review
    if followup_gate is not None:
        result_doc["followup_null_gate"] = followup_gate
    if crowding_census is not None:
        result_doc["crowding_census"] = crowding_census
    if gaia_dr4 is not None:
        result_doc["gaia_dr4"] = gaia_dr4
        diagnostics["gaia_dr4_state"] = gaia_dr4.get("state")
        diagnostics["gaia_dr4_retryable"] = bool(gaia_dr4.get("retryable"))
    if discovery_guard is not None:
        result_doc["discovery_guard"] = discovery_guard
    if sg1 is not None:
        result_doc["sg1"] = sg1
        diagnostics["sg1_state"] = sg1.get("state")
        diagnostics["sg1_identity"] = sg1_identity
    if time_review is not None and time_review.get("stale_ephemeris_twins"):
        diagnostics["stale_ephemeris_twins"] = [twin["toi"] for twin in time_review["stale_ephemeris_twins"]]
    return result_doc


def _write_target(out, result):
    target = result["target"]
    event = result["discovery"]["best_event"] or {}
    closed = target["tier"] == "closed"
    promoted = target["tier"] == "T3"
    checks = [
        {"name": "Stage A " + key.replace("_", " "), "state": value}
        for key, value in event.get("checks", {}).items()
    ]
    checks += [
        {"name": "Upstream persistent event count", "state": _state(
            result["discovery"].get("discovery_forensics", {}).get("screen_census_count"))},
        {"name": "Discovery localization", "state": target["loc"]},
        {"name": "Discovery event null", "state": "passed" if event.get("clean_null") else
         "inconclusive" if event.get("null_covered") else "not_tested"},
        {"name": "Discovery event-time prior art", "state": _state(result["discovery"]["event_time_prior_art"])},
        {"name": "Reviewed discovery and independent event-time prior art",
         "state": _state(result["diagnostics"].get("reviewed_event_time_prior_art"))},
        {"name": "Exact-TIC NASA primary ephemerides", "state": _state(result.get("exact_event_time_prior_art"))},
        {"name": "Neighbor flux budget", "state": _state(result["prf"].get("neighbor_flux_budget"))},
        {"name": "Neighbor astrometric association", "state": _state(result["prf"].get("neighbor_association"))},
        {"name": "Calibrated PRF source preference", "state":
         "failed" if result["prf"].get("preference") == "neighbor_preferred" else
         "passed" if result["prf"].get("preference") == "target_preferred" else
         "not_tested" if _state(result["prf"]) == "not_tested" else "inconclusive"},
    ]
    guard = result.get("discovery_guard") or {}
    for key, label in (("gap", "gap-edge and SAP/PDCSAP"), ("scattered_light", "scattered light"),
                       ("background", "background, centroid and pointing"), ("red_noise", "red-noise significance"),
                       ("moving_object", "known moving objects (SkyBoT)")):
        if guard:
            checks.append({"name": f"Triage discovery {label}", "state": _state((guard.get("states") or {}).get(key))})
    if "sg1" in result:
        identity = result["diagnostics"].get("sg1_identity") or {}
        checks.append({"name": "ExoFOP SG1 refit of same-TIC TOI ephemerides", "state":
                       "failed" if identity.get("matches") else "inconclusive" if identity.get("uncertain")
                       else "passed" if identity.get("clear") else "not_tested"})
    if result.get("detection_floor") is not None:
        checks.append({"name": "Open dips above the discovery bucket S/N floor", "state":
                       "failed" if result["detection_floor"]["state"] == "closed" else "passed"})
    if result.get("triage_time_review") is not None:
        checks.append({"name": "Stale same-TIC TOI ephemeris guard", "state":
                       "inconclusive" if result["triage_time_review"].get("stale_ephemeris_twins") else "passed"})
    if not result["held_out"]:
        checks.append({"name": "Independent alias windows", "state": "not_tested"})
    for sector in result["held_out"]:
        independent = sector.get("independent", {})
        for label, state in (
            ("photometry", sector.get("photometry_state", "not_tested" if sector.get("error") else "passed")),
            ("catalog primary recovery", "failed" if any(
                row["state"] == "failed" for row in sector.get("catalog_recovery", [])) else
             "passed" if any(row["state"] == "passed" for row in sector.get("catalog_recovery", [])) else
             "inconclusive" if sector.get("catalog_recovery") else "not_tested"),
            ("variability", _state(sector.get("variability"))),
            ("independent alias windows", _state(independent)),
        ):
            checks.append({"name": f"Sector {sector['sector']} {label}", "state": state})
        for key, label in (("odd_even", "odd-even depth"), ("shape", "box and triangle shapes"),
                           ("secondary", "secondary phase scan")):
            aliases = sector.get("phase_diagnostics", {}).get("aliases", [])
            measured = any(_state(row.get(key)) != "not_tested" for row in aliases)
            checks.append({"name": f"Sector {sector['sector']} {label}",
                           "state": "inconclusive" if measured else "not_tested"})
        for label in ("gap_sap", "scattered_light"):
            measured = [trial["guards"][label]["state"] for trial in independent.get("tested_epochs", [])
                        if "guards" in trial]
            checks.append({"name": f"Sector {sector['sector']} {label.replace('_', ' ')}",
                           "state": max(measured, key=("passed", "not_tested", "inconclusive", "failed").index)
                           if measured else "not_tested"})
    position = {key: target[key] for key in ("name", "ra_deg", "dec_deg", "frame", "epoch")}
    position["position_source"] = result["discovery"].get("position_source") or "T2 handback sky record"
    products = [{"id": p["product_id"], "archive": p["archive"], "sha256": p["sha256"]}
                for p in result["held_out"] if "sha256" in p]
    if result["prf"].get("packet"):
        provenance = result["prf"]["packet"]["provenance"]
        for source in (provenance, provenance["prf_calibration"]):
            products.append({"id": source["product_id"], "archive": source["archive"], "sha256": source.get("sha256")})
    lines = [f"# T2 triage of {target['name']}", "",
             f"The target earned {target['tier']} with disposition {target['disposition']}.",
             f"Stage A ranked it in {result['bucket']}.",
             (f"Discovery event BJD_TDB {target['event_bjd']} and depth {target['depth_ppm']} ± {target['depth_err_ppm']} ppm."
              if event else "The handback supplied no admissible defining event."),
             (f"The empirical null recorded {event['null_exceed']}/{event['null_covered']} exceedances "
              "among covered trials. That count has finite resolution." if event.get("null_covered")
              else "The discovery event has no covered empirical null trials."), "",
             "| Check | State |", "| --- | --- |"]
    lines.extend(f"| {row['name']} | {row['state']} |" for row in checks)
    forensic = event.get("forensics", {})
    if forensic.get("disposition"):
        evidence = forensic["evidence"]
        lines.extend(["", (f"Discovery event {evidence['label']} in `{evidence['product']}` met the "
                           f"`{forensic['disposition']}` rule. {evidence['rule'].capitalize()}.")])
        for row in evidence.get("screen_census", []):
            lines.append(f"At BJD_TDB {row['t_mid']}, in-event quality counts were "
                         f"{row['quality_bits_in_event']}. Engineering shift statistics were {row['engineering_z']}.")
    elif result.get("nonpositive_closure"):
        np_ev = result["nonpositive_closure"]["evidence"]
        lines.extend(["", (
            f"All {np_ev['n_events']} fully covered screened event(s) fitted nonpositive flux depth "
            f"(max {np_ev['max_depth_ppm']:.1f} ppm, 3-sigma upper bound {np_ev['upper_3sigma_ppm']:.1f} ppm); "
            f"`closed_nonpositive_depth`: {np_ev['note']}"
        )])
    if (result.get("detection_floor") or {}).get("state") == "closed":
        floor = result["detection_floor"]
        lines.extend(["", f"`closed_below_detection_floor`: {floor['note']}"])
        if floor["closed_event_closures"]:
            lines.append("Closed events carried " + ", ".join(f"`{c}`" for c in floor["closed_event_closures"]) + ".")
    if target["tier"] == "T2":
        gates = ", ".join(key.replace("_", " ") for key in result["diagnostics"]["unmet_promotion_gates"])
        lines.extend(["", f"Open promotion checks include {gates}." if gates else "The source assignment needs review."])
    lines += ["", "[Measurements and receipts](TRIAGE.json)", "[Search log](SEARCH_LOG.md)"]
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    n_candidates = len(result["discovery"]["held_out_products"])
    atomic_write_text(out / "SEARCH_LOG.md", (
        f"# Archive search for {target['name']}\n\n"
        f"Source capsule {result['discovery']['handback']}. Discovery SPOC sectors "
        f"{result['discovery']['used_sectors']}. The local SPOC index returned {n_candidates} unused sectors "
        f"and this batch attempted {len(result['held_out'])} distinct sectors. "
        f"Stage B availability was {result['diagnostics']['availability']} "
        f"({result['diagnostics']['reason'] or 'see product receipts'}).\n\n"
        "Held-out windows use quality-zero photometry, a two-sided baseline and full flank scatter. "
        "TRIAGE.json records the measured cadence and corrected flux column for each analyzed product. "
        "Sliding box thresholds are 300 ppm and S/N 5. Empirical null counts apply to the discovery epoch. "
        "Coverage, exceptions, exact product names, checksums, and ExoFOP TOI rows are in TRIAGE.json.\n"
    ))
    atomic_write_json(out / "sky_record.json", {
        "schema": "cygnus.sky_record/1", "id": target["slug"].lower(),
        "title": f"T2 triage of {target['name']}", "kind": "archival follow-up",
        "summary": f"{result['bucket']} gate and {target['disposition']} disposition.",
        "status": "completed", "outcome": "candidate" if promoted else "pipeline_check" if closed else "lead",
        "evidence": "Independently supported candidate" if promoted else None if closed else "Unverified lead",
        "date": now_utc()[:10], "report": "REPORT.md", "search_log": "SEARCH_LOG.md",
        "targets": [position], "products": products, "checks": checks,
    })
    return atomic_write_json(out / "TRIAGE.json", result)


def _load_document(path, schema, default):
    data = _read(path, {"schema": schema, **default})
    if not isinstance(data, dict) or data.get("schema") != schema:
        raise ValueError(f"Unexpected schema in {path.name}")
    return data


def _key(target):
    return f"tic:{target['tic']}" if target["tic"] else f"slug:{target['slug']}"


def _artifact_key(target):
    return f"slug-{target['slug']}" if target["tic"] is None else f"tic-{target['tic']}"


def _summarize_batch(cycle, started, rows, inventory_counts):
    counts = dict.fromkeys(("T3", "closed", "T2", "incomplete"), 0)
    dispositions = Counter()
    for row in rows:
        counts[row["tier"]] += 1
        if row["tier"] != "incomplete":
            dispositions[row["disposition"]] += 1
    finished = now_utc()
    return {"cycle": cycle, "finished_utc": finished, "elapsed_s": max(
                0., (datetime.now(timezone.utc) - _epoch(started)).total_seconds()),
            "exit_code": 0, "counts": counts, "inventory_buckets": inventory_counts,
            "transitions": {"t2_to_t3": counts["T3"], "t2_to_closed": counts["closed"],
                            "t2_held": counts["T2"], "dispositions": dict(dispositions)},
            "targets": rows}


class WorkerStatus:
    """Serialize stage events from concurrent lanes to one atomic live snapshot."""

    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.workers = {}
        self.recent = deque(maxlen=16)

    def _write(self):
        atomic_write_json(self.path, {"workers": list(self.workers.values()), "recent_events": list(self.recent)})

    def update(self, lane, cycle, stage, target=None):
        row = {"lane": lane, "cycle": cycle, "stage": stage, "updated_utc": now_utc(),
               "target": target["name"] if target else None, "slug": target["slug"] if target else None,
               "tic": target["tic"] if target else None, "ra_deg": target["ra_deg"] if target else None,
               "dec_deg": target["dec_deg"] if target else None}
        with self.lock:
            self.workers[lane] = row
            self.recent.append(row)
            self._write()

    def clear(self):
        with self.lock:
            saved = _read(self.path, {})
            workers = saved.get("workers", [])
            for row in workers:
                self.workers.setdefault(row["lane"], row)
            for lane, row in self.workers.items():
                self.workers[lane] = dict(row, stage="idle", updated_utc=now_utc(), target=None, slug=None, tic=None,
                                          ra_deg=None, dec_deg=None)
            self._write()


def _run_jobs(root, batch, state_dir, output_dir, workers, status, stop, finish):
    options = Options(**{"use_hlsp": False, **batch["options"]})
    cycle = batch["cycle"]
    tasks = iter(batch["pending"])
    inflight = {}

    def job(lane, target):
        out = output_dir / cycle / _artifact_key(target)
        scratch = state_dir / "scratch" / cycle / _artifact_key(target)
        scratch.mkdir(parents=True, exist_ok=True)

        def emit(stage):
            status.update(lane, cycle, stage, target)

        try:
            receipt = out / "TRIAGE.json"
            result = _read(receipt)
            if result is not None and (
                result.get("schema") != "cygnus.t2_triage_target/1" or _key(result["target"]) != _key(target)
                or result["target"].get("batch") != cycle
                or result.get("discovery", {}).get("inputs") != target["inputs"]
                or result.get("exofop") != batch["exofop"]
                or ("options" in result and result["options"] != asdict(options))
                or ("capabilities" in batch and "options" not in result)
            ):
                raise ValueError(f"Triage receipt differs from the frozen batch in {receipt}")
            if result is None:
                result = _triage_target(
                    root, target, cycle, out, scratch, options, stop, emit, batch["exofop"],
                    shared_external_cache=state_dir / "external_cache",
                )
                emit("deliver")
                receipt = _write_target(out, result)
            return result["target"], sha256_file(receipt), result.get("diagnostics")
        finally:
            status.update(lane, cycle, "idle")

    def submit(pool, lane):
        task = next(tasks, None) if not stop.is_set() else None
        if task is not None:
            inflight[pool.submit(job, lane, task)] = lane, task

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for lane in range(workers):
            submit(pool, lane)
        while inflight:
            completed, _ = wait(inflight, return_when=FIRST_COMPLETED)
            for future in completed:
                lane, target = inflight.pop(future)
                try:
                    row, digest, diagnostics = future.result()
                except Interrupted:
                    continue
                finish(target, row, digest, diagnostics)
                submit(pool, lane)


def _triage_capabilities(target, options):
    """Describe the work this frozen attempt can perform, for later requeue decisions."""
    event = target.get("best_event")
    dip = event is not None and not event.get("closure") and event.get("depth_ppm", 1) > 0
    could_revet = bool(options.revet_discovery and (event is None or not event.get("closure")))
    dip_or_revet = bool(dip or (could_revet and target.get("discovery_footprint_complete", True)))
    follow = bool(
        target.get("follow_held_out")
        and target.get("tic")
        and target.get("discovery_footprint_complete", True)
        and dip_or_revet
        and (options.exhaustive or (event is not None and event.get("period_eligible", True)))
    )
    selection = {k: target.get(k) for k in ("inputs", "used_sectors", "held_out_products", "identity_slugs")}
    selection["catalog"] = [{k: v for k, v in row.items() if k not in ("row", "comments")}
                            for row in target.get("catalog_tois", [])]
    digest = hashlib.sha256(json.dumps(selection, sort_keys=True).encode()).hexdigest()
    hlsp = bool(follow and not target.get("held_out_products") and options.max_held_out_sectors and options.use_hlsp)
    available_sectors = sorted(
        {
            *(s for s in (target.get("used_sectors") or []) if isinstance(s, int)),
            *(p["sector"] for p in (target.get("held_out_products") or []) if isinstance(p.get("sector"), int)),
        }
    )
    return {
        "stage_a": 2, "inputs_sha256": digest, "discovery_forensics": 1,
        "known_ephemeris_v2": bool(dip_or_revet and target.get("tic")),
        "hlsp_extended": hlsp, "prf_broad": bool(dip_or_revet and options.run_prf),
        "held_out_sectors": options.max_held_out_sectors if follow else 0,
        "hlsp": hlsp,
        "prf": 2 if dip_or_revet and options.run_prf else False,
        "discovery_revet": 3 if options.revet_discovery else 0,
        "nonpositive_closure": 1 if options.revet_discovery else 0,
        "tesscut_prf": 2 if (dip_or_revet and options.run_prf and options.use_tesscut) else 0,
        "tesscut_lc": 1 if (follow and options.use_tesscut) else 0,
        "external_archives": 4 if (dip_or_revet and options.use_external_archives) else 0,
        "archival_ceiling": 1 if (options.exhaustive and follow and options.use_hlsp and options.use_external_archives) else 0,
        "gate_rederivation": 2 if (dip_or_revet and options.rederive_gates) else 0,
        "sg1_ground": SG1_GROUND if (dip_or_revet and options.rederive_gates and options.use_external_archives) else 0,
        "gaia_dr4": GAIA_DR4 if (dip_or_revet and options.use_gaia_dr4) else 0,
        "detection_floor": DETECTION_FLOOR if (dip_or_revet and options.rederive_gates) else 0,
        "closure_rules": CLOSURE_RULES if (dip_or_revet and options.rederive_gates) else 0,
        "suspected_eb": SUSPECTED_EB if dip_or_revet else 0,
        "available_tess_sectors": available_sectors,
    }


def _prior_triage_entry(target, entries):
    """Resolve the previous checkpoint without merging conflicting known TICs."""
    key = _key(target)
    aliases = set(target.get("identity_slugs", ()))
    matches = [(old_key, entry) for old_key, entry in entries.items()
               if old_key == key or aliases.intersection(entry.get("identity_slugs", ()))]
    if len(matches) > 1:
        raise ValueError(f"Ambiguous previous triage identities for {key}")
    if matches:
        old_key, entry = matches[0]
        old_tic = entry.get("target", {}).get("tic")
        if old_tic and target.get("tic") and old_tic != target["tic"]:
            raise ValueError(f"Conflicting previous triage TIC for {key}")
        return old_key, entry
    return None, None


# Version 2 judges an SG1 match against the TOI transit window, not the shorter discovery box.
SG1_GROUND = 2


def _sg1_rule_applies(entry):
    """A version-1 SG1 review changes under version 2 only where it left an identity uncertain."""
    identity = (entry.get("diagnostics") or {}).get("sg1_identity") or {}
    return bool(identity.get("uncertain"))


# Version 2 reads DR4 epoch photometry from the bulk files when DataLink fails.
GAIA_DR4 = 2


def _gaia_dr4_retry_pending(entry):
    """True when the last DR4 alias check ended on an archive failure rather than a measurement."""
    diagnostics = entry.get("diagnostics") or {}
    if "gaia_dr4_retryable" in diagnostics:
        return bool(diagnostics["gaia_dr4_retryable"])
    watermark = entry.get("archival_watermark") or diagnostics.get("archival_watermark") or {}
    if watermark.get("gaia_dr4") == "retryable":
        return True
    # Version-1 entries kept only the state; DataLink failed every request while they ran.
    return diagnostics.get("gaia_dr4_state") == "inconclusive"


# Version 1 closes a target whose open dips all sit below the discovery bucket S/N floor.
DETECTION_FLOOR = 1


# Version 1 adds the TESS self-refit, duplicate-event and screen-dip guard closure rules.
CLOSURE_RULES = 1


# Version 1 flags deep dips near phase 0.5 of short-period hosts as suspected eclipsing binaries.
SUSPECTED_EB = 1


def suspected_eb_may_apply(entry, rule=DEFAULT_EB_RULE):
    """Return the host TOIs a recorded triage entry would flag under ``rule``.

    Reads the entry's recorded dip (``target.event_bjd`` and ``depth_ppm``) and
    the catalogue rows frozen in ``discovery.catalog_tois``; it makes no archive
    request, so it can review closed entries and older ledgers offline.
    """
    target = entry.get("target") or {}
    siblings = (entry.get("discovery") or {}).get("catalog_tois") or []
    review = secondary_review(target.get("event_bjd"), None, target.get("depth_ppm"), siblings,
                              _own_toi(target.get("name"), siblings), rule)
    return [review["suspected_eb"]] if review["suspected_eb"] else []


def _detection_floor_may_apply(entry):
    """The floor rule can close a held target only when its recorded best dip is below the floor.

    The best event ranks open positive dips first, so a best event at or above the
    floor is an open dip that keeps the target open under the rule.
    """
    target = entry.get("target") or {}
    depth, error = _number(target.get("depth_ppm")), _number(target.get("depth_err_ppm"))
    if depth is None or depth <= 0 or not error or error <= 0:
        return False
    if (entry.get("diagnostics") or {}).get("guarded_repeat"):
        return False
    return depth / error < triage_gates.BUCKET_MIN_SNR


def _triage_needs_retry(entry, capabilities, eb_rule=DEFAULT_EB_RULE):
    """Only a held target with newly available, applicable work is requeued."""
    stamps = [a.get("capabilities") for a in [*entry.get("history", []), entry]]
    if capabilities.get("suspected_eb", 0) >= 1 and not suspected_eb_may_apply(entry, eb_rule):
        capabilities = dict(capabilities, suspected_eb=0)
    if capabilities.get("detection_floor", 0) >= 1 and not _detection_floor_may_apply(entry):
        capabilities = dict(capabilities, detection_floor=0)
    if capabilities.get("sg1_ground", 0) >= 2 and not _sg1_rule_applies(entry):
        if any(isinstance(s, dict) and s.get("sg1_ground", 0) >= 1 for s in stamps):
            capabilities = dict(capabilities, sg1_ground=1)
    dr4_pending = capabilities.get("gaia_dr4", 0) >= 1 and _gaia_dr4_retry_pending(entry)
    if capabilities.get("gaia_dr4", 0) >= 2 and not dr4_pending:
        if any(isinstance(s, dict) and s.get("gaia_dr4", 0) >= 1 for s in stamps):
            capabilities = dict(capabilities, gaia_dr4=1)
    if entry.get("target", {}).get("tier") != "T2":
        return False
    if dr4_pending:
        return True
    if entry.get("target", {}).get("disposition") == "t2_archival_ceiling":
        watermark = entry.get("archival_watermark") or entry.get("diagnostics", {}).get("archival_watermark") or {}
        searched = set(watermark.get("searched_tess_sectors") or [])
        avail = set(capabilities.get("available_tess_sectors") or [])
        attempts = [*entry.get("history", []), entry]
        stamps = [attempt["capabilities"] for attempt in attempts if isinstance(attempt.get("capabilities"), dict)]
        has_verified_watermark = bool(searched and watermark.get("searched_archives"))
        if (not (avail - searched)) and any(
            s.get("inputs_sha256") == capabilities.get("inputs_sha256")
            and s.get("gate_rederivation", 0) >= capabilities.get("gate_rederivation", 0)
            and s.get("gaia_dr4", 0) >= capabilities.get("gaia_dr4", 0)
            and s.get("sg1_ground", 0) >= capabilities.get("sg1_ground", 0)
            and s.get("detection_floor", 0) >= capabilities.get("detection_floor", 0)
            and s.get("closure_rules", 0) >= capabilities.get("closure_rules", 0)
            and s.get("suspected_eb", 0) >= capabilities.get("suspected_eb", 0)
            and watermark.get("gaia_dr4") != "retryable"
            and (
                (s.get("archival_ceiling", 0) >= capabilities.get("archival_ceiling", 0)
                 and s.get("archival_ceiling", 0) >= 1)
                or (has_verified_watermark and capabilities.get("archival_ceiling", 0) <= 1)
            )
            for s in stamps
        ):
            return False
    attempts = [*entry.get("history", []), entry]
    stamps = [attempt["capabilities"] for attempt in attempts if isinstance(attempt.get("capabilities"), dict)]
    ignore = {"inputs_sha256", "available_tess_sectors"}
    already_covered = any(
        s.get("inputs_sha256") == capabilities.get("inputs_sha256")
        and all(s.get(name, 0) >= value for name, value in capabilities.items() if name not in ignore)
        for s in stamps
    )
    if not already_covered:
        return True
    if entry.get("target", {}).get("disposition") == "t2_archival_ceiling":
        watermark = entry.get("archival_watermark") or entry.get("diagnostics", {}).get("archival_watermark") or {}
        searched = set(watermark.get("searched_tess_sectors") or [])
        avail = set(capabilities.get("available_tess_sectors") or [])
        if avail - searched:
            return True
    return False


def _live_available_tess_sectors(target, previous, options, cache=None):
    """Query live TESScut sectors for a parked t2_archival_ceiling target to detect new MAST releases."""
    if not options.use_tesscut:
        return []
    if (previous is None
            or previous.get("target", {}).get("tier") != "T2"
            or previous.get("target", {}).get("disposition") != "t2_archival_ceiling"):
        return []
    ra = _number(target.get("ra_deg"))
    dec = _number(target.get("dec_deg"))
    if ra is None or dec is None:
        return []
    key = _key(target)
    if cache is not None and key in cache:
        return cache[key]
    sectors = []
    try:
        res = triage_tesscut.query_tesscut_sectors(ra, dec)
        if res.get("state") == "passed" and isinstance(res.get("sectors"), list):
            sectors = sorted(int(s) for s in res["sectors"] if isinstance(s, int))
    except (OSError, ValueError, RuntimeError):
        sectors = []
    if cache is not None:
        cache[key] = sectors
    return sectors


def run_batches(*, root: Path, handbacks_dirs, peer_plans_dir, spoc_db: Path, state_dir: Path,
                progress_file: Path, workers_file: Path, output_dir: Path, run: str = "v7",
                batch_size: int = 20, max_batches: int = 0, workers: int = 6, options: Options = Options(),
                stop: Event | None = None, exofop_max_age_hours: float = 24, notify=print) -> int:
    """Run finite local batches and checkpoint each completed TIC before publishing progress."""
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,28}", run) or batch_size < 1 or max_batches < 0
            or not 1 <= workers <= 16 or not 0 <= options.max_held_out_sectors <= 60
            or options.top_inconclusive < 0 or not math.isfinite(exofop_max_age_hours) or exofop_max_age_hours < 0):
        raise ValueError("Invalid triage run or worker, batch, sector or cache limits")
    options.eb_rule.validate()
    stop = Event() if stop is None else stop
    ledger_file = state_dir / "t2_triage_ledger.json"
    status = WorkerStatus(workers_file)
    with file_lock(state_dir / ".t2_triage.lock"):
        try:
            status.clear()
            ledger = _load_document(ledger_file, LEDGER_SCHEMA, {"targets": {}, "active": None})
            # A Drive ledger commits its matching progress last. Consume that snapshot
            # on a direct CLI restore just as the notebook does on a fresh Colab VM.
            if "checkpoint_progress" in ledger:
                committed = ledger.pop("checkpoint_progress")
                if committed is not None:
                    if (not isinstance(committed, dict) or committed.get("schema") != PROGRESS_SCHEMA
                            or not isinstance(committed.get("batches"), list)):
                        raise ValueError("Invalid committed triage progress in Drive ledger")
                    progress = committed
                else:
                    progress = {"schema": PROGRESS_SCHEMA, "batches": []}
                atomic_write_json(progress_file, progress)
                atomic_write_json(ledger_file, ledger)
            else:
                progress = _load_document(progress_file, PROGRESS_SCHEMA, {"batches": []})
            finished = {row["cycle"] for row in progress["batches"]}
            attempted = set()
            inventory = None
            live_sector_cache = {}
            batch_count = 0
            prefix = f"t2-triage-{run}-b"
            while not stop.is_set() and (max_batches == 0 or batch_count < max_batches):
                batch = ledger["active"]
                if batch and not batch["cycle"].startswith(prefix):
                    raise ValueError("Active triage batch belongs to a different --run")
                if batch and batch["cycle"] in finished:
                    ledger["active"] = None
                    atomic_write_json(ledger_file, ledger)
                    continue
                if batch is None:
                    if inventory is None:
                        discovered = discover_targets(handbacks_dirs, peer_plans_dir=peer_plans_dir, progress=notify,
                                                      mirror_dir=state_dir / "stage_mirror")
                        if not discovered:
                            break
                        catalog, receipt = fetch_exofop_tois(state_dir / "exofop_tois.csv",
                                                             max_age_hours=exofop_max_age_hours)
                        inventory = build_inventory(discovered, catalog, spoc_db=spoc_db, eb_rule=options.eb_rule)
                        for rank, target in enumerate((r for r in inventory if r["bucket"] == "TOP_INCONCLUSIVE"), 1):
                            target["runner_up_rank"] = rank
                    pending, capabilities, previous_keys = [], {}, {}
                    # Held targets nearest to T3 go first; the sort is stable, so the rest keep inventory order.
                    ranked = sorted(inventory, key=lambda tgt: triage_gates.near_t3_rank(
                        _prior_triage_entry(tgt, ledger["targets"])[1]))
                    for target in ranked:
                        key = _key(target)
                        if key in attempted:
                            continue
                        target["follow_held_out"] = (options.exhaustive or target["bucket"] == "T3_PRIORITY_1"
                                                     or target.get("runner_up_rank", math.inf) <= options.top_inconclusive)
                        stamp = _triage_capabilities(target, options)
                        previous_key, previous = _prior_triage_entry(target, ledger["targets"])
                        if previous is not None and not _triage_needs_retry(previous, stamp, options.eb_rule):
                            live_sectors = _live_available_tess_sectors(target, previous, options, live_sector_cache)
                            if live_sectors:
                                stamp["available_tess_sectors"] = sorted(
                                    set(stamp.get("available_tess_sectors") or []) | set(live_sectors)
                                )
                            if not _triage_needs_retry(previous, stamp, options.eb_rule):
                                continue
                        pending.append(target)
                        capabilities[key] = stamp
                        if previous_key is not None:
                            previous_keys[key] = previous_key
                        if len(pending) == batch_size:
                            break
                    if not pending:
                        break
                    # Include ledger history when progress was restored separately or
                    # is absent; never reuse a cycle holding a checkpointed receipt.
                    cycles = set(finished)
                    for entry in ledger["targets"].values():
                        cycles.update(item.get("cycle", "") for item in [*entry.get("history", []), entry])
                    index = max((int(cycle[len(prefix):]) for cycle in cycles
                                 if cycle.startswith(prefix) and cycle[len(prefix):].isdigit()), default=0) + 1
                    batch = {"cycle": f"{prefix}{index:02d}", "started_utc": now_utc(), "pending": pending,
                             "options": asdict(options), "exofop": receipt,
                             "capabilities": capabilities, "previous_keys": previous_keys,
                             "inventory_buckets": dict(Counter(r["bucket"] for r in inventory)), "results": {}}
                    ledger["active"] = batch
                    atomic_write_json(ledger_file, ledger)

                def finish(target, row, digest, diagnostics=None, *, batch=batch):
                    key = _key(target)
                    batch["results"][key] = row
                    if diagnostics is not None:
                        batch.setdefault("diagnostics", {})[key] = diagnostics
                    batch["pending"].remove(target)
                    if row["tier"] != "incomplete":
                        # Legacy active batches have no frozen capabilities; their reused
                        # receipts must never be credited with the upgraded checks.
                        previous_key = batch.get("previous_keys", {}).get(key)
                        if previous_key is None:
                            previous_key, _ = _prior_triage_entry(target, ledger["targets"])
                        previous = ledger["targets"].get(previous_key) if previous_key else None
                        entry = {"cycle": batch["cycle"], "result_sha256": digest,
                                 "identity_slugs": list(dict.fromkeys(
                                     [*(previous or {}).get("identity_slugs", []), *target["identity_slugs"]])),
                                 "target": row}
                        if key in batch.get("capabilities", {}):
                            entry["capabilities"] = batch["capabilities"][key]
                        if diagnostics is not None:
                            entry["diagnostics"] = diagnostics
                            if "archival_watermark" in diagnostics:
                                entry["archival_watermark"] = diagnostics["archival_watermark"]
                        if previous is not None:
                            entry["history"] = [*previous.get("history", []),
                                                {k: v for k, v in previous.items() if k != "history"}]
                            if previous_key != key:
                                del ledger["targets"][previous_key]
                        ledger["targets"][key] = entry
                    atomic_write_json(ledger_file, ledger)
                    attempted.add(key)
                    notify(f"Checkpointed {target['slug']} in {batch['cycle']} ({row['disposition']})")

                # Workers iterate a frozen list while the controller commits completed targets.
                work = {**batch, "pending": list(batch["pending"])}
                _run_jobs(root, work, state_dir, output_dir, workers, status, stop, finish)
                if batch["pending"]:
                    break
                rows = [batch["results"][key] for key in sorted(batch["results"])]
                summary = _summarize_batch(batch["cycle"], batch["started_utc"], rows, batch["inventory_buckets"])
                if batch.get("diagnostics"):
                    summary["diagnostics"] = batch["diagnostics"]
                atomic_write_json(output_dir / batch["cycle"] / "BATCH.json", summary)
                progress["batches"].append(summary)
                atomic_write_json(progress_file, progress)
                finished.add(batch["cycle"])
                attempted.update(batch["results"])
                ledger["active"] = None
                atomic_write_json(ledger_file, ledger)
                batch_count += 1
                notify(f"Completed {batch['cycle']} {summary['counts']}")
            return batch_count
        finally:
            status.clear()
