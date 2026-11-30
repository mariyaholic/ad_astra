"""Human review, precision-gated spectroscopy, and local T4 follow-up products."""
from __future__ import annotations

import hashlib
import json
import math
import re
import stat
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from . import cloud, skyrecord, t3_packets
from .campaign import tiers
from .campaign.reconcile import implied_radius_ratio
from .candidate_record import CandidateRecord
from .config import WORKTREE
from .fileio import atomic_write_json, atomic_write_text, sha256_file
from .ledger import now_utc

REVIEW_SCHEMA = "cygnus.human_review/1"
T4_RECEIPT_SCHEMA = "cygnus.t4_receipt/1"
T4_POSTERIORS_SCHEMA = "cygnus.t4_posteriors/1"
FOLLOWUP_SCHEMA = "cygnus.t4_followup/1"

PROMOTIONS = {"promote_vetted": "Vetted candidate",
              "promote_independent": "Independently supported candidate"}
DECISIONS = (*PROMOTIONS, "reject", "hold")
REVIEW_FILE = "REVIEW_SIGN_OFF.json"
REVIEWED_RECORD = "reviewed_sky_record.json"
REVIEWED_CANDIDATE = "REVIEWED_CANDIDATE.json"
SPECTRA_FILE = "T4_SPECTRA.json"
MAX_METADATA_BYTES = 16 * 1024**2
MAX_SPECTRAL_BYTES = 64 * 1024**2
SPECTRAL_FIELDS = ("wavelength", "flux", "mask", "velocities", "reference_kms")


def confined_path(root, value):
    """Accept a worktree-relative path or an absolute path inside the worktree."""
    root = Path(root).resolve()
    path = Path(value)
    if path.is_absolute():
        if not path.is_relative_to(root):
            raise ValueError("path is outside the worktree")
        value = path.relative_to(root).as_posix()
    elif isinstance(value, Path):
        value = path.as_posix()
    return cloud.inside(root, value)


def _source_root(target_dir, root):
    if root is not None:
        return Path(root).resolve()
    target_dir = target_dir.resolve()
    if target_dir.is_relative_to(WORKTREE):
        return WORKTREE
    for parent in target_dir.parents:
        if parent.name in skyrecord.SEARCH_DIRS:
            return parent.parent
        if parent.match(cloud.HANDBACK_BASE):
            return parent.parent.parent
    return target_dir


def _check_size(path, limit):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path.name} must be a regular file")
    if info.st_size > limit:
        raise ValueError(f"{path.name} exceeds the {limit // 1024**2} MiB size limit")


def _read_bytes(path, limit=MAX_METADATA_BYTES):
    _check_size(path, limit)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{path.name} exceeds the {limit // 1024**2} MiB size limit")
    return raw


def _metadata_digest(path, limit=MAX_METADATA_BYTES):
    _check_size(path, limit)
    checksum = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            size += len(chunk)
            if size > limit:
                raise ValueError(f"{path.name} exceeds the {limit // 1024**2} MiB size limit")
            checksum.update(chunk)
    return checksum.hexdigest()


def _object(raw, label):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return data


def _read(path):
    return _object(_read_bytes(path), path.name)


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _candidate_id(record, candidate_id=None):
    value = candidate_id if candidate_id is not None else record.get("candidate_id")
    if value is None:
        value = "CYG-" + record["id"].upper()
    if not isinstance(value, str):
        raise ValueError("candidate_id must be a working CYG-* identifier")
    return CandidateRecord(value).candidate_id


def _validate_source(source, root):
    if source.get("status") != "completed":
        raise ValueError("review requires a completed sky record")
    for rel in skyrecord.referenced_paths(source):
        cloud.inside(root, rel)
    known = cloud.inside(root, "docs/tier1_pack/NAME_RESOLUTIONS.json")
    if known.is_file():
        _check_size(known, MAX_METADATA_BYTES)
    problems = skyrecord.validate(source, root, skyrecord.known_positions(root))
    unknown = tiers.unmapped_checks([source])
    if unknown:
        problems.append(f"unmapped gate checks {sorted(unknown)}")
    if problems:
        raise ValueError(", ".join(problems))


def _spec_path(target_dir, record, root):
    rel = record.get("spec")
    declared = cloud.inside(root, rel) if rel is not None else None
    local = cloud.inside(target_dir, "SPEC.yaml")
    return local if local.exists() else declared


def _review_artifacts(target_dir, record, root):
    paths = {name: cloud.inside(target_dir, name)
             for name in ("T3_VERDICT.json", "diagnostics.json", "period_aliases.json")}
    paths["SPEC.yaml"] = _spec_path(target_dir, record, root)
    return {name: _metadata_digest(path)
            for name, path in paths.items() if path is not None and path.exists()}


def _verify_promotion(target_dir, source, root, source_digest, sign_off):
    if sign_off.get("schema") != REVIEW_SCHEMA:
        raise ValueError("invalid review schema")
    decision = sign_off.get("decision")
    if decision not in PROMOTIONS or not all(_nonblank(sign_off.get(k)) for k in ("reviewer", "rationale")):
        raise ValueError("a signed promotion is required")
    if sign_off.get("reviewed_evidence") != PROMOTIONS[decision]:
        raise ValueError("reviewed evidence differs from the signed promotion decision")
    utc = sign_off.get("utc")
    if not isinstance(utc, str) or "T" not in utc:
        raise ValueError("review utc must be a timezone-aware ISO-8601 timestamp")
    try:
        stamp = datetime.fromisoformat(utc.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("review utc must be a timezone-aware ISO-8601 timestamp") from exc
    if stamp.utcoffset() is None:
        raise ValueError("review utc must be a timezone-aware ISO-8601 timestamp")
    if sign_off.get("source_record_sha256") != source_digest:
        raise ValueError("sky_record.json checksum differs from the signed source")
    candidate_path = cloud.inside(target_dir, REVIEWED_CANDIDATE)
    if sign_off.get("reviewed_candidate_sha256") != _metadata_digest(candidate_path):
        raise ValueError(f"{REVIEWED_CANDIDATE} checksum differs from the signed candidate")
    bound = sign_off.get("bound_artifacts", {})
    if not isinstance(bound, dict):
        raise ValueError("review bound_artifacts must be a mapping of filenames to checksums")
    current = _review_artifacts(target_dir, source, root)
    for name in sorted(bound.keys() | current.keys()):
        if name not in current or bound.get(name) != current[name]:
            raise ValueError(f"{name} differs from the signed review artifacts")


def _review_record(source, decision, *, rejected):
    review = dict(source)
    tier = tiers.decide(source, rejection_note=rejected)
    if decision in PROMOTIONS:
        for check in source["checks"]:
            if check["state"] != "failed":
                continue
            name = check["name"]
            role, _ = tiers.classify(name) or (None, None)
            artifact_failed = (name.startswith("Dated follow-up T2 ") and
                               name.partition(": ")[2] in cloud.ARTIFACT_CHECKS)
            if (artifact_failed or role in ("loc_event", "loc_other", "vsx", "event_time") or
                    re.search(r"^Known-signal recovery\b|\bpositive[ -]control\b", name, re.IGNORECASE)):
                raise PermissionError(f"promotion blocked by failed check: {name}")
        if tier.tier not in ("T2", "T3", "T4"):
            raise PermissionError(f"promotion requires T2 or higher, target is at {tier.tier}")
        review["evidence"] = "Vetted candidate"
        tier = tiers.decide(review)
        if decision == "promote_independent" and tier.tier != "T4":
            raise PermissionError("independent promotion requires T4: " + ", ".join(tier.blockers))
        review["evidence"] = PROMOTIONS[decision]
    elif decision == "reject":
        review["outcome_note"] = "closed"
    return review, tiers.decide(review, rejection_note=rejected or decision == "reject")


def _candidate(source, review):
    audit = {}
    for check in source["checks"]:
        name = check["name"]
        if name in audit:
            name = f"{name} (check {len(audit) + 1})"
        audit[name] = check["state"]
    candidate = CandidateRecord(
        candidate_id=review["candidate_id"],
        evidence_level=review["reviewed_evidence"].lower().replace(" ", "_"),
        provenance={"source_record": skyrecord.FILENAME, "source_record_sha256": review["source_record_sha256"],
                    "products": source.get("products", []), "review": REVIEW_FILE,
                    "target": _target(source).get("name")},
        measured=source.get("measured", {}),
        audit=audit,
        reproduction={"source_record": skyrecord.FILENAME, "review": REVIEW_FILE},
        bottom_line=source["summary"],
    )
    candidate.demote_if_unvetted()
    candidate.validate_strict()
    return candidate


def record_review(root, target_dir, *, decision, reviewer, rationale, candidate_id=None, commit=None) -> dict:
    """Record a human decision alongside the source record."""
    root = Path(root).resolve()
    target_dir = confined_path(root, Path(target_dir).absolute())
    if decision not in DECISIONS or not _nonblank(reviewer) or not _nonblank(rationale):
        raise ValueError("a valid decision, nonblank reviewer and nonblank rationale are required")
    try:
        raw = _read_bytes(cloud.inside(target_dir, skyrecord.FILENAME))
        source = _object(raw, skyrecord.FILENAME)
        _validate_source(source, root)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        raise ValueError(f"invalid {skyrecord.FILENAME}: {exc}") from exc

    rejection = cloud.inside(target_dir, "REJECTION.md")
    reviewed, tier = _review_record(source, decision, rejected=rejection.exists())
    sign_off = {
        "schema": REVIEW_SCHEMA, "utc": now_utc(), "reviewer": reviewer.strip(),
        "rationale": rationale.strip(), "decision": decision, "prior_evidence": source.get("evidence"),
        "reviewed_evidence": reviewed.get("evidence"), "source_record_sha256": hashlib.sha256(raw).hexdigest(),
        "git_commit": commit, "target_id": source["id"], "candidate_id": _candidate_id(source, candidate_id),
        "tier_decision": tier.as_dict(), "bound_artifacts": _review_artifacts(target_dir, source, root),
    }
    if decision in PROMOTIONS:
        candidate = _candidate(source, sign_off)
        path = atomic_write_json(target_dir / REVIEWED_CANDIDATE, candidate.to_dict())
        sign_off["reviewed_candidate_sha256"] = _metadata_digest(path)
    if decision == "reject":
        sign_off["outcome_note"] = "closed"
        prior = _read_bytes(rejection).decode("utf-8").rstrip() + "\n\n" if rejection.exists() else ""
        atomic_write_text(rejection, prior + f"## Review by {sign_off['reviewer']} on {sign_off['utc']}\n\n"
                          f"{sign_off['rationale']}\n\n"
                          "Original measurements and checks are retained in the source sky record. [Source record](sky_record.json)\n")
    atomic_write_json(target_dir / REVIEWED_RECORD, reviewed)
    atomic_write_json(target_dir / REVIEW_FILE, sign_off)
    return sign_off


def _verify_reviewed_record(target_dir, source, root, sign_off):
    _validate_source(source, root)
    expected, tier = _review_record(source, sign_off["decision"],
                                    rejected=cloud.inside(target_dir, "REJECTION.md").exists())
    try:
        reviewed = _read(cloud.inside(target_dir, REVIEWED_RECORD))
    except FileNotFoundError:
        reviewed = source
    if (sign_off.get("target_id") != source["id"] or not _nonblank(sign_off.get("candidate_id")) or
            sign_off.get("prior_evidence") != source.get("evidence") or
            sign_off.get("reviewed_evidence") != expected["evidence"] or reviewed != expected):
        raise ValueError("reviewed record differs from the signed decision or source measurements")
    _candidate_id(source, sign_off["candidate_id"])
    if tier.tier != "T4":
        raise ValueError("T4 eligibility requires " + ", ".join(tier.blockers))
    if sign_off.get("tier_decision") != tier.as_dict():
        raise ValueError("signed tier decision differs from the recalculated decision")
    return reviewed


def verify_review_sign_off(target_dir, *, root=None) -> tuple[dict, dict]:
    """Recompute T4 eligibility from the record bound by the human sign-off."""
    target_dir = Path(target_dir)
    try:
        root = _source_root(target_dir, root)
        target_dir = confined_path(root, target_dir.absolute())
        sign_off = _read(cloud.inside(target_dir, REVIEW_FILE))
        raw = _read_bytes(cloud.inside(target_dir, skyrecord.FILENAME))
        source = _object(raw, skyrecord.FILENAME)
        _verify_promotion(target_dir, source, root, hashlib.sha256(raw).hexdigest(), sign_off)
        reviewed = _verify_reviewed_record(target_dir, source, root, sign_off)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise PermissionError(f"T4 requires a valid review sign-off: {exc}") from exc
    return sign_off, reviewed


def _number(value):
    try:
        return value if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _positive(value):
    return _number(value) is not None and value > 0


def _calibration(root, packet):
    keys = ("calib_archive", "calib_product_id", "calib_sha256", "calib_url")
    calibration = {key: packet.get(key) for key in keys}
    if not all(_nonblank(v) for v in calibration.values()):
        raise ValueError("calibration provenance requires " + ", ".join(keys))
    url = urlsplit(calibration["calib_url"])
    digest = calibration["calib_sha256"].lower()
    if (url.scheme != "https" or not url.hostname or url.username or url.password or
            not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("calibration provenance needs an HTTPS archive URL and a SHA-256")
    file = packet.get("calib_file")
    if file is not None:
        path = cloud.inside(root, file)
        if _metadata_digest(path, MAX_SPECTRAL_BYTES) != digest:
            raise ValueError("calibration file checksum mismatch")
    return {**calibration, "calib_sha256": digest, "calib_bytes_verified": file is not None}


def _npz_data(raw):
    from numpy.lib import format as npy

    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > 64 or sum(member.file_size for member in members) > MAX_SPECTRAL_BYTES:
                raise ValueError("spectra NPZ exceeds its decompressed size or member limit")
            names = set(archive.namelist())
            if len(names) != len(members):
                raise ValueError("spectra NPZ contains duplicate member names")
            data = {}
            for key in SPECTRAL_FIELDS:
                name = key + ".npy"
                if name not in names:
                    continue
                member = archive.getinfo(name)
                with archive.open(member) as stream:
                    version = npy.read_magic(stream)
                    if version == (1, 0):
                        shape, _, dtype = npy.read_array_header_1_0(stream)
                    elif version in ((2, 0), (3, 0)):
                        shape, _, dtype = npy.read_array_header_2_0(stream)
                    else:
                        raise ValueError(f"{name} uses an unsupported NPY version")
                    if (dtype.hasobject or not dtype.itemsize or any(length < 0 for length in shape) or
                            math.prod(shape) * dtype.itemsize != member.file_size - stream.tell()):
                        raise ValueError(f"{name} must have a non-object dtype and fit the declared member size")
                    stream.seek(0)
                    data[key] = npy.read_array(stream, allow_pickle=False)
            return data
    except (zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError("spectra_file contains an invalid NPZ archive") from exc


def _spectral_data(root, packet):
    import numpy as np

    from .analysis.spectra import C_KMS

    file = packet.get("spectra_file")
    digest = None
    if file is not None:
        path = cloud.inside(root, file)
        raw = _read_bytes(path, MAX_SPECTRAL_BYTES)
        digest = hashlib.sha256(raw).hexdigest()
        if "spectra_sha256" in packet and packet["spectra_sha256"] != digest:
            raise ValueError("spectral file checksum mismatch")
        if path.suffix == ".npz":
            data = _npz_data(raw)
        elif path.suffix == ".json":
            data = _object(raw, path.name)
        else:
            raise ValueError("spectra_file must be JSON or NPZ")
        packet = {**packet, **data}

    try:
        wave, flux, mask, grid, reference = (np.asarray(packet[key], dtype=float) for key in SPECTRAL_FIELDS)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("spectra need numeric wavelength, flux, mask, velocities and reference_kms") from exc
    if flux.ndim == 1:
        flux = flux[np.newaxis, :]
    if flux.ndim != 2 or not len(flux):
        raise ValueError("flux must contain at least one wavelength series")
    if wave.ndim == 1:
        wave = np.broadcast_to(wave, (len(flux), len(wave)))
    if (wave.shape != flux.shape or wave.shape[1] < 2 or
            mask.ndim != 2 or mask.shape[1] != 2 or not len(mask) or np.any(mask <= 0) or
            np.any(mask[:, 1] <= mask[:, 0]) or np.any(wave <= 0) or np.any(np.diff(wave, axis=1) <= 0) or
            grid.ndim != 1 or grid.size < 6 or np.any(np.diff(grid) <= 0) or np.any(np.abs(grid) >= C_KMS) or
            reference.ndim != 1 or len(reference) != len(flux) or
            not all(np.isfinite(a).all() for a in (wave, flux, mask, grid, reference))):
        raise ValueError("invalid spectral arrays or unmatched reference epochs")
    return wave, flux, mask, grid, reference, digest


def run_spectra_extract(root, target_dir, spectra_packet) -> dict:
    """Compare mask-CCF velocities against an independent pipeline before releasing RVs."""
    sign_off, _ = verify_review_sign_off(target_dir, root=root)
    from .analysis import spectra

    root, target_dir = Path(root).resolve(), Path(target_dir)
    packet = spectra_packet if isinstance(spectra_packet, dict) else _read(confined_path(root, spectra_packet))
    calibration = _calibration(root, packet)
    required = packet.get("required_kms", 0.010)
    if not _positive(required):
        raise ValueError("required_kms must be finite and positive")
    wave, flux, mask, grid, reference, digest = _spectral_data(root, packet)
    derived = []
    for wavelength, normalized_flux in zip(wave, flux):
        ccf = spectra.integrated_mask_ccf(wavelength, normalized_flux, mask, grid)
        if max(ccf) - min(ccf) <= 1e-10:
            raise ValueError("mask CCF has no measurable contrast")
        center = spectra.fit_mask_ccf(grid, ccf)["center_kms"]
        if not grid[0] < center < grid[-1]:
            raise ValueError("mask CCF center lies outside the interior of the trial grid")
        derived.append(center)
    gate = spectra.precision_gate(derived, reference, required_kms=required)
    passed = gate["state"] == "passed"
    result = {
        "state": "passed" if passed else "failed", "candidate_id": sign_off["candidate_id"],
        "source_record_sha256": sign_off["source_record_sha256"], "gate_passed": passed,
        "precision_gate": {k: v for k, v in gate.items() if k != "difference_kms"},
        "rms_difference_kms": gate.get("rms_difference_kms"), "required_kms": required,
        "calibration": calibration, "spectra_sha256": digest,
    }
    if passed:
        spectra.require_gate(gate)
        result["derived_rvs_kms"] = [v - derived[0] for v in derived]
        result["rv_zero_point"] = "relative to the first epoch in packet order"
    atomic_write_json(target_dir / SPECTRA_FILE, result)
    return result


def _source_spec(target_dir, record, root):
    path = _spec_path(target_dir, record, root)
    if path is None or not path.exists():
        return None, {}
    import yaml

    try:
        body = yaml.safe_load(_read_bytes(path))
    except yaml.YAMLError as exc:
        raise ValueError("target spec must contain valid YAML") from exc
    if not isinstance(body, dict):
        raise ValueError("target spec must contain a mapping")
    return path, body


def _target(data):
    if isinstance(data.get("target"), dict):
        return data["target"]
    targets = data.get("targets")
    return targets[0] if isinstance(targets, list) and len(targets) == 1 and isinstance(targets[0], dict) else {}


def _icrs(target):
    ra, dec = _number(target.get("ra_deg")), _number(target.get("dec_deg"))
    return (str(target.get("frame")).upper() == "ICRS" and
            ra is not None and 0 <= ra < 360 and dec is not None and -90 <= dec <= 90 and
            _nonblank(target.get("position_source")) and
            target.get("epoch") not in (None, "", "unverified"))


def _measurement_sources(target_dir, record, root=None):
    verdict_path = cloud.inside(target_dir, "T3_VERDICT.json")
    verdict = _read(verdict_path) if verdict_path.is_file() else {}
    spec_path, spec = _source_spec(target_dir, record, _source_root(target_dir, root))
    target = _target(record)
    spec_target = _target(spec)
    if verdict.get("record_id") not in (None, record["id"]):
        raise ValueError("T3 verdict belongs to another record")
    if spec_target and target and spec_target.get("name") not in (None, target.get("name")):
        raise ValueError("target in the spec differs from the sky record")
    if not _icrs(target) and _icrs(spec_target):
        target = spec_target
    # A campaign veto specifies the positive control. Its ephemeris is for the catalogued object.
    if spec.get("veto") or spec_target.get("catalogue_query"):
        spec_target = {k: v for k, v in spec_target.items() if k not in TRANSIT_FIELDS}
        spec = {k: v for k, v in spec.items() if k not in (*TRANSIT_FIELDS, "ephemeris")}
    sources = [(verdict_path, verdict, _target(verdict)),
               (target_dir / skyrecord.FILENAME, record, _target(record))]
    diagnostics_path = cloud.inside(target_dir, "diagnostics.json")
    if diagnostics_path.is_file():
        diagnostics = _read(diagnostics_path)
        if diagnostics.get("schema") == "cygnus.cloud_diagnostics/1":
            rejected = set(record.get("rejected_events", []))
            events = [event for event in diagnostics.get("defining_events", [])
                      if event.get("label") not in rejected and _positive(event.get("mid_bjd"))]
            measured = {key: diagnostics[key] for key in
                        ("period_aliases_days", "period_days", "period_err_days", "ephemeris_status")
                        if key in diagnostics}
            measured["measured_events"] = events
            if len(events) == 1:
                event = events[0]
                measured.update({key: event[key] for key in ("depth_ppm", "depth_err_ppm", "duration_h")
                                 if key in event})
                measured.update(t0_bjd=event["mid_bjd"], time_standard="BJD_TDB")
            sources.append((diagnostics_path, measured, {}))
    aliases_path = cloud.inside(target_dir, "period_aliases.json")
    if aliases_path.is_file():
        aliases = _read(aliases_path)
        if "candidates" in aliases or "allowed_periods_days" in aliases:
            aliases["period_aliases_days"] = t3_packets._alias_periods(aliases)
        sources.append((aliases_path, aliases, {}))
    return target, [*sources, (spec_path, spec, spec_target)]


TRANSIT_FIELDS = ("depth_ppm", "depth_err_ppm", "period_days", "period_err_days", "t0_bjd", "duration_h",
                  "a_rstar", "impact_parameter", "ephemeris_status")
ALIAS_FIELDS = ("alias_family", "aliases", "period_aliases", "period_aliases_days")
POSTERIOR_FIELDS = ("teff_k", "teff_err_k", "r_star_rsun", "r_star_err_rsun", "m_star_msun",
                    *TRANSIT_FIELDS[:-1], "rp_rstar", "rp_rearth", "rp_err_rearth", "mp_mearth", "mp_err_mearth")


def _lookup(sources, *keys):
    for path, body, target in sources:
        for group in ("measured", "ephemeris", "stellar", "parameters"):
            values = body.get(group)
            if isinstance(values, dict):
                for key in keys:
                    if key in values:
                        return values[key], path
        for values in (body, target):
            for key in keys:
                if key in values:
                    return values[key], path
    return None, None


def _ephemeris(sources):
    measurements = {key: _lookup(sources, key) for key in TRANSIT_FIELDS[:-1]}
    fields = {key: _number(value) for key, (value, _) in measurements.items()}
    state, _ = _lookup(sources, "ephemeris_status")
    for value_key, error_key in (("period_days", "period_err_days"), ("depth_ppm", "depth_err_ppm")):
        if fields[value_key] is None or measurements[value_key][1] != measurements[error_key][1]:
            fields[error_key] = None
    period = fields["period_days"]
    period_path = measurements["period_days"][1]
    aliases, _ = _lookup(sources, *ALIAS_FIELDS)
    for row in sources:
        if _positive(period) and row[0] == period_path:
            break
        earlier_aliases, _ = _lookup([row], *ALIAS_FIELDS)
        if isinstance(earlier_aliases, (list, dict)) and len(t3_packets._alias_periods(earlier_aliases)) > 1:
            state, aliases = "alias_family", earlier_aliases
            break
    if state in ("single_epoch", "alias_family", "unresolved") or not _positive(period):
        fields["period_days"] = fields["period_err_days"] = None
        state = "alias_family" if aliases or state == "alias_family" else "single_epoch"
        if state == "single_epoch" and len(_lookup(sources, "measured_events")[0] or []) > 1:
            state = "unresolved_period"
    else:
        state = "periodic"
    epoch_source = [row for row in sources if row[0] == measurements["t0_bjd"][1]]
    time_standard, _ = _lookup(epoch_source, "time_standard", "time_scale")
    if time_standard is not None and str(time_standard).upper() != "BJD_TDB":
        fields["t0_bjd"] = None
    return fields, state, aliases


def _transit_windows(target, period, t0, after, n_windows):
    import astropy.units as u
    from astropy.coordinates import EarthLocation, SkyCoord, solar_system_ephemeris
    from astropy.time import Time, TimeDelta
    from astropy.utils import iers

    coord = SkyCoord(target["ra_deg"] * u.deg, target["dec_deg"] * u.deg, frame="icrs")
    geocentre = EarthLocation.from_geocentric(0, 0, 0, unit=u.m)

    with iers.conf.set_temp("auto_download", False), solar_system_ephemeris.set("builtin"):
        threshold = Time(after, scale="utc", location=geocentre)
        threshold_bjd = threshold.tdb + threshold.light_travel_time(coord)
        epoch = Time(t0, format="jd", scale="tdb", location=geocentre)
        first = math.floor((threshold_bjd - epoch).to_value("day") / period) + 1
        cycles = range(first, first + n_windows)
        midpoints = epoch + TimeDelta([cycle * period for cycle in cycles], format="jd")
        geocentric = midpoints
        for _ in range(3):
            geocentric = midpoints - geocentric.light_travel_time(coord)
        geocentric.precision = 6
        return [{"cycle": cycle, "bjd_tdb": float(bjd), "utc": utc + "Z"}
                for cycle, bjd, utc in zip(cycles, midpoints.jd, geocentric.utc.isot)]


def _provenance(sources):
    return {path.name: _metadata_digest(path) for path, _, _ in sources if path is not None and path.is_file()}


def build_followup_packet(root, target_dir, *, after_utc=None, n_windows=5) -> dict:
    """Write a local follow-up draft using geocentric UTC transit predictions."""
    if type(n_windows) is not int or n_windows < 1:
        raise ValueError("n_windows must be a positive integer")
    after = datetime.fromisoformat((after_utc if after_utc is not None else now_utc()).replace("Z", "+00:00"))
    after = after.replace(tzinfo=timezone.utc) if after.tzinfo is None else after.astimezone(timezone.utc)
    target_dir = confined_path(root, Path(target_dir).absolute())
    record = _read(cloud.inside(target_dir, skyrecord.FILENAME))
    target, sources = _measurement_sources(target_dir, record, root)
    fields, state, aliases = _ephemeris(sources)
    hypotheses, _ = _lookup(sources, "competing_hypotheses", "competing")
    windows = []
    if state == "periodic":
        if not _positive(fields["t0_bjd"]):
            state = "missing_reference_epoch"
        elif not _icrs(target):
            state = "unverified_position"
        else:
            windows = _transit_windows(target, fields["period_days"], fields["t0_bjd"], after, n_windows)
    notes = {
        "periodic": "Linear ephemeris. UTC midpoints are geocentric. Timing variations and site visibility are outside this calculation.",
        "single_epoch": "No resolved period is recorded. Use the measured epoch for follow-up planning.",
        "alias_family": "The period remains an alias family. A unique sequence of midpoints cannot be predicted.",
        "unresolved_period": "The measured events leave the period unresolved.",
        "missing_reference_epoch": "A BJD_TDB reference epoch is needed to predict midpoints.",
        "unverified_position": "Verified ICRS coordinates are needed for the barycentric time conversion.",
    }
    packet = {
        "schema": FOLLOWUP_SCHEMA, "target_id": record["id"], "target": target,
        "after_utc": after.isoformat().replace("+00:00", "Z"), **fields,
        "tmag": _number(_lookup(sources, "tmag", "Tmag")[0]),
        "competing_hypotheses": hypotheses or [], "ephemeris_status": state, "windows": windows,
        "measured_events": _lookup(sources, "measured_events")[0] or [],
        "period_aliases": aliases,
        "timing_note": notes[state], "external_submission": False, "provenance": _provenance(sources),
    }
    lines = [f"# Follow-up for {target.get('name', record['id'])}", "", notes[state], "",
             "No external submission or observing request was sent.", ""]
    if fields["depth_ppm"] is not None:
        depth = fields["depth_ppm"]
        lines += [f"The recorded depth is {depth:g} ppm ({depth / 1000:g} ppt, {depth / 10000:g}%).", ""]
    if fields["t0_bjd"] is not None:
        lines += [f"The reference midpoint is {fields['t0_bjd']:.8f} BJD_TDB.", ""]
    if windows:
        lines += ["| Cycle | Midpoint (BJD_TDB) | Geocentric midpoint (UTC) |", "| --- | --- | --- |"]
        lines += [f"| {w['cycle']} | {w['bjd_tdb']:.8f} | {w['utc']} |" for w in windows]
    if hypotheses:
        lines += ["", "## Competing hypotheses", ""]
        lines += [f"- {item}" for item in (hypotheses if isinstance(hypotheses, list) else [hypotheses])]
    atomic_write_text(target_dir / "T4_FOLLOWUP.md", "\n".join(lines) + "\n")
    atomic_write_json(target_dir / "T4_FOLLOWUP.json", packet)
    return packet


def build_t4_posteriors(target_dir, *, root=None, spectra_result=None) -> dict:
    """Assemble measured parameters and conditional radius estimates."""
    target_dir = Path(target_dir)
    source_root = _source_root(target_dir, root)
    target_dir = confined_path(source_root, target_dir.absolute())
    raw = _read_bytes(cloud.inside(target_dir, skyrecord.FILENAME))
    source_digest = hashlib.sha256(raw).hexdigest()
    record = _object(raw, skyrecord.FILENAME)
    try:
        review_bytes = _read_bytes(cloud.inside(target_dir, REVIEW_FILE))
        review = _object(review_bytes, REVIEW_FILE)
        _verify_promotion(target_dir, record, source_root, source_digest, review)
    except (OSError, ValueError, TypeError):
        review = {}
    else:
        try:
            _verify_reviewed_record(target_dir, record, source_root, review)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError(f"T4 requires a valid reviewed sky record: {exc}") from exc

    target, sources = _measurement_sources(target_dir, record, source_root)
    fields, _, _ = _ephemeris(sources)
    fields.update({k: None for k in POSTERIOR_FIELDS if k not in fields})
    for key, aliases in {"teff_k": (), "teff_err_k": (), "r_star_rsun": ("radius_rsun",),
                         "r_star_err_rsun": ("radius_err_rsun",), "m_star_msun": ("mass_msun",)}.items():
        fields[key] = _number(_lookup(sources, key, *aliases)[0])

    assumptions = []
    if _positive(fields["depth_ppm"]):
        ratio = implied_radius_ratio(fields["depth_ppm"])
        fields["rp_rstar"] = ratio
        assumptions.append("Radius estimates assume a central, undiluted transit and use sqrt(depth_ppm × 1e-6).")
        if _positive(fields["r_star_rsun"]):
            radius = ratio * fields["r_star_rsun"] * 109.076
            fields["rp_rearth"] = radius
            depth_err, star_err = fields["depth_err_ppm"], fields["r_star_err_rsun"]
            if depth_err is not None and depth_err >= 0 and star_err is not None and star_err >= 0:
                fields["rp_err_rearth"] = radius * math.hypot(depth_err / (2 * fields["depth_ppm"]),
                                                            star_err / fields["r_star_rsun"])
                assumptions.append("Radius uncertainty propagates depth and stellar-radius errors as independent.")
    provenance = _provenance(sources)
    spectra_path = cloud.inside(target_dir, SPECTRA_FILE)
    if (spectra_result and spectra_result.get("gate_passed") is True and
            spectra_result.get("source_record_sha256") == provenance[skyrecord.FILENAME] and
            spectra_path.is_file() and spectra_result == _read(spectra_path)):
        rv_fit = spectra_result.get("rv_fit", {})
        if (spectra_result.get("precision_gate", {}).get("state") == "passed" and rv_fit.get("state") == "passed" and
                rv_fit.get("provenance") and _positive(rv_fit.get("mp_mearth"))):
            fields["mp_mearth"] = _number(rv_fit.get("mp_mearth"))
            error = _number(rv_fit.get("mp_err_mearth"))
            fields["mp_err_mearth"] = error if error is not None and error >= 0 else None
            provenance["rv_fit"] = rv_fit.get("provenance")
            provenance[SPECTRA_FILE] = _metadata_digest(spectra_path)
    if review:
        provenance[REVIEW_FILE] = hashlib.sha256(review_bytes).hexdigest()
    result = {
        "schema": T4_POSTERIORS_SCHEMA, "candidate_id": review.get("candidate_id") or _candidate_id(record),
        "evidence_level": review.get("reviewed_evidence", record.get("evidence")), "target": target,
        **fields, "assumptions": assumptions, "unmeasured": [k for k in POSTERIOR_FIELDS if fields[k] is None],
        "provenance": provenance,
    }
    atomic_write_json(target_dir / "T4_POSTERIORS.json", result)
    return result


def run_t4(root, target_dir, *, spectra_packet=None, after_utc=None, n_windows=5) -> dict:
    """Execute the local T4 workflow and bind its products to the reviewed source."""
    target_dir = Path(target_dir)
    sign_off, reviewed = verify_review_sign_off(target_dir, root=root)
    sign_off_sha256 = _metadata_digest(cloud.inside(target_dir, REVIEW_FILE))
    artifacts = ["T4_FOLLOWUP.json", "T4_FOLLOWUP.md", "T4_POSTERIORS.json"]
    spectra_result = None
    if spectra_packet is not None:
        spectra_result = run_spectra_extract(root, target_dir, spectra_packet)
        artifacts.append(SPECTRA_FILE)
    followup = build_followup_packet(root, target_dir, after_utc=after_utc, n_windows=n_windows)
    posteriors = build_t4_posteriors(target_dir, root=root, spectra_result=spectra_result)
    if (_metadata_digest(cloud.inside(target_dir, REVIEW_FILE)) != sign_off_sha256 or
            verify_review_sign_off(target_dir, root=root) != (sign_off, reviewed)):
        raise PermissionError("review changed during T4 execution")
    receipt = {
        "schema": T4_RECEIPT_SCHEMA, "utc": now_utc(), "tier": "T4", "target_id": sign_off["target_id"],
        "candidate_id": sign_off["candidate_id"], "evidence_level": sign_off["reviewed_evidence"],
        "source_record_sha256": sign_off["source_record_sha256"], "review_sign_off_sha256": sign_off_sha256,
        "spectra_state": spectra_result["state"] if spectra_result else "not_tested",
        "ephemeris_status": followup["ephemeris_status"], "unmeasured": posteriors["unmeasured"],
        "artifacts": {name: sha256_file(target_dir / name) for name in artifacts},
    }
    atomic_write_json(target_dir / "T4_RECEIPT.json", receipt)
    return receipt
