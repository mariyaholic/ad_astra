"""Offline tests for human review and the local T4 artifacts."""
from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime

import numpy as np
import pytest
import yaml

from cygnus import t4
from cygnus.analysis.spectra import C_KMS
from cygnus.candidate_record import CandidateRecord
from cygnus.fileio import atomic_write_json, sha256_file
from test_cloud_workflow import record


def read(directory, filename):
    return json.loads((directory / filename).read_text())


@pytest.fixture
def target(tmp_path):
    root = tmp_path / "worktree"
    directory = root / "campaigns" / "toi-2-01"
    directory.mkdir(parents=True)
    source = record(tier="T3")
    source["checks"] += [{"name": name, "state": "passed"} for name in
                         ("Event-depth injection-recovery", "Independent-epoch confirmation (T3)")]
    source.update(report="campaigns/toi-2-01/REPORT.md", spec="campaigns/toi-2-01/SPEC.yaml",
                  measured={"depth_ppm": 625, "depth_err_ppm": 25})
    (directory / "REPORT.md").write_text("# Synthetic test\n")
    (directory / "SPEC.yaml").write_text(yaml.safe_dump({
        "targets": [{**source["targets"][0], "period_days": 5., "t0_bjd": 2459000.,
                     "duration_h": 2.5, "tmag": 11.3, "period_err_days": 0.001}],
        "stellar": {"teff_k": 5800., "r_star_rsun": 1.1, "r_star_err_rsun": 0.1},
    }))
    atomic_write_json(directory / "sky_record.json", source)
    return root, directory


def sign(target, decision="promote_independent", **kwargs):
    return t4.record_review(*target, **{
        "decision": decision, "reviewer": "H. Reviewer", "rationale": "Reviewed the source and checks.",
        "candidate_id": "CYG-OFFLINE-01",
    } | kwargs)


def change_check(directory, name, state):
    source = read(directory, "sky_record.json")
    checks = [c for c in source["checks"] if not c["name"].startswith(name)]
    if state is not None:
        checks.append({"name": name, "state": state})
    source["checks"] = checks
    atomic_write_json(directory / "sky_record.json", source)


@pytest.mark.parametrize("overrides", [{"reviewer": " \t"}, {"rationale": "  "},
                                       {"decision": "approve"}, {"candidate_id": "TIC-100"}])
def test_review_requires_an_identified_reviewer_rationale_and_working_id(target, overrides):
    with pytest.raises(ValueError):
        sign(target, **overrides)
    assert not (target[1] / t4.REVIEW_FILE).exists()


@pytest.mark.parametrize("invalid", ["missing", "malformed", "schema", "unmapped", "draft"])
def test_review_rejects_invalid_sky_records(target, invalid):
    source_path = target[1] / "sky_record.json"
    if invalid == "missing":
        source_path.unlink()
    elif invalid == "malformed":
        source_path.write_text("[]")
    elif invalid in ("schema", "draft"):
        source = read(target[1], "sky_record.json")
        if invalid == "schema":
            source["schema"] = "other"
        else:
            source.update(status="draft", outcome="not_run", evidence=None)
        atomic_write_json(source_path, source)
    else:
        change_check(target[1], "Mystery check", "passed")
    with pytest.raises(ValueError, match="invalid sky_record.json"):
        sign(target)
    assert not (target[1] / t4.REVIEW_FILE).exists()


@pytest.mark.parametrize(("name", "state"), [
    ("Independent-epoch confirmation (T3)", None),
    ("Event-depth injection-recovery", "inconclusive"),
    ("Vetting difference-image localization (E1)", "inconclusive"),
    ("Blend and dilution census", "failed"),
    ("Event-epoch null exceedance (k/N)", "not_tested"),
    ("Calibrated false-alarm threshold (sign-flip null)", "inconclusive"),
])
def test_independent_promotion_requires_all_t4_gates(target, name, state):
    change_check(target[1], name, state)
    with pytest.raises(PermissionError, match="independent promotion requires T4"):
        sign(target)


@pytest.mark.parametrize("name", [
    "Known-signal recovery (positive control)", "Vetting difference-image localization (E1)",
    "Variable-catalogue collision (VSX)", "Event-time comparison vs published ephemerides",
    "Dated follow-up T2 E1: Background / centroid / pointing",
])
def test_vetted_promotion_refuses_failed_artifact_and_identity_gates(target, name):
    change_check(target[1], name, "failed")
    with pytest.raises(PermissionError, match="promotion blocked by failed check"):
        sign(target, "promote_vetted")


def test_vetted_promotion_requires_t2(target):
    change_check(target[1], "Catalogue cross-match", None)
    with pytest.raises(PermissionError, match="requires T2"):
        sign(target, "promote_vetted")


def test_review_promotes_separate_copy_and_candidate_without_changing_original_bytes(target):
    _, directory = target
    original = directory / "sky_record.json"
    history = directory / "SOURCE_RECORD.json"
    history.write_bytes(original.read_bytes())
    digest = sha256_file(original)
    review = sign(target, commit="test-commit")
    assert review["schema"] == t4.REVIEW_SCHEMA
    assert review["source_record_sha256"] == digest == sha256_file(original) == sha256_file(history)
    assert review["prior_evidence"] == "Unverified lead"
    assert review["reviewed_evidence"] == "Independently supported candidate"
    assert review["git_commit"] == "test-commit"
    assert review["tier_decision"]["tier"] == "T4"
    assert t4.verify_review_sign_off(directory) == (review, read(directory, t4.REVIEWED_RECORD))
    candidate_path = directory / "REVIEWED_CANDIDATE.json"
    assert review["reviewed_candidate_sha256"] == sha256_file(candidate_path)
    candidate = CandidateRecord.load(candidate_path)
    candidate.validate_strict()
    assert candidate.evidence_level == "independently_supported_candidate"
    assert candidate.measured["depth_ppm"] == 625


def test_vetted_review_reaches_t2_and_preserves_nonpassed_audit_states(target):
    change_check(target[1], "Vetting difference-image localization (E1)", "inconclusive")
    review = sign(target, "promote_vetted")
    assert review["tier_decision"]["tier"] == "T2"
    assert review["reviewed_evidence"] == "Vetted candidate"
    candidate = CandidateRecord.load(target[1] / "REVIEWED_CANDIDATE.json")
    candidate.validate_strict()
    assert candidate.audit["Vetting difference-image localization (E1)"] == "inconclusive"
    assert candidate.evidence_level == "unverified_lead"
    with pytest.raises(PermissionError, match="T4 eligibility"):
        t4.run_t4(*target)


def test_hold_and_reject_preserve_and_close_review(target):
    directory = target[1]
    original = directory / "sky_record.json"
    digest = sha256_file(original)
    hold = sign(target, "hold")
    assert hold["prior_evidence"] == hold["reviewed_evidence"] == "Unverified lead"
    assert read(directory, t4.REVIEWED_RECORD) == read(directory, "sky_record.json")
    with pytest.raises(PermissionError, match="signed promotion"):
        t4.run_t4(*target)
    reject = sign(target, "reject", rationale="The independent event is a known variable.")
    assert reject["outcome_note"] == "closed" and reject["tier_decision"]["tier"] == "closed"
    assert "known variable" in (directory / "REJECTION.md").read_text()
    assert read(directory, t4.REVIEWED_RECORD)["measured"] == read(directory, "sky_record.json")["measured"]
    assert sha256_file(original) == digest
    with pytest.raises(PermissionError):
        t4.run_t4(*target)


@pytest.mark.parametrize("tamper", ["no_signoff", "source", "reviewed", "missing_copy", "schema",
                                    "candidate", "missing_candidate"])
def test_t4_refuses_unsigned_or_changed_source_and_review(target, tamper):
    directory = target[1]
    if tamper != "no_signoff":
        review = sign(target)
    if tamper == "source":
        with (directory / "sky_record.json").open("a") as stream:
            stream.write("\n")
    elif tamper == "reviewed":
        reviewed = read(directory, t4.REVIEWED_RECORD)
        reviewed["measured"]["depth_ppm"] *= 2
        atomic_write_json(directory / t4.REVIEWED_RECORD, reviewed)
    elif tamper == "missing_copy":
        (directory / t4.REVIEWED_RECORD).unlink()
    elif tamper == "schema":
        atomic_write_json(directory / t4.REVIEW_FILE, {**review, "schema": "invalid"})
    elif tamper == "candidate":
        candidate = read(directory, t4.REVIEWED_CANDIDATE)
        candidate["measured"]["depth_ppm"] *= 2
        atomic_write_json(directory / t4.REVIEWED_CANDIDATE, candidate)
    elif tamper == "missing_candidate":
        (directory / t4.REVIEWED_CANDIDATE).unlink()
    with pytest.raises(PermissionError, match="valid review sign-off"):
        t4.run_t4(*target)
    assert not (directory / "T4_RECEIPT.json").exists()


@pytest.mark.parametrize(("change", "message"), [
    ({"status": "draft"}, "completed sky record"),
    ({"targets": []}, "targets may only be empty"),
    ({"report": "missing.md"}, "report path does not exist"),
    ({"checks": [{"name": "Known-signal recovery", "state": "invalid"}]}, "state must be one of"),
])
def test_verify_review_validates_sky_record_even_with_matching_hash(target, change, message):
    root, directory = target
    review = sign(target)
    source = read(directory, "sky_record.json") | change
    path = atomic_write_json(directory / "sky_record.json", source)
    atomic_write_json(directory / t4.REVIEWED_RECORD, source | {"evidence": review["reviewed_evidence"]})
    atomic_write_json(directory / t4.REVIEW_FILE, review | {"source_record_sha256": sha256_file(path)})
    with pytest.raises(PermissionError, match=message):
        t4.verify_review_sign_off(directory, root=root)


@pytest.mark.parametrize(("tamper", "message"), [
    ("draft", "completed sky record"),
    ("schema", "schema must be"),
    ("interlock", "promotion blocked by failed check"),
    ("tier", "signed tier decision differs from the recalculated decision"),
])
def test_posteriors_without_root_refuse_invalid_review_with_matching_source_hash(target, tamper, message):
    _, directory = target
    review = sign(target)
    source = read(directory, "sky_record.json")
    if tamper == "draft":
        source.update(status="draft", outcome="not_run", evidence=None)
    elif tamper == "schema":
        source["schema"] = "invalid"
    elif tamper == "interlock":
        interlock = next(check for check in source["checks"]
                         if check["name"] == "Event-time comparison vs published ephemerides")
        interlock["state"] = "failed"
    else:
        review["tier_decision"]["tier"] = "T3"
    source_path = atomic_write_json(directory / "sky_record.json", source)
    atomic_write_json(directory / t4.REVIEWED_RECORD, source | {"evidence": review["reviewed_evidence"]})
    atomic_write_json(directory / t4.REVIEW_FILE, review | {
        "prior_evidence": source["evidence"], "source_record_sha256": sha256_file(source_path),
    })
    with pytest.raises(ValueError, match=message):
        t4.build_t4_posteriors(directory)
    assert not (directory / "T4_POSTERIORS.json").exists()


@pytest.mark.parametrize("utc", ["yesterday", "2026-11-25T00:00:00", "2026-02-30T00:00:00Z", "2026-11-25X00:00:00Z"])
def test_verify_review_requires_a_timezone_aware_iso_timestamp(target, utc):
    directory = target[1]
    review = sign(target)
    atomic_write_json(directory / t4.REVIEW_FILE, review | {"utc": utc})
    with pytest.raises(PermissionError, match="timezone-aware ISO-8601 timestamp"):
        t4.verify_review_sign_off(directory)


@pytest.mark.parametrize("filename", ["T3_VERDICT.json", "diagnostics.json", "period_aliases.json", "SPEC.yaml"])
def test_review_binds_companion_artifacts(target, filename):
    directory = target[1]
    path = directory / filename
    if not path.exists():
        atomic_write_json(path, {})
    review = sign(target)
    assert review["bound_artifacts"][filename] == sha256_file(path)
    assert t4.verify_review_sign_off(directory)[0] == review
    with path.open("a") as stream:
        stream.write("\n")
    with pytest.raises(PermissionError, match=filename):
        t4.verify_review_sign_off(directory)


def test_verify_review_refuses_a_companion_added_after_sign_off(target):
    sign(target)
    atomic_write_json(target[1] / "T3_VERDICT.json", {})
    with pytest.raises(PermissionError, match="T3_VERDICT.json"):
        t4.verify_review_sign_off(target[1])


def test_review_binds_worktree_spec_when_local_copy_is_absent(target):
    root, directory = target
    spec_path = (directory / "SPEC.yaml").replace(root / "campaigns" / "toi-2-01.yaml")
    source = read(directory, "sky_record.json")
    atomic_write_json(directory / "sky_record.json", source | {"spec": spec_path.relative_to(root).as_posix()})
    review = sign(target)
    assert review["bound_artifacts"]["SPEC.yaml"] == sha256_file(spec_path)
    assert t4.verify_review_sign_off(directory)[0] == review
    posteriors = t4.build_t4_posteriors(directory)
    assert posteriors["teff_k"] == 5800
    assert posteriors["evidence_level"] == review["reviewed_evidence"]


def test_t4_can_use_signed_source_when_review_does_not_change_evidence(target):
    source = read(target[1], "sky_record.json")
    source["evidence"] = "Vetted candidate"
    atomic_write_json(target[1] / "sky_record.json", source)
    sign(target, "promote_vetted")
    (target[1] / t4.REVIEWED_RECORD).unlink()
    assert t4.verify_review_sign_off(target[1])[1] == source


@pytest.fixture
def spectral_inputs():
    wave = np.linspace(4997, 5003, 3001)
    shifts = np.array([0.7, 1.25, -0.56])
    beta = shifts / C_KMS
    centers = 5000 * np.sqrt((1 + beta) / (1 - beta))
    return {
        "wavelength": wave.tolist(), "flux": [list(1 - 0.4 * np.exp(-0.5 * ((wave - c) / 0.075)**2))
                                              for c in centers],
        "velocities": np.linspace(-10, 10, 101).tolist(), "mask": [[4999.99, 5000.01]],
        "reference_kms": shifts.tolist(),
    }


def calibration(root):
    path = root / "calibration.dat"
    path.write_bytes(b"local calibration fixture")
    return {"calib_archive": "Synthetic archive", "calib_product_id": "cal-01",
            "calib_sha256": sha256_file(path), "calib_url": "https://example.test/cal-01",
            "calib_file": path.name}


UNSAFE_PATH = r"unsafe relative cloud path|path escapes|path is outside the worktree"


def unsafe_reference(root, outside, kind):
    if kind == "traversal":
        return f"../{outside.name}"
    if kind == "absolute":
        return str(outside)
    if kind == "absolute_inside":
        path = root / outside.name
        path.write_bytes(outside.read_bytes())
        return str(path)
    if kind == "backslash":
        return f"subdir\\{outside.name}"
    if kind == "colon":
        return f"archive:{outside.name}"
    link = root / outside.name
    link.symlink_to(outside, target_is_directory=outside.is_dir())
    return link.name


@pytest.mark.parametrize("kind", ["traversal", "absolute", "absolute_inside", "symlink", "backslash", "colon"])
@pytest.mark.parametrize("field", ["calib_file", "spectra_file", "spec"])
def test_embedded_file_references_reject_unsafe_paths(target, field, kind):
    root, directory = target
    outside = root.parent / "external.json"
    outside.write_text("{}")
    path = unsafe_reference(root, outside, kind)
    with pytest.raises(ValueError, match=UNSAFE_PATH):
        if field == "spec":
            source = read(directory, "sky_record.json")
            atomic_write_json(directory / "sky_record.json", source | {field: path})
            t4.build_followup_packet(*target)
        else:
            sign(target)
            packet = calibration(root) | {field: path}
            t4.run_spectra_extract(*target, packet)


@pytest.mark.parametrize("entry_point", [t4.run_t4, t4.run_spectra_extract])
@pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink"])
def test_spectroscopy_entry_points_reject_external_packets(target, entry_point, kind):
    root, _ = target
    sign(target)
    outside = root.parent / "packet.json"
    outside.write_text("{}")
    with pytest.raises(ValueError, match=UNSAFE_PATH):
        entry_point(*target, spectra_packet=unsafe_reference(root, outside, kind))


@pytest.mark.parametrize("field", ["calib_file", "spectra_file", "spec", "packet"])
def test_t4_file_size_limits(target, field):
    root, directory = target
    path = directory / ("SPEC.yaml" if field == "spec" else "large.json")
    limit = 64 * 1024**2 if field in ("calib_file", "spectra_file") else 16 * 1024**2
    with path.open("wb") as stream:
        stream.truncate(limit + 1)
    with pytest.raises(ValueError, match="size limit"):
        if field == "spec":
            t4.build_followup_packet(*target)
        else:
            sign(target)
            packet = path if field == "packet" else calibration(root) | {field: path.relative_to(root).as_posix()}
            t4.run_spectra_extract(*target, packet)


def test_spectra_npz_rejects_oversized_decompressed_members(target):
    root, _ = target
    sign(target)
    path = root / "spectra.npz"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        with archive.open("flux.npy", "w") as stream:
            chunk = bytes(1024**2)
            for _ in range(65):
                stream.write(chunk)
    assert path.stat().st_size < 1024**2
    with pytest.raises(ValueError, match="decompressed size"):
        t4.run_spectra_extract(*target, calibration(root) | {"spectra_file": path.name})


def test_spectra_npz_checks_array_shape_against_member_size(target):
    root, _ = target
    sign(target)
    path = root / "spectra.npz"
    with zipfile.ZipFile(path, "w") as archive:
        with archive.open("flux.npy", "w") as stream:
            np.lib.format.write_array_header_1_0(stream, {"descr": "<f8", "fortran_order": False,
                                                          "shape": (100_000_000,)})
    with pytest.raises(ValueError, match="fit the declared member size"):
        t4.run_spectra_extract(*target, calibration(root) | {"spectra_file": path.name})


@pytest.mark.parametrize("save", [np.savez, np.savez_compressed])
def test_spectral_precision_validates_real_mask_ccf_and_npz_input(target, spectral_inputs, save):
    root, directory = target
    sign(target)
    path = root / "spectra.npz"
    save(path, **spectral_inputs)
    packet = {**calibration(root), "spectra_file": path.name, "spectra_sha256": sha256_file(path)}
    result = t4.run_spectra_extract(root, directory, packet)
    assert result == read(directory, "T4_SPECTRA.json")
    assert result["calibration"]["calib_bytes_verified"]
    assert result["gate_passed"] and result["rms_difference_kms"] < 0.010
    assert result["derived_rvs_kms"] == pytest.approx([0, 0.55, -1.26], abs=0.002)


@pytest.mark.parametrize("insufficient_epochs", [False, True])
def test_spectral_negative_result_replaces_passing_output_and_emits_no_rvs(target, spectral_inputs,
                                                                          insufficient_epochs, monkeypatch):
    from cygnus.analysis import spectra

    root, directory = target
    sign(target)
    packet = {**calibration(root), **spectral_inputs}
    assert t4.run_spectra_extract(root, directory, packet)["gate_passed"]
    if insufficient_epochs:
        packet["reference_kms"] = packet["reference_kms"][:2]
        packet["flux"] = packet["flux"][:2]
    else:
        packet["reference_kms"] = [0, 100, -100]
    monkeypatch.setattr(spectra, "require_gate", lambda _: pytest.fail("no RV promotion on a negative gate"))
    result = t4.run_spectra_extract(root, directory, packet)
    assert result == read(directory, "T4_SPECTRA.json")
    assert not result["gate_passed"] and result["state"] == "failed"
    assert result["precision_gate"]["state"] == ("not_tested" if insufficient_epochs else "failed")
    assert "derived_rvs_kms" not in result and "orbit" not in result


@pytest.mark.parametrize(("overrides", "message"), [
    ({"calib_sha256": "a" * 64}, "calibration file checksum mismatch"),
    ({"calib_url": "http://example.test/cal-01"}, "HTTPS"),
    ({"calib_archive": " "}, "calibration provenance"),
    ({"required_kms": 0}, "finite and positive"),
    ({"flux": 1.0}, "at least one wavelength series"),
    ({"reference_kms": [0]}, "unmatched reference epochs"),
])
def test_spectral_inputs_need_valid_calibration_and_arrays(target, spectral_inputs, overrides, message):
    sign(target)
    with pytest.raises(ValueError, match=message):
        t4.run_spectra_extract(*target, calibration(target[0]) | spectral_inputs | overrides)
    assert not (target[1] / "T4_SPECTRA.json").exists()


def test_t4_receipt_links_followup_and_measured_posteriors(target):
    root, directory = target
    atomic_write_json(directory / "T3_VERDICT.json", {
        "ephemeris": {"period_days": 4.0, "t0_bjd": 2459000., "time_standard": "BJD_TDB"},
        "competing_hypotheses": ["On-target eclipse", "Nearby eclipsing source"],
    })
    atomic_write_json(directory / "diagnostics.json", {
        "schema": "cygnus.cloud_diagnostics/1", "period_aliases_days": [2.0, 4.0],
    })
    sign(target)
    receipt = t4.run_t4(root, directory, after_utc="2020-06-01T00:00:00Z", n_windows=3)
    assert receipt == read(directory, "T4_RECEIPT.json")
    assert receipt["schema"] == t4.T4_RECEIPT_SCHEMA and receipt["spectra_state"] == "not_tested"
    for name, digest in receipt["artifacts"].items():
        assert digest == sha256_file(directory / name)
    packet = read(directory, "T4_FOLLOWUP.json")
    assert packet["schema"] == t4.FOLLOWUP_SCHEMA
    assert packet["target"]["frame"] == "ICRS" and packet["tmag"] == 11.3
    assert packet["competing_hypotheses"][1] == "Nearby eclipsing source"
    assert [w["bjd_tdb"] for w in packet["windows"]] == [2459004., 2459008., 2459012.]
    times = [datetime.fromisoformat(w["utc"].replace("Z", "+00:00")) for w in packet["windows"]]
    assert all(t > datetime.fromisoformat("2020-06-01T00:00:00+00:00") for t in times)
    assert abs((times[1] - times[0]).total_seconds() - 4 * 86400) < 60
    assert "No external submission or observing request was sent" in (directory / "T4_FOLLOWUP.md").read_text()
    posterior = read(directory, "T4_POSTERIORS.json")
    assert posterior["schema"] == t4.T4_POSTERIORS_SCHEMA
    assert posterior["candidate_id"] == receipt["candidate_id"]
    assert posterior["evidence_level"] == "Independently supported candidate"
    assert posterior["teff_k"] == 5800 and posterior["teff_err_k"] is None
    assert posterior["period_err_days"] is None
    assert posterior["rp_rstar"] == pytest.approx(0.025)
    assert posterior["rp_rearth"] == pytest.approx(0.025 * 1.1 * 109.076)
    assert posterior["rp_err_rearth"] > 0
    assert posterior["mp_mearth"] is None and "mp_mearth" in posterior["unmeasured"]


@pytest.mark.parametrize("alias_family", [False, True])
def test_followup_preserves_single_epoch_or_alias_family(target, alias_family):
    directory = target[1]
    verdict = {"period_days": None, "t0_bjd": 2459004.8}
    if alias_family:
        verdict["alias_family"] = [2., 4.]
    atomic_write_json(directory / "T3_VERDICT.json", verdict)
    packet = t4.build_followup_packet(*target, after_utc="2020-06-01T00:00:00Z")
    assert packet["ephemeris_status"] == ("alias_family" if alias_family else "single_epoch")
    assert packet["period_days"] is None and packet["period_err_days"] is None
    assert packet["t0_bjd"] == 2459004.8 and packet["windows"] == []


@pytest.mark.parametrize(("filename", "body"), [
    ("diagnostics.json", {"schema": "cygnus.cloud_diagnostics/1", "period_aliases_days": [2., 4.]}),
    ("period_aliases.json", {"candidates": [{"allowed_periods_days": [2., 4.]}]}),
    ("T3_VERDICT.json", {"alias_family": [2., 4.]}),
])
def test_followup_prefers_unresolved_aliases_to_catalogue_period(target, filename, body):
    directory = target[1]
    spec = yaml.safe_load((directory / "SPEC.yaml").read_text())
    assert spec["targets"][0]["period_days"] == 5.0
    atomic_write_json(directory / filename, body)

    packet = t4.build_followup_packet(*target, after_utc="2020-06-01T00:00:00Z")

    assert packet["ephemeris_status"] == "alias_family"
    assert packet["period_days"] is None and packet["period_err_days"] is None
    assert packet["period_aliases"] == [2.0, 4.0] and packet["windows"] == []


def test_catalogue_veto_is_not_a_candidate_ephemeris(target):
    directory = target[1]
    path = directory / "SPEC.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["veto"] = {"kind": "ephemeris"}
    path.write_text(yaml.safe_dump(spec))
    packet = t4.build_followup_packet(*target)
    assert packet["windows"] == [] and packet["period_days"] is None and packet["t0_bjd"] is None


def test_followup_uses_native_defining_event_and_keeps_unresolved_aliases(target):
    directory = target[1]
    path = directory / "SPEC.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["veto"] = {"kind": "ephemeris"}
    path.write_text(yaml.safe_dump(spec))
    source = read(directory, "sky_record.json")
    source.pop("measured")
    source["rejected_events"] = ["E2"]
    atomic_write_json(directory / "sky_record.json", source)
    event = {"label": "E1", "product_id": "synthetic_lc", "mid_bjd": 2459009.4, "duration_h": 2.1,
             "depth_ppm": 610., "depth_err_ppm": 30.}
    atomic_write_json(directory / "diagnostics.json", {
        "schema": "cygnus.cloud_diagnostics/1", "period_aliases_days": [7.5, 15.0],
        "defining_events": [event, {**event, "label": "E2", "mid_bjd": 2459012.}],
    })
    packet = t4.build_followup_packet(*target)
    assert packet["ephemeris_status"] == "alias_family" and packet["period_days"] is None
    assert packet["period_aliases"] == [7.5, 15.0] and packet["windows"] == []
    assert packet["measured_events"] == [event]
    assert packet["t0_bjd"] == event["mid_bjd"] and packet["depth_ppm"] == event["depth_ppm"]
    assert "610 ppm (0.61 ppt, 0.061%)" in (directory / "T4_FOLLOWUP.md").read_text()


def test_posteriors_require_precision_gated_rv_fit_for_mass(target):
    directory = target[1]
    fit = {"state": "passed", "mp_mearth": 10.0, "mp_err_mearth": 1.2, "provenance": "synthetic RV fit"}
    unpassed = t4.build_t4_posteriors(directory, spectra_result={"gate_passed": False, "rv_fit": fit})
    assert unpassed["mp_mearth"] is None and unpassed["mp_err_mearth"] is None
    spectra_result = {
        "gate_passed": True, "precision_gate": {"state": "passed"}, "rv_fit": fit,
        "source_record_sha256": sha256_file(directory / "sky_record.json"),
    }
    assert t4.build_t4_posteriors(directory, spectra_result=spectra_result)["mp_mearth"] is None
    atomic_write_json(directory / "T4_SPECTRA.json", spectra_result)
    result = t4.build_t4_posteriors(directory, spectra_result=spectra_result)
    assert result["mp_mearth"] == 10.0 and result["mp_err_mearth"] == 1.2
    assert result["provenance"]["rv_fit"] == "synthetic RV fit"


@pytest.mark.parametrize("rooted", [False, True])
@pytest.mark.parametrize("tamper", ["hold", "reject", "candidate", "evidence"])
def test_posteriors_only_adopt_intact_promotions(target, rooted, tamper):
    root, directory = target
    review = sign(target)
    if tamper == "candidate":
        atomic_write_json(directory / t4.REVIEWED_CANDIDATE, {})
    else:
        change = {"reviewed_evidence": "Established object/phenomenon"} if tamper == "evidence" else {"decision": tamper}
        atomic_write_json(directory / t4.REVIEW_FILE, review | change)
    posteriors = t4.build_t4_posteriors(directory, root=root if rooted else None)
    assert posteriors["evidence_level"] == "Unverified lead"
    assert posteriors["candidate_id"] == "CYG-TOI-2-01"
    assert t4.REVIEW_FILE not in posteriors["provenance"]


@pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink", "backslash", "colon"])
@pytest.mark.parametrize(("command", "field"), [("review", "directory"), ("t4", "directory"), ("t4", "packet")])
def test_review_and_t4_cli_reject_escaping_paths(target, command, field, kind, capsys, monkeypatch):
    from cygnus import tier

    root, directory = target
    outside = root.parent / "external"
    if field == "directory":
        outside.mkdir()
    else:
        outside.write_text("{}")
    path = unsafe_reference(root, outside, kind)
    cli_directory = path if field == "directory" else directory.relative_to(root).as_posix()
    args = ["--root", str(root), command, cli_directory]
    if command == "review":
        args += ["--decision", "hold", "--reviewer", "Human", "--rationale", "Preserve the source."]
    if field == "packet":
        args += ["--spectra-packet", path]
    monkeypatch.setattr(t4, "record_review", lambda *a, **kw: pytest.fail("CLI passed an unsafe review path"))
    monkeypatch.setattr(t4, "run_t4", lambda *a, **kw: pytest.fail("CLI passed an unsafe T4 path"))
    assert tier.main(args) == 1
    response = json.loads(capsys.readouterr().out)
    assert response["ok"] is False
    assert re.search(UNSAFE_PATH, response["error"])


@pytest.mark.parametrize("absolute", [False, True])
def test_review_and_t4_cli_use_the_normal_signoff_route(target, spectral_inputs, capsys, absolute):
    from cygnus import tier

    root, directory = target
    base = ["--root", str(root)]
    directory_arg = str(directory) if absolute else directory.relative_to(root).as_posix()
    assert tier.main([*base, "t4", directory_arg]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert tier.main([*base, "review", directory_arg, "--decision", "promote_vetted", "--reviewer", "Human",
                      "--rationale", "Checks reproduced", "--candidate-id", "CYG-CLI"]) == 0
    assert json.loads(capsys.readouterr().out)["candidate_id"] == "CYG-CLI"
    packet = atomic_write_json(root / "packet.json", calibration(root) | spectral_inputs)
    assert tier.main([*base, "t4", directory_arg, "--after-utc", "2020-06-02T00:00:00Z", "--windows", "2",
                      "--spectra-packet", str(packet if absolute else packet.name)]) == 0
    assert json.loads(capsys.readouterr().out)["spectra_state"] == "passed"
    assert len(read(directory, "T4_FOLLOWUP.json")["windows"]) == 2
