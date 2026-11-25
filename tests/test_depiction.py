"""Offline checks for the T4 depiction contract."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from xml.etree import ElementTree

import pytest

from cygnus.publish import depiction as d

NS = {"svg": "http://www.w3.org/2000/svg"}


def record(**overrides):
    return {
        "candidate_id": "CYG-FX-0001",
        "evidence_level": "independently_supported_candidate",
        "audit": {"centroid": "passed", "repeat epoch": "passed"},
        "target": "Fixture star",
        **overrides,
    }


@pytest.mark.parametrize("level", ["unverified_lead", "vetted_candidate", "Vetted candidate", None, []])
def test_gate_requires_eligible_evidence(level):
    candidate = record(evidence_level=level)
    assert d.can_depict(candidate)[0] is False
    with pytest.raises(d.DepictionGateError, match="independently supported or established"):
        d.build_depiction_spec(candidate, posteriors=[])


@pytest.mark.parametrize("audit", [
    {}, [], None, {"ctr": "failed"}, {"ctr": {"state": "not_tested"}},
    [{"test": "ctr", "state": "passed"}, {"test": "noise", "state": "inconclusive"}],
    [{"test": "ctr", "state": "passed"}, {"test": "ctr", "state": "failed"}],
    [{"test": "ctr"}], [{"state": "passed"}], ["passed"], {"": "passed"},
])
def test_gate_requires_all_audit_items_to_pass(audit):
    with pytest.raises(d.DepictionGateError, match="audit"):
        d.require_depiction_gate(record(audit=audit))


@pytest.mark.parametrize("label", sorted(d.ELIGIBLE_EVIDENCE))
def test_gate_accepts_eligible_evidence_aliases(label):
    assert d.can_depict({"evidence": label, "audit": [{"test": "ctr", "state": "passed"}]}) == (
        True, "T4 depiction gate satisfied",
    )


def test_blackbody_tint_is_warm_to_cool():
    def rgb(k):
        return bytes.fromhex(d.teff_to_rgb(k)[1:])

    red, green, blue = rgb(3000)
    assert red > green > blue
    warm_white = rgb(5800)
    assert max(warm_white) - min(warm_white) < 35
    red, green, blue = rgb(9000)
    assert blue > green > red
    assert rgb(1) == rgb(2200) and rgb(40000) == rgb(30000)
    assert d.teff_to_rgb(None) == d.teff_to_rgb(float("inf")) == "#c9d3e0"


def test_equilibrium_temperature_uses_albedo_bounds():
    lo, hi = d.equilibrium_temp_range(5800, 215)
    assert hi == pytest.approx(5800 / (2 * 215) ** 0.5)
    assert lo == pytest.approx(hi * 0.3 ** 0.25)
    for teff, separation in ((None, 10), (3000, 0), (3000, -1), (3000, float("nan")), (float("inf"), 10)):
        assert d.equilibrium_temp_range(teff, separation) is None


@pytest.mark.parametrize(("radius", "temperature", "mass", "regime"), [
    (1, 600, None, "irradiated_rocky"), (1.2, 260, None, "temperate_terrestrial"),
    (2.5, 430, None, "sub_neptune"), (5, 700, None, "warm_neptune"),
    (11, 1400, None, "hot_jupiter"), (11, 220, None, "cool_giant"),
    (11, 220, 5000, "substellar_or_stellar"), (1, None, None, "unclassified"),
    (None, 300, None, "unclassified"), (float("nan"), 300, None, "unclassified"),
])
def test_classify_regime(radius, temperature, mass, regime):
    assert d.classify_regime(radius, temperature, mass) == regime


def test_spec_uses_only_finite_recorded_constraints_and_traces_models():
    candidate = record(measured={
        "depth": {"value": 0.1, "unit": "ppt", "uncertainty": "±0.01", "method": "box fit"},
        "transit_epoch": {"value": 2460100.2, "unit": "BJD_TDB"},
        "duration": {"value": "2 short cadence bins", "unit": "h"},
        "period": {"value": 900, "unit": "s"},
        "teff_k": 5600,
    })
    posterior = {
        "candidate_id": candidate["candidate_id"], "teff_k": 5800, "teff_err_k": 70,
        "period_days": 365.25, "r_star_rsun": 1, "m_star_msun": 1,
        "rp_rearth": 1.09, "rp_err_rearth": 0.13, "mp_mearth": float("nan"),
        "provenance": {"teff_k": "stellar spectroscopy"},
    }
    spec = d.build_depiction_spec(candidate, posterior, concept_image="publish/files/fixture.webp")
    assert spec["schema"] == d.SCHEMA
    assert spec["star"]["teff_k"] == 5800
    assert spec["orbit"]["a_rstar"] == pytest.approx(215, rel=0.002)
    assert "companion mass neglected" in spec["orbit"]["a_rstar_basis"]
    assert spec["planet"]["rp_rstar"] == pytest.approx(0.01)
    assert spec["planet"]["rp_rstar_err"] == pytest.approx(0.0005)
    assert "central undiluted" in spec["planet"]["rp_rstar_basis"]
    assert spec["planet"]["regime"] == "temperate_terrestrial"
    measured = {row["parameter"]: row for row in spec["measured_constraints"]}
    assert measured["depth_ppm"] == {
        "parameter": "depth_ppm", "unit": "ppm", "value": 100.0, "uncertainty": 10.0, "source": "box fit",
    }
    assert measured["teff_k"]["source"] == "stellar spectroscopy"
    assert measured["teff_k"]["uncertainty"] == 70
    assert measured["t0_bjd"]["unit"] == "BJD_TDB"
    assert not {"rp_rstar", "a_rstar", "mp_mearth", "duration_h"} & measured.keys()
    assert set(spec["unmeasured"]) >= {
        "surface_features", "cloud_composition", "atmospheric_color", "exact_albedo",
        "rings_or_moons", "companion_mass_and_bulk_density", "impact_parameter_assumed_central",
    }
    assert "orbital_separation" in d.build_depiction_spec(record())["unmeasured"]
    assert "continents, oceans, cities, and unmeasured rings or moons" in spec["concept_prompt"]
    body = {key: value for key, value in spec.items() if key != "spec_sha256"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert spec["spec_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert d.validate_depiction_spec(spec, candidate["candidate_id"]) == spec
    reordered = candidate | {"audit": dict(reversed(list(candidate["audit"].items())))}
    assert d.build_depiction_spec(reordered, dict(reversed(list(posterior.items()))),
                                  concept_image="publish/files/fixture.webp") == spec


@pytest.mark.parametrize("unit", ["ppm ", " ppm"])
def test_spec_strips_whitespace_from_measurement_units(unit):
    spec = d.build_depiction_spec(record(measured={
        "depth": {"value": 100, "unit": unit, "uncertainty": 10},
    }))
    assert spec["orbit"]["depth_ppm"] == 100
    assert spec["orbit"]["depth_err_ppm"] == 10
    assert spec["measured_constraints"][0]["unit"] == "ppm"


def test_posterior_radius_estimates_keep_their_assumptions():
    spec = d.build_depiction_spec(record(), {
        "rp_rstar": 0.01, "rp_rearth": 1.09, "depth_ppm": 100, "depth_err_ppm": 10,
        "assumptions": ["Radius estimates assume a central, undiluted transit and use sqrt(depth)."],
    })
    assert spec["planet"]["rp_rstar_err"] == pytest.approx(0.0005)
    assert spec["planet"]["rp_rearth_modeled"]
    assert {row["parameter"] for row in spec["measured_constraints"]} == {"depth_ppm"}
    assert "(from depth)" in d.render_system_plate_svg(spec)
    with pytest.raises(ValueError, match="candidate_id"):
        d.build_depiction_spec(record(), {"candidate_id": "CYG-OTHER"})


@pytest.mark.parametrize("path", [
    "../escape.png", "publish/files/../escape.webp", "/abs.jpg", "C:/abs.png", r"publish\files\x.png",
    "https://host/image.png", "a%2fescape.png", "unsafe.svg", "image.png?x=y",
])
def test_spec_refuses_unsafe_image_paths(path):
    with pytest.raises(ValueError, match="concept_image"):
        d.build_depiction_spec(record(), concept_image=path)


def test_validate_refuses_mismatched_and_malformed_specs():
    spec = d.build_depiction_spec(record())
    with pytest.raises(ValueError, match="candidate_id"):
        d.validate_depiction_spec(spec, "CYG-FX-0002")
    with pytest.raises(d.DepictionGateError, match="centroid"):
        d.validate_depiction_spec(spec | {"audit": {"centroid": "not_tested"}})
    with pytest.raises(ValueError, match="schema"):
        d.validate_depiction_spec(spec | {"schema": "old"})
    with pytest.raises(ValueError, match="unmeasured list"):
        d.validate_depiction_spec(spec | {"unmeasured": []})
    with pytest.raises(ValueError, match="finite"):
        d.validate_depiction_spec(spec | {"orbit": spec["orbit"] | {"a_rstar": float("inf")}})
    with pytest.raises(ValueError, match="SHA-256"):
        d.validate_depiction_spec(spec | {"concept_note": "Edited after signing"})


@pytest.mark.parametrize(("section", "field"), [
    ("star", "teff_k"),
    ("star", "r_star_rsun"),
    ("star", "m_star_msun"),
    ("planet", "rp_rstar"),
    ("planet", "rp_rearth"),
    ("planet", "mp_mearth"),
    ("orbit", "period_days"),
    ("orbit", "duration_h"),
    ("orbit", "depth_ppm"),
    ("orbit", "a_rstar"),
])
def test_validate_rejects_zero_for_strictly_positive_fields(section, field):
    spec = d.build_depiction_spec(record(), {field: 1.0})
    spec[section][field] = 0.0
    spec.pop("spec_sha256")
    spec["spec_sha256"] = d._digest(spec)
    with pytest.raises(ValueError, match=rf"{section}\.{field} must be a finite positive number"):
        d.validate_depiction_spec(spec)


def test_validate_accepts_zero_impact_parameter():
    spec = d.build_depiction_spec(record(), {"rp_rstar": 0.02, "impact_parameter": 0.0})
    assert d.validate_depiction_spec(spec)["orbit"]["impact_parameter"] == 0.0


def test_svg_is_valid_escaped_deterministic_and_to_scale():
    candidate = record(target='Fixture <script>alert("x")</script> & star')
    spec = d.build_depiction_spec(candidate, {
        "rp_rstar": 0.02, "rp_rstar_err": 0.002, "impact_parameter": 0.4, "teff_k": 5800, "a_rstar": 10,
    })
    svg = d.render_system_plate_svg(spec)
    assert svg == d.render_system_plate_svg(json.loads(json.dumps(spec)))
    root = ElementTree.fromstring(svg)
    assert root.get("viewBox") == "0 0 760 340"
    assert root.get("role") == "img" and candidate["target"] in root.get("aria-label")
    assert "<script>" not in svg
    assert "5× inset" in svg and "Mass unmeasured (no precision-gated RV)" in svg
    assert "T4 system plate drawn from measured geometry without unmeasured surface detail." in svg
    disks = root.findall(".//svg:circle[@fill='#0a1019']", NS)
    assert [float(disk.get("r")) for disk in disks] == pytest.approx([1.6, 8])
    assert float(disks[0].get("cy")) == 106  # 138 - 80 * b
    bounds = root.findall(".//svg:circle[@stroke-dasharray='3 2']", NS)
    assert [float(c.get("r")) for c in bounds] == pytest.approx([1.44, 1.76, 7.2, 8.8])
    assert all(ref in svg for ref in ("Jupiter", "Mars", "Earth", "Venus", "Mercury"))
    assert "Albedo band" in svg
    missing = d.render_system_plate_svg(d.build_depiction_spec(record()))
    assert "T_eq unmeasured" in missing and "5× inset" not in missing


def _run_cli(tmp_path, candidate, posteriors=None):
    source, dest = tmp_path / "record.json", tmp_path / "output"
    source.write_text(json.dumps(candidate), encoding="utf-8")
    command = [sys.executable, "-m", "cygnus.publish.depiction", "build", str(source), "--out", str(dest)]
    if posteriors is not None:
        path = tmp_path / "T4_POSTERIORS.json"
        path.write_text(json.dumps(posteriors), encoding="utf-8")
        command += ["--posteriors", str(path)]
    return subprocess.run(command, capture_output=True, text=True, check=False), dest


def test_cli_refuses_non_t4_records(tmp_path):
    result, dest = _run_cli(tmp_path, record(evidence_level="unverified_lead"))
    assert result.returncode == 1 and "T4 depiction requires" in result.stderr
    assert not dest.exists()


@pytest.mark.parametrize("reviewed_sky", [False, True])
def test_cli_emits_spec_and_plate_for_t4(tmp_path, reviewed_sky):
    candidate = record()
    if reviewed_sky:
        candidate = {
            "schema": "cygnus.sky_record/1", "id": "fx-0001", "evidence": "Independently supported candidate",
            "targets": [{"name": "Fixture star"}], "checks": [{"name": "centroid", "state": "passed"}],
        }
    result, dest = _run_cli(tmp_path, candidate, {"candidate_id": "CYG-FX-0001", "rp_rearth": 1})
    assert result.returncode == 0, result.stderr
    spec = json.loads((dest / "depiction_spec.json").read_text(encoding="utf-8"))
    assert spec["target"] == "Fixture star"
    assert d.validate_depiction_spec(spec, "CYG-FX-0001")["planet"]["rp_rearth"] == 1
    assert (dest / "system_plate.svg").read_text(encoding="utf-8") == d.render_system_plate_svg(spec)
