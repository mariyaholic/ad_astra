"""Triage completed T2 handbacks with bounded, event-specific archive follow-up."""
from __future__ import annotations

import csv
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
from urllib.request import urlopen

from . import spoc_index, t3_packets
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
_SECTOR = re.compile(r"(?:^|-)s([0-9]{1,4})(?:-|$)")
_REJECTED_TOI = {"FP", "FA", "APC"}


@dataclass(frozen=True)
class Options:
    run_prf: bool = True
    exhaustive: bool = False
    max_held_out_sectors: int = 4
    top_inconclusive: int = 4
    purge_scratch: bool = True


class Interrupted(Exception):
    """A worker reached a checkpoint after the controller requested shutdown."""


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _number(value):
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


def discover_targets(handbacks_dirs, *, peer_plans_dir: Path | None = None) -> list[dict]:
    """Read compact T2 summaries from completed sweep and recovery capsules.

    Peer plans supply source metadata for a matching capsule ID. A plan alone
    supplies neither a completed T2 result nor an observed sector.
    """
    targets = []
    for capsule in sorted(set(_capsules(handbacks_dirs))):
        manifest_path = capsule / "HANDBACK.json"
        if manifest_path.is_symlink():
            continue
        handback = _read(manifest_path)
        lineage_path = capsule / "LINEAGE.json"
        lineage = _read(lineage_path, {}).get("targets", {}) if not lineage_path.is_symlink() else {}
        hid = handback.get("id", capsule.name)
        plan_path = peer_plans_dir / hid / "PLAN.json" if peer_plans_dir and _SLUG.fullmatch(hid) else None
        peer = _read(plan_path, {}).get("targets", {}) if plan_path else {}
        digest = sha256_file(manifest_path)
        for slug in _t2_rows(handback):
            stage = capsule / "targets" / slug / "T2"
            if not stage.resolve().is_relative_to(capsule.resolve()) or not all(
                (stage / name).is_file() and (stage / name).resolve().is_relative_to(stage.resolve())
                for name in STAGE_FILES
            ):
                continue
            record = _read(stage / "sky_record.json")
            if record.get("status") != "completed":
                continue
            position = next(iter(record.get("targets", [])), {})
            source_path = stage / "SOURCE_ROW.json"
            source = {**peer.get(slug, {}), **lineage.get(slug, {}),
                      **(_read(source_path, {}) if not source_path.is_symlink() else {})}
            tic = _tic(source.get("tic") or position.get("tic"))
            name = position.get("name") or source.get("name") or slug
            targets.append({
                "slug": slug, "name": name, "tic": tic,
                "ra_deg": _number(position.get("ra_deg", source.get("ra_deg"))),
                "dec_deg": _number(position.get("dec_deg", source.get("dec_deg"))),
                "frame": position.get("frame"), "epoch": position.get("epoch"),
                "position_source": position.get("position_source"),
                "tmag": _number(source.get("tmag")), "source_row": source,
                "handback": hid, "stage": str(stage.resolve()),
                "packed_utc": handback.get("packed_utc") or handback.get("verified_utc"),
                "handback_sha256": digest,
            })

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
        prior = unique.setdefault(_key(target), dict(target, identity_slugs=[]))
        if slug not in prior["identity_slugs"]:
            prior["identity_slugs"].append(slug)
    return list(unique.values())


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
                        names.extend(prefix + name for name in (*STAGE_FILES, "SOURCE_ROW.json")
                                     if prefix + name in capsule_manifest)
                # The handback receipt is excluded from the capsule manifest.
                storage.pull(rel, directory, files=names, route=route)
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
    m = _SECTOR.search(str(product))
    return int(m[1]) if m else None


def _state(value):
    if isinstance(value, dict):
        value = value.get("state")
    if isinstance(value, (tuple, list)):
        value = next(iter(value), None)
    return value if isinstance(value, str) and value in _STATES else "not_tested"


def _phase_hit(mid, row, wanted, duration_h):
    period, epoch = row.get("period_days"), row.get("t0_bjd")
    if not period or period <= 0 or epoch is None:
        return None
    cycles = (mid - epoch) / period - wanted
    offset = abs(cycles - round(cycles)) * period
    duration = max(duration_h, row.get("duration_h") or 0) / 24
    error = math.hypot(row.get("epoch_err_days") or 0, cycles * (row.get("period_err_days") or 0))
    return offset if offset <= min(0.10 * period, max(0.025 * period, 0.5 * duration + 3 * error)) else None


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


def _measure_gate(event, sky_checks, nulls, siblings, own):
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
    for row in siblings:
        for key, phase in (("primary", 0), ("secondary", 0.5)):
            distance = _phase_hit(mid, row, phase, duration)
            if distance is not None:
                collision[key].append({"toi": row["toi"], "offset_days": distance, "disp": row["disp"]})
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
    elif states["secondary"] == "failed" or any(row["disp"] in {"EB", "NEB"} for row in collision["secondary"]):
        known = "closed_secondary_eb"

    if known or rejected_catalog_source or collision["secondary"] or states["siblings"] == "failed":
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
        "null_exceed": k, "null_covered": n, "injection": injection, "clean_null": clean_null,
        "bucket": bucket, "closure": failed or known,
        "exofop_disposition": own["disp"] if own else None,
    }


def _source_inputs(stage: Path) -> dict:
    files = {name: sha256_file(stage / name) for name in STAGE_FILES}
    source = stage / "SOURCE_ROW.json"
    if source.is_file() and not source.is_symlink():
        files[source.name] = sha256_file(source)
    return files


def build_inventory(targets, catalog, *, spoc_db: Path) -> list[dict]:
    """Rank every T2 by its strongest admissible defining event."""
    inventory = []
    for target in targets:
        stage = Path(target["stage"])
        sky, vet, null, aliases = (_read(stage / name) for name in STAGE_FILES)
        siblings = catalog.get(target["tic"], [])
        name = re.fullmatch(r"TOI[- ](\d+(?:\.\d+)?)", target["name"], re.IGNORECASE)
        own = next((row for row in siblings if name and _number(row["toi"]) == _number(name[1])), None)
        products = {p.get("id", p.get("product_id")) for p in sky.get("products", [])} - {None}
        candidates = aliases.get("candidates", [])
        sky_checks = {c["name"]: c["state"] for c in sky.get("checks", [])}
        prior = sky_checks.get("Event-time prior art", "not_tested")
        events = []
        for ev in vet.get("events", []):
            product = ev.get("product")
            products.add(product)
            fit = ev.get("fit") or {}
            mid, duration = _number(fit.get("mid_bjd")), _number(fit.get("duration_h"))
            if (not ev.get("label") or ev["label"] in sky.get("rejected_events", []) or mid is None
                    or not duration or type(fit.get("n_in")) is not int or fit["n_in"] < 4):
                continue
            if not any(row.get("product") == product and (
                (epoch := _number(row.get("event_bjd"))) is not None and abs(epoch - mid) <= duration / 48
            ) for row in candidates):
                continue
            result = _measure_gate(ev, sky_checks, null.get("events", []), siblings, own)
            if result:
                events.append(result)
        sectors = {value for product in products if (value := _sector(product)) is not None}
        sectors.update(ev["sector"] for ev in vet.get("events", []) if type(ev.get("sector")) is int)
        # A clean event can outrank other events from the same TIC. A known or
        # rejected event cannot close a TIC with a separate unresolved event.
        events.sort(key=lambda ev: (ev["closure"] is not None, BUCKETS.index(ev["bucket"]),
                                    not ev["clean_null"], -ev["snr"], ev["mid_bjd"], ev["label"] or ""))
        best = events[0] if events else None
        extra = {}
        if target["tic"]:
            for row in spoc_index.lookup_spoc_lcs(target["tic"], max_products=4096, db_path=spoc_db):
                match = _LC_ID.fullmatch(row["product_id"])
                if (match and int(match[1]) == row["sector"] and int(match[2]) == target["tic"]
                        and row["sector"] not in sectors):
                    extra.setdefault(row["sector"], row["product_id"])
        inventory.append({
            **target, "bucket": best["bucket"] if best else "ARTIFACT_OR_WEAK",
            "best_event": best, "events": events, "catalog_tois": siblings, "event_time_prior_art": prior,
            "used_sectors": sorted(sectors), "products": sorted(products - {None}),
            "held_out_products": [{"sector": sec, "product_id": pid} for sec, pid in sorted(extra.items())],
            "inputs": _source_inputs(stage),
        })
    return sorted(inventory, key=lambda target: (
        BUCKETS.index(target["bucket"]), not (target["best_event"] or {}).get("clean_null"),
        -len(target["held_out_products"]), -(target["best_event"] or {}).get("snr", 0), target["slug"],
    ))


def _checkpoint(stop: Event):
    if stop.is_set():
        raise Interrupted


def _fetch_product(product: str, destination: Path, cap: int) -> dict:
    urls = spoc_index.spoc_urls_for_product(product)
    if not urls:
        raise ValueError("Unrecognized SPOC product ID")
    url, receipt = spoc_index.fetch_spoc_product(urls, destination, timeout_s=30, max_bytes=cap)
    if receipt.get("truncated") or not destination.is_file() or destination.stat().st_size > cap:
        raise ValueError("SPOC product exceeds its byte cap")
    return {"product_id": product, "archive": "MAST", "url": url, "bytes": receipt["bytes"],
            "sha256": receipt["sha256"], "retrieved_utc": now_utc()}


def _load_spoc(path, target, sector):
    """Read one SPOC sector, verifying the header before constructing BJD_TDB times."""
    from types import SimpleNamespace

    import numpy as np
    from astropy.io import fits

    with fits.open(path, memmap=True) as hdus:
        header, primary, tab = hdus[1].header, hdus[0].header, hdus[1].data
        if (primary.get("TICID") != target["tic"] or primary.get("SECTOR") != sector
                or header.get("TIMESYS") != "TDB" or header.get("TIMEUNIT") != "d"
                or header.get("TIMEREF") != "SOLARSYSTEM" or header.get("BJDREFI") != 2457000):
            raise ValueError("Unexpected SPOC TIC, sector or time convention")
        ref = header["BJDREFI"] + header.get("BJDREFF", 0) + header.get("TIMEZERO", 0)
        t = np.asarray(tab["TIME"], float) + ref
        q = np.asarray(tab["QUALITY"], int)
        cols = {key: np.asarray(tab[key], float) for key in
                ("SAP_FLUX", "PDCSAP_FLUX", "PDCSAP_FLUX_ERR", "SAP_BKG") if key in tab.names}
        meta = {key: primary.get(key) for key in ("PROCVER", "DATA_REL", "CAMERA", "CCD", "DATE-OBS", "DATE-END")}
    idx = np.argsort(t, kind="stable")
    t, q, cols = t[idx], q[idx], {key: col[idx] for key, col in cols.items()}
    spacing = np.diff(t[np.isfinite(t)])
    if spacing.size < 30 or not 110 <= np.median(spacing) * 86400 <= 130:
        raise ValueError("SPOC light curve does not have verified two-minute cadences")
    ok = np.isfinite(t) & (q == 0)
    for key in ("SAP_FLUX", "PDCSAP_FLUX"):
        ok &= np.isfinite(cols[key]) & (cols[key] > 0)
    if not np.any(ok):
        raise ValueError("SPOC light curve contains no good-quality positive fluxes")
    for key in ("SAP_FLUX", "PDCSAP_FLUX"):
        scale = np.median(cols[key][ok])
        cols[key] /= scale
        if key == "PDCSAP_FLUX" and "PDCSAP_FLUX_ERR" in cols:
            cols["PDCSAP_FLUX_ERR"] /= scale
    return SimpleNamespace(t=t, q=q, ok=ok, col=cols), meta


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
    scatter = int(np.count_nonzero((delta <= duration) & ((lc.q & (2048 | 4096)) != 0)))
    state = "inconclusive" if scatter else "passed"
    z = None
    if "SAP_BKG" in lc.col:
        bkg = lc.col["SAP_BKG"]
        inside = (delta <= duration / 2) & lc.ok & np.isfinite(bkg)
        flank = (delta > duration) & (delta <= 3 * duration) & lc.ok & np.isfinite(bkg)
        if inside.sum() >= 3 and flank.sum() >= 10:
            noise = robust_sigma(bkg[flank])
            if noise > 0:
                z = float((np.median(bkg[inside]) - np.median(bkg[flank])) / noise)
                state = ("failed" if scatter and abs(z) >= 5 else
                         "inconclusive" if scatter or abs(z) >= 3 else "passed")
    return {"gap_sap": gap, "scattered_light": {"state": state, "flagged": scatter, "background_z": z},
            "sap_depth_ppm": sap.get("depth_ppm")}


def _nearest_catalog(mid, duration_h, siblings):
    return [{"toi": row["toi"], "kind": name, "offset_days": offset}
            for row in siblings for name, phase in (("primary", 0), ("half_period", 0.5))
            if (offset := _phase_hit(mid, row, phase, duration_h)) is not None]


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
                        "state": "failed" if drift else "passed" if any(
                            v["state"] == "detected" for v in trials) else "inconclusive"})
    return results


def analyze_sector(path, provenance, target, aliases, stop):
    """Analyze and release one sector's calibrated arrays before the next download."""
    from .campaign.vet import sinusoidal_variability_guard

    lc, header = _load_spoc(path, target, provenance["sector"])
    event, siblings = target["best_event"], target["catalog_tois"]
    dips = _sliding_boxes(lc, event, siblings, stop)
    _checkpoint(stop)
    variability = sinusoidal_variability_guard(lc, siblings)
    item = {**provenance, "mission": "TESS", "instrument": "TESS SPOC 120-s",
            "time_bjd_tdb": lc.t, "flux": lc.col["PDCSAP_FLUX"],
            "flux_err": lc.col.get("PDCSAP_FLUX_ERR"), "quality": lc.q}
    independent = t3_packets.check_independent_sky(
        target, defining_events=[dict(event, fit=event)], period_aliases=aliases,
        discovery_products=target["products"], discovery_sectors=target["used_sectors"],
        adapters={"MAST": [item]}, max_products=1,
    )
    for trial in independent["tested_epochs"]:
        if trial["state"] != "detected":
            continue
        mid = trial["predicted_bjd_tdb"]
        trial["guards"] = _event_guards(lc, mid, trial["duration_days"], t3_packets._measure_window)
        trial["catalog_matches"] = _nearest_catalog(mid, trial["duration_days"] * 24, siblings)
    return {**provenance, "headers": header, "time_standard": "BJD_TDB", "cadence_s": 120,
            "n_good": int(lc.ok.sum()), "sliding_dips": dips, "variability": variability,
            "catalog_recovery": _catalog_recovery(lc, event, siblings, dips), "independent": independent}


def _held_out(target, aliases, scratch, options, stop):
    results = []
    for product in target["held_out_products"][:options.max_held_out_sectors]:
        _checkpoint(stop)
        pid = product["product_id"]
        path = scratch / pid
        try:
            provenance = _fetch_product(pid, path, MAX_LC_BYTES)
            _checkpoint(stop)
            results.append(analyze_sector(path, {**provenance, **product}, target, aliases, stop))
        except (ImportError, OSError, RuntimeError, ValueError, KeyError) as exc:
            results.append({**product, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            if options.purge_scratch:
                path.unlink(missing_ok=True)
    return results


def _held_out_decision(results, event):
    if any(row["state"] == "failed" for result in results for row in result.get("catalog_recovery", [])):
        return "closed_ephemeris_drift", False
    vetoed = set()
    clean = set()
    for result in results:
        independent = result.get("independent", {})
        if independent.get("truncated_aliases"):
            vetoed.update(row["period_days"] for row in independent["truncated_aliases"])
        for trial in independent.get("tested_epochs", []):
            period = trial["period_days"]
            if trial["state"] in {"ruled_out", "inconsistent_dip"}:
                vetoed.add(period)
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
    # A catalog collision in a repeat window alone does not identify the discovery dip.
    return None, bool(clean - vetoed)


def _gaia_field(target, event, out):
    """Fetch a small Gaia DR3 field when the T2 vet has no reusable census."""
    from urllib.parse import urlencode
    from .throttle import wait as throttle

    ra, dec = target["ra_deg"], target["dec_deg"]
    if ra is None or dec is None:
        return None
    center = f"POINT('ICRS',{ra:.9f},{dec:.9f})"
    query = (
        "SELECT TOP 100 source_id,ra,dec,pmra,pmdec,phot_g_mean_mag AS g, "
        f"DISTANCE(POINT('ICRS',ra,dec),{center}) AS separation "
        "FROM gaiadr3.gaia_source WHERE 1=CONTAINS(POINT('ICRS',ra,dec),"
        f"CIRCLE('ICRS',{ra:.9f},{dec:.9f},0.017)) ORDER BY separation"
    )
    endpoint = "https://gea.esac.esa.int/tap-server/tap/sync"
    url = f"{endpoint}?{urlencode({'REQUEST': 'doQuery', 'LANG': 'ADQL', 'FORMAT': 'csv', 'QUERY': query})}"
    throttle(endpoint)
    with urlopen(url, timeout=25) as response:
        body = response.read(1024**2 + 1)
    if len(body) > 1024**2:
        raise ValueError("Gaia census exceeds its byte cap")
    text = body.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not {"source_id", "separation", "ra", "dec", "pmra", "pmdec"} <= set(reader.fieldnames or ()):
        raise ValueError("Invalid Gaia census response")
    rows = list(reader)
    if not rows:
        return None
    known = str(target["source_row"].get("gaia_dr3_id") or "")
    primary = next((row for row in rows if row["source_id"] == known), None) if known else rows[0]
    if primary is None or float(primary["separation"]) * 3600 > 3:
        return None
    if not known and len(rows) > 1 and float(rows[1]["separation"]) * 3600 < 3:
        return None
    if len(rows) >= 100:
        return None
    field = out / "gaia_dr3.csv"
    atomic_write_text(field, text)
    atomic_write_json(out / "gaia_dr3.receipt.json", {"archive": "Gaia DR3", "query": query,
                      "endpoint": endpoint, "retrieved_utc": now_utc(), "sha256": sha256_file(field)})
    event["gaia_neighbours"] = {"state": "done", "target_gaia": primary["source_id"], "source_file": field.name,
                                "neighbours": [{"source_id": row["source_id"]} for row in rows if row is not primary][:19]}
    return field


def _prf_fit(root, target, event, out, scratch, options, stop):
    import numpy as np

    from .analysis.prf import fit_deficit, source_model
    from .cloud_diagnostics import _prf as profile_packet

    pid = event.get("product")
    match = _LC_ID.fullmatch(pid or "")
    if not match or int(match[2]) != target["tic"]:
        return {"state": "not_tested", "note": "No exact SPOC TPF identity for the defining event."}

    input_errors = []

    def load_pixels(tgt, vetted):
        _checkpoint(stop)
        vetted = dict(vetted)
        gaia_path = (vetted.get("gaia_neighbours") or {}).get("source_file")
        census = (root / gaia_path).resolve() if gaia_path else None
        use_census = census and census.is_relative_to(root.resolve()) and census.is_file()
        product = pid.replace("_lc.fits", "_tp.fits")
        path = scratch / product
        try:
            if not use_census and _gaia_field(target, vetted, out) is None:
                return None
            rec = _fetch_product(product, path, MAX_PRF_BYTES)
            _checkpoint(stop)
            pixels = t3_packets._tpf_inputs(root if use_census else out, path, tgt, vetted, dict(rec, id=product))
            if pixels:
                pixels["provenance"]["url"] = rec["url"]
            return pixels
        except (ImportError, OSError, RuntimeError) as exc:
            input_errors.append(f"{type(exc).__name__}: {exc}")
            return None
        finally:
            if options.purge_scratch:
                path.unlink(missing_ok=True)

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
        return {"state": "not_tested", "note": input_errors[0] if input_errors else built["reason"],
                "retryable": bool(input_errors)}
    packet = built["packet"]
    result = profile_packet(out, packet, definition)
    if not result["ran"]:
        return {**result, "packet": packet}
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
    return {**result, "packet": packet, "planar_background": profiled}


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


def _triage_target(root, target, cycle, out, scratch, options, stop, emit, catalog_receipt):
    _checkpoint(stop)
    emit("triage_gate")
    event = target["best_event"]
    disposition = event["closure"] if event else None
    held, prf = [], {"state": "not_tested", "note": "The calibrated PRF check was outside this target's gate."}
    follow = target["follow_held_out"] and event is not None
    stage = Path(target["stage"])
    if _source_inputs(stage) != target["inputs"]:
        raise ValueError("T2 inputs changed after inventory")
    repeated = False
    if follow:
        emit("held_out")
        held = _held_out(target, _read(stage / "period_aliases.json"), scratch, options, stop)
        held_disposition, repeated = _held_out_decision(held, event)
        disposition = disposition or held_disposition
        if not disposition and _supports_variability(held, event):
            disposition = "closed_variability"
    _checkpoint(stop)
    loc = event["localization"] if event else "not_tested"
    crowded = event is not None and event["checks"]["crowding"] in {"inconclusive", "failed"}
    want_prf = options.run_prf and event is not None and (crowded or loc == "inconclusive" or repeated)
    if not disposition and want_prf:
        emit("prf_fit")
        try:
            prf = _prf_fit(root, target, event, out, scratch, options, stop)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            prf = {"state": "not_tested", "retryable": True, "note": f"{type(exc).__name__}: {exc}"}
        preference = _prf_disposition(prf, target["name"])
        prf["preference"] = preference
        if preference == "neighbor_preferred":
            disposition = "closed_prf_blend"
    _checkpoint(stop)
    emit("dispose")
    errors = [item["error"] for item in held if "error" in item]
    if prf.get("retryable"):
        errors.append(prf["note"])
    if disposition:
        tier = "closed"
    elif errors:
        tier, disposition = "incomplete", "incomplete_archive"
    elif (repeated and event["bucket"] in BUCKETS[:2] and event["clean_null"]
          and event["injection"] == "passed" and target["event_time_prior_art"] == "passed"
          and event["checks"]["gap"] == event["checks"]["scattered_light"] == "passed"
          and (loc == "passed" or prf.get("preference") == "target_preferred")
          and (not crowded or prf.get("preference") == "target_preferred")):
        tier, disposition = "T3", "promoted_t3"
    else:
        tier, disposition = "T2", "t2_held_inconclusive"
    finished = now_utc()
    transition = {"batch": cycle, "from_tier": "T2", "to_tier": tier, "disposition": disposition, "utc": finished}
    summary = {
        **{key: target[key] for key in ("slug", "name", "tic", "ra_deg", "dec_deg", "frame", "epoch", "tmag")},
        "batch": cycle, "time_scale": "BJD_TDB", "loc": loc, "source_url": (
            f"https://exofop.ipac.caltech.edu/tess/target.php?id={target['tic']}" if target["tic"] else None),
        "depth_ppm": (event or {}).get("depth_ppm"), "depth_err_ppm": (event or {}).get("depth_err_ppm"),
        "event_bjd": (event or {}).get("mid_bjd"), "period_days": None, "tier": tier, "disposition": disposition,
        "prior_tier": "T2", "transitions": [transition] if tier != "incomplete" else [],
    }
    return {"schema": "cygnus.t2_triage_target/1", "from_tier": "T2",
            "to_tier": tier if tier != "incomplete" else "T2", "disposition": disposition,
            "transitions": summary["transitions"], "target": summary, "bucket": target["bucket"],
            "discovery": {key: value for key, value in target.items() if key != "stage"},
            "exofop": catalog_receipt, "held_out": held, "prf": prf, "errors": errors}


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
        {"name": "Discovery localization", "state": target["loc"]},
        {"name": "Discovery event null", "state": "passed" if event.get("clean_null") else "inconclusive"},
        {"name": "Discovery event-time prior art", "state": _state(result["discovery"]["event_time_prior_art"])},
        {"name": "Calibrated PRF source preference", "state": _state(result["prf"]["state"])},
    ]
    for sector in result["held_out"]:
        independent = sector.get("independent", {})
        for label, state in (
            ("photometry", "not_tested" if sector.get("error") else "passed"),
            ("catalog primary recovery", "failed" if any(
                row["state"] == "failed" for row in sector.get("catalog_recovery", [])) else
             "passed" if any(row["state"] == "passed" for row in sector.get("catalog_recovery", [])) else
             "inconclusive" if sector.get("catalog_recovery") else "not_tested"),
            ("variability", _state(sector.get("variability"))),
            ("independent alias windows", _state(independent)),
        ):
            checks.append({"name": f"Sector {sector['sector']} {label}", "state": state})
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
             f"Discovery event BJD_TDB {target['event_bjd']} and depth {target['depth_ppm']} ± {target['depth_err_ppm']} ppm.",
             f"The empirical null recorded {event.get('null_exceed')}/{event.get('null_covered')} exceedances "
             "among covered trials. That count has finite resolution.", "",
             "| Check | State |", "| --- | --- |"]
    lines.extend(f"| {row['name']} | {row['state']} |" for row in checks)
    lines += ["", "[Measurements and receipts](TRIAGE.json)", "[Search log](SEARCH_LOG.md)"]
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    n_candidates = len(result["discovery"]["held_out_products"])
    atomic_write_text(out / "SEARCH_LOG.md", (
        f"# Archive search for {target['name']}\n\n"
        f"Source capsule {result['discovery']['handback']}. Discovery SPOC sectors "
        f"{result['discovery']['used_sectors']}. The local SPOC index returned {n_candidates} unused sectors "
        f"and this batch attempted {len(result['held_out'])}.\n\n"
        "Held-out windows use quality-zero 120-s photometry, a two-sided baseline and full flank scatter. "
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
    options = Options(**batch["options"])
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
            if result is not None and _key(result["target"]) != _key(target):
                raise ValueError(f"Triage receipt identity differs from the target in {receipt}")
            if result is None:
                result = _triage_target(root, target, cycle, out, scratch, options, stop, emit, batch["exofop"])
                emit("deliver")
                receipt = _write_target(out, result)
            return result["target"], sha256_file(receipt)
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
                    row, digest = future.result()
                except Interrupted:
                    continue
                finish(target, row, digest)
                submit(pool, lane)


def run_batches(*, root: Path, handbacks_dirs, peer_plans_dir, spoc_db: Path, state_dir: Path,
                progress_file: Path, workers_file: Path, output_dir: Path, run: str = "v7",
                batch_size: int = 20, max_batches: int = 0, workers: int = 6, options: Options = Options(),
                stop: Event | None = None, exofop_max_age_hours: float = 24, notify=print) -> int:
    """Run finite local batches and checkpoint each completed TIC before publishing progress."""
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,28}", run) or batch_size < 1 or max_batches < 0
            or not 1 <= workers <= 16 or not 0 <= options.max_held_out_sectors <= 4
            or options.top_inconclusive < 0 or not math.isfinite(exofop_max_age_hours) or exofop_max_age_hours < 0):
        raise ValueError("Invalid triage run or worker, batch, sector or cache limits")
    stop = Event() if stop is None else stop
    ledger_file = state_dir / "t2_triage_ledger.json"
    status = WorkerStatus(workers_file)
    with file_lock(state_dir / ".t2_triage.lock"):
        try:
            status.clear()
            ledger = _load_document(ledger_file, LEDGER_SCHEMA, {"targets": {}, "active": None})
            progress = _load_document(progress_file, PROGRESS_SCHEMA, {"batches": []})
            finished = {row["cycle"] for row in progress["batches"]}
            attempted = set()
            inventory = None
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
                        discovered = discover_targets(handbacks_dirs, peer_plans_dir=peer_plans_dir)
                        if not discovered:
                            break
                        catalog, receipt = fetch_exofop_tois(state_dir / "exofop_tois.csv",
                                                             max_age_hours=exofop_max_age_hours)
                        inventory = build_inventory(discovered, catalog, spoc_db=spoc_db)
                        for rank, target in enumerate((r for r in inventory if r["bucket"] == "TOP_INCONCLUSIVE"), 1):
                            target["runner_up_rank"] = rank
                    slugs_done = {alias for result in ledger["targets"].values() for alias in result["identity_slugs"]}
                    pending = [target for target in inventory if _key(target) not in attempted
                               and _key(target) not in ledger["targets"]
                               and not slugs_done.intersection(target["identity_slugs"])][:batch_size]
                    if not pending:
                        break
                    for target in pending:
                        target["follow_held_out"] = (options.exhaustive or target["bucket"] == "T3_PRIORITY_1"
                                                     or target.get("runner_up_rank", math.inf) <= options.top_inconclusive)
                    index = max((int(cycle.removeprefix(prefix)) for cycle in finished if cycle.startswith(prefix)),
                                default=0) + 1
                    batch = {"cycle": f"{prefix}{index:02d}", "started_utc": now_utc(), "pending": pending,
                             "options": asdict(options), "exofop": receipt,
                             "inventory_buckets": dict(Counter(r["bucket"] for r in inventory)), "results": {}}
                    ledger["active"] = batch
                    atomic_write_json(ledger_file, ledger)

                def finish(target, row, digest):
                    key = _key(target)
                    batch["results"][key] = row
                    batch["pending"].remove(target)
                    if row["tier"] != "incomplete":
                        ledger["targets"][key] = {"cycle": batch["cycle"], "result_sha256": digest,
                                                  "identity_slugs": target["identity_slugs"], "target": row}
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
