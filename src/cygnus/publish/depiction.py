"""Evidence-gated, reproducible system plates and concept-art constraints."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from xml.sax.saxutils import escape, quoteattr

SCHEMA = "cygnus.t4_depiction_spec/1"
_SKY_RECORD_SCHEMA = "cygnus.sky_record/1"
ELIGIBLE_EVIDENCE = frozenset({
    "independently_supported_candidate", "established",
    "Independently supported candidate", "Established object/phenomenon",
})
RASTER_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_ART_UNMEASURED = (
    "surface_features", "cloud_composition", "atmospheric_color",
    "exact_albedo", "rings_or_moons",
)
_REGIMES = {
    "irradiated_rocky", "temperate_terrestrial", "sub_neptune", "warm_neptune",
    "hot_jupiter", "cool_giant", "substellar_or_stellar", "unclassified",
}
# Canonical parameter, unit, uncertainty key, and recognized candidate-record names.
_PARAMETERS = {
    "teff_k": ("K", "teff_err_k", ("teff", "effective_temperature")),
    "r_star_rsun": ("R_sun", "r_star_err_rsun", ("stellar_radius",)),
    "m_star_msun": ("M_sun", None, ("stellar_mass",)),
    "depth_ppm": ("ppm", "depth_err_ppm", ("depth", "transit_depth", "reference_depth")),
    "period_days": ("d", "period_err_days", ("period", "orbital_period")),
    "t0_bjd": ("BJD", None, ("transit_epoch",)),
    "duration_h": ("h", None, ("duration", "transit_duration", "reference_duration")),
    "rp_rstar": ("R_star", "rp_rstar_err", ("radius_ratio",)),
    "rp_rearth": ("R_earth", "rp_err_rearth", ("planet_radius",)),
    "a_rstar": ("R_star", None, ("scaled_semimajor_axis",)),
    "impact_parameter": ("dimensionless", None, ("b",)),
    "mp_mearth": ("M_earth", "mp_err_mearth", ("planet_mass", "companion_mass")),
}
_UNIT_FACTORS = {
    "ppm": {"ppt": 1000, "%": 10_000},
    "d": {"day": 1, "days": 1},
    "h": {"hour": 1, "hours": 1},
    "BJD": {"BJD_TDB": 1, "BJD_UTC": 1},
    "R_sun": {"Rsun": 1, "R☉": 1},
    "M_sun": {"Msun": 1, "M☉": 1},
    "R_earth": {"Rearth": 1, "R⊕": 1},
    "M_earth": {"Mearth": 1, "M⊕": 1},
    "R_star": {"Rstar": 1, "dimensionless": 1, "R_p/R_star": 1, "a/R_star": 1, "1": 1},
    "dimensionless": {"1": 1},
}


class DepictionGateError(ValueError):
    pass


def _evidence(record: Mapping[str, Any]) -> Any:
    return record.get("evidence_level", record.get("evidence"))


def _audit_items(audit: Any) -> list[tuple[Any, Any]]:
    if isinstance(audit, Mapping):
        return [(test, state.get("state") if isinstance(state, Mapping) else state)
                for test, state in audit.items()]
    if isinstance(audit, list):
        return [(item.get("test"), item.get("state")) if isinstance(item, Mapping)
                else (None, None) for item in audit]
    return []


def can_depict(record: Mapping[str, Any]) -> tuple[bool, str]:
    if not isinstance(record, Mapping):
        return False, "T4 depiction requires a candidate record object"
    evidence = _evidence(record)
    if not isinstance(evidence, str) or evidence not in ELIGIBLE_EVIDENCE:
        return False, f"T4 depiction requires independently supported or established evidence, got {evidence!r}"
    audit = _audit_items(record.get("audit"))
    if not audit:
        return False, "T4 depiction requires a non-empty artifact audit"
    for test, state in audit:
        if not isinstance(test, str) or not test.strip():
            return False, "T4 depiction requires a named test for every artifact audit item"
        if state != "passed":
            return False, f"T4 depiction requires every audit item to pass. {test!r} has state {state!r}"
    return True, "T4 depiction gate satisfied"


def require_depiction_gate(record: Mapping[str, Any]) -> None:
    allowed, reason = can_depict(record)
    if not allowed:
        raise DepictionGateError(reason)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _positive(value: Any) -> float | None:
    number = _finite(value)
    return number if number is not None and number > 0 else None


def teff_to_rgb(teff_k: float | None) -> str:
    """Approximate the Planckian tint with Tanner Helland's RGB fit."""
    temperature = _finite(teff_k)
    if temperature is None:
        return "#c9d3e0"
    t = max(2200, min(30000, temperature)) / 100
    if t <= 66:
        red = 255
        green = 99.4708025861 * math.log(t) - 161.1195681661
        blue = 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        red = 329.698727446 * (t - 60) ** -0.1332047592
        green = 288.1221695283 * (t - 60) ** -0.0755148492
        blue = 255
    return "#" + "".join(f"{round(max(0, min(255, channel))):02x}" for channel in (red, green, blue))


def equilibrium_temp_range(teff_k: float | None, a_rstar: float | None) -> tuple[float, float] | None:
    """Return low and high equilibrium temperatures for Bond albedos 0.7 and 0."""
    temperature, separation = _positive(teff_k), _positive(a_rstar)
    if temperature is None or separation is None:
        return None
    high = (temperature / math.sqrt(separation)) / math.sqrt(2)
    low = high * 0.3 ** 0.25
    return (low, high) if _positive(low) and math.isfinite(high) else None


def classify_regime(rp_rearth: float | None, teq_mid_k: float | None, mp_mearth: float | None = None) -> str:
    """Assign a size and irradiation bin, with a separate high-mass bin."""
    mass, radius, temperature = map(_positive, (mp_mearth, rp_rearth, teq_mid_k))
    if mass is not None and mass >= 4130:  # Approximately 13 Jupiter masses.
        return "substellar_or_stellar"
    if radius is None or temperature is None:
        return "unclassified"
    if radius < 1.6:
        if temperature > 320:
            return "irradiated_rocky"
        return "temperate_terrestrial" if temperature >= 180 else "unclassified"
    if radius < 4:
        return "sub_neptune"
    if radius < 8:
        return "warm_neptune" if temperature >= 350 else "unclassified"
    return "hot_jupiter" if temperature >= 1000 else "cool_giant"


def _measurement(raw: Any, unit: str, uncertainty: Any, source: Any,
                 default_source: str) -> dict[str, Any] | None:
    row = raw if isinstance(raw, Mapping) else {"value": raw}
    value = _finite(row.get("value"))
    if value is None:
        return None
    given_unit = row.get("unit")
    if isinstance(given_unit, str):
        given_unit = given_unit.strip()
    factor = 1
    if given_unit is not None and given_unit != unit:
        if not isinstance(given_unit, str):
            return None
        factor = _UNIT_FACTORS.get(unit, {}).get(given_unit)
        if factor is None:
            return None
        if unit == "BJD":
            unit = given_unit
    value = _finite(value * factor)
    if value is None:
        return None
    error = row.get("uncertainty", uncertainty)
    if isinstance(error, str):
        error = error.strip().removeprefix("±").removeprefix("+/-")
    error = _finite(error)
    error = _finite(error * factor) if error is not None and error >= 0 else None
    source = row.get("source") or source or row.get("method")
    if isinstance(source, Mapping):
        source = json.dumps(dict(source), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return {"value": value, "unit": unit, "uncertainty": error,
            "source": source if isinstance(source, str) and source.strip() else default_source}


def _constraints(record: Mapping[str, Any], posteriors: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    measured = record.get("measured")
    if isinstance(measured, list):
        measured = {row["name"]: row for row in measured if isinstance(row, Mapping)
                    and isinstance(row.get("name"), str)}
    if not isinstance(measured, Mapping):
        measured = {}
    provenance = posteriors.get("provenance")
    constraints = {}
    for parameter, (unit, error_key, aliases) in _PARAMETERS.items():
        posterior_source = provenance.get(parameter, provenance) if isinstance(provenance, Mapping) else provenance
        row = _measurement(posteriors.get(parameter), unit, posteriors.get(error_key),
                           posterior_source, "T4_POSTERIORS.json")
        if row is None:
            for fields in (measured, record):
                for name in (parameter, *aliases):
                    row = _measurement(fields.get(name), unit, fields.get(error_key),
                                       None, f"Candidate record ({name})")
                    if row is not None:
                        break
                if row is not None:
                    break
        if row is not None:
            constraints[parameter] = {"parameter": parameter, **row}
    return constraints


def _target_name(record: Mapping[str, Any]) -> str | None:
    target = record.get("target")
    targets = record.get("targets")
    if target is None and isinstance(targets, list) and len(targets) == 1:
        target = targets[0]
    if isinstance(target, Mapping):
        target = target.get("name")
    provenance = record.get("provenance")
    if not target and isinstance(provenance, Mapping):
        target = provenance.get("target")
    return target


def _digest(body: Mapping[str, Any]) -> str:
    serialized = json.dumps(dict(body), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_depiction_spec(
    record: Mapping[str, Any], posteriors: Mapping[str, Any] | None = None, *,
    concept_image: str | None = None, concept_note: str | None = None,
) -> dict[str, Any]:
    require_depiction_gate(record)
    if posteriors is not None and not isinstance(posteriors, Mapping):
        raise ValueError("T4 posteriors must be a JSON object")
    posteriors = posteriors or {}
    candidate_id = record.get("candidate_id", record.get("id"))
    if posteriors.get("candidate_id") not in (None, candidate_id):
        raise ValueError("T4 posteriors candidate_id disagrees with the record")
    constraints = _constraints(record, posteriors)

    def value(parameter: str) -> float | None:
        return constraints.get(parameter, {}).get("value")

    def uncertainty(parameter: str) -> float | None:
        return constraints.get(parameter, {}).get("uncertainty")

    teff, r_star, m_star = (_positive(value(key)) for key in ("teff_k", "r_star_rsun", "m_star_msun"))
    depth, ratio, radius, mass = (_positive(value(key)) for key in ("depth_ppm", "rp_rstar", "rp_rearth", "mp_mearth"))
    period, separation = (_positive(value(key)) for key in ("period_days", "a_rstar"))
    impact = value("impact_parameter")
    if impact is not None and impact < 0:
        impact = None

    assumptions = posteriors.get("assumptions")
    conditional_radius = isinstance(assumptions, list) and any(
        "central, undiluted transit" in note for note in assumptions if isinstance(note, str)
    )
    radius_from_depth = conditional_radius and _positive(posteriors.get("rp_rstar")) is not None
    radius_label = "From depth, central undiluted transit assumed"
    ratio_basis = (radius_label if radius_from_depth else "Measured radius ratio") if ratio else None
    ratio_err = uncertainty("rp_rstar") if ratio else None
    if ratio is None and depth is not None and depth <= 1e6:
        ratio = math.sqrt(depth) * 1e-3
        ratio_basis = radius_label
    if ratio and ratio_basis == radius_label and ratio_err is None:
        depth_err = uncertainty("depth_ppm")
        if depth_err is not None:
            ratio_err = _finite(depth_err * 5e-7 / ratio)
    if ratio and ratio_err is None and radius and uncertainty("rp_rearth") is not None:
        ratio_err = _finite(ratio * (uncertainty("rp_rearth") / radius))
        if ratio_err is not None:
            ratio_basis += " · radius error at fixed stellar radius"

    separation_basis = "Measured scaled semimajor axis" if separation else None
    if separation is None and all(x is not None for x in (period, m_star, r_star)):
        # IAU nominal solar GM and radius in SI. Include companion mass when supplied.
        total_mass = m_star + (mass or 0) / 332946
        scale = (1.3271244e20 * (86400 / (2 * math.pi)) ** 2) ** (1 / 3) / 6.957e8
        separation = _positive(scale * total_mass ** (1 / 3) * period ** (2 / 3) / r_star)
        if separation:
            separation_basis = "Kepler’s third law"
            if mass is None:
                separation_basis += " with companion mass neglected"

    teq = equilibrium_temp_range(teff, separation)
    midpoint = teq[0] + (teq[1] - teq[0]) / 2 if teq else None
    unmeasured = [*_ART_UNMEASURED]
    for parameter, missing in (
        (teff, "stellar_effective_temperature"), (r_star, "stellar_radius"),
        (m_star, "stellar_mass"), (depth, "transit_depth"), (radius, "companion_radius"),
        (ratio, "companion_to_star_radius_ratio"), (mass, "companion_mass_and_bulk_density"),
        (period, "orbital_period"), (separation, "orbital_separation"),
        (value("t0_bjd"), "transit_epoch"), (_positive(value("duration_h")), "transit_duration"),
        (impact, "impact_parameter_assumed_central"),
    ):
        if parameter is None:
            unmeasured.append(missing)
    if mass is not None and radius is None:
        unmeasured.append("companion_bulk_density")
    if teq is None:
        unmeasured.append("equilibrium_temperature")

    modeled = set()
    if radius_from_depth:
        modeled.add("rp_rstar")
    if conditional_radius and _positive(posteriors.get("rp_rearth")) is not None:
        modeled.add("rp_rearth")
    measured = [row for key, row in constraints.items() if key not in modeled]
    facts = ", ".join(f"{row['parameter']} = {row['value']:.6g} {row['unit']}" for row in measured)
    prompt = f"Illustrate this system using only these measured constraints ({facts})." if facts else (
        "Use a schematic artist’s impression with no quantitative visual claims."
    )
    prompt += (" Keep the companion featureless and visually neutral. Omit invented continents, oceans,"
               " cities, and unmeasured rings or moons.")

    spec = {
        "schema": SCHEMA, "candidate_id": candidate_id, "evidence_level": _evidence(record),
        "audit": [{"test": test, "state": state} for test, state in sorted(_audit_items(record["audit"]))],
        "target": _target_name(record) or _target_name(posteriors) or candidate_id,
        "star": {
            "teff_k": teff, "teff_err_k": uncertainty("teff_k"), "star_rgb": teff_to_rgb(teff),
            "r_star_rsun": r_star, "r_star_err_rsun": uncertainty("r_star_rsun"), "m_star_msun": m_star,
        },
        "planet": {
            "rp_rstar": ratio, "rp_rstar_err": ratio_err, "rp_rstar_basis": ratio_basis,
            "rp_rearth": radius, "rp_err_rearth": uncertainty("rp_rearth"), "rp_rearth_modeled": "rp_rearth" in modeled,
            "mp_mearth": mass, "mp_err_mearth": uncertainty("mp_mearth"),
            "teq_k_range": list(teq) if teq else None, "regime": classify_regime(radius, midpoint, mass),
        },
        "orbit": {
            "period_days": period, "period_err_days": uncertainty("period_days"),
            "t0_bjd": value("t0_bjd"), "duration_h": _positive(value("duration_h")),
            "depth_ppm": depth, "depth_err_ppm": uncertainty("depth_ppm"),
            "a_rstar": separation, "a_rstar_basis": separation_basis, "impact_parameter": impact,
        },
        "measured_constraints": measured, "unmeasured": unmeasured, "concept_prompt": prompt,
        "concept_image": concept_image, "concept_note": concept_note,
    }
    spec["spec_sha256"] = _digest(spec)
    return validate_depiction_spec(spec)


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and all(
        ch in "\t\n\r" or " " <= ch <= "\ud7ff" or "\ue000" <= ch <= "\ufffd" or ch >= "\U00010000"
        for ch in value
    )


def _number(value: Any) -> bool:
    return type(value) in (int, float) and _finite(value) is not None


def validate_concept_image(path: Any) -> None:
    """Check a worktree-relative raster asset name before filesystem resolution."""
    if not _text(path) or any(ch in path for ch in "\\?#%:") or any(ord(ch) < 32 for ch in path):
        raise ValueError("concept_image must be a safe relative raster path")
    rel = PurePosixPath(path)
    if rel.is_absolute() or PureWindowsPath(path).anchor or ".." in rel.parts:
        raise ValueError("concept_image must be a relative path without '..'")
    if rel.suffix.lower() not in RASTER_EXTENSIONS:
        raise ValueError("concept_image must use .png, .jpg, .jpeg or .webp")


def validate_depiction_spec(spec: Mapping[str, Any], expected_candidate_id: str | None = None) -> dict[str, Any]:
    if not isinstance(spec, Mapping) or spec.get("schema") != SCHEMA:
        raise ValueError(f"depiction spec must use schema {SCHEMA}")
    candidate_id = spec.get("candidate_id")
    if not _text(candidate_id) or (expected_candidate_id is not None and candidate_id != expected_candidate_id):
        raise ValueError(f"depiction candidate_id {candidate_id!r} does not match expected ID {expected_candidate_id!r}")
    if "evidence_level" not in spec:
        raise ValueError("depiction spec requires evidence_level")
    require_depiction_gate(spec)
    for key in ("target", "concept_prompt"):
        if not _text(spec.get(key)):
            raise ValueError(f"depiction spec requires {key} text")
    for key in ("concept_image", "concept_note"):
        if key not in spec or (spec[key] is not None and not _text(spec[key])):
            raise ValueError(f"depiction spec requires {key} as text or null")
    if spec["concept_image"] is not None:
        validate_concept_image(spec["concept_image"])

    positive_fields = {
        "teff_k", "r_star_rsun", "m_star_msun", "rp_rstar", "rp_rearth", "mp_mearth",
        "period_days", "duration_h", "depth_ppm", "a_rstar",
    }
    section_fields = {
        "star": (("teff_k", "teff_err_k", "r_star_rsun", "r_star_err_rsun", "m_star_msun"), ("star_rgb",)),
        "planet": (("rp_rstar", "rp_rstar_err", "rp_rearth", "rp_err_rearth", "mp_mearth", "mp_err_mearth"),
                   ("teq_k_range", "regime", "rp_rstar_basis", "rp_rearth_modeled")),
        "orbit": (("period_days", "period_err_days", "t0_bjd", "duration_h", "depth_ppm", "depth_err_ppm",
                   "a_rstar", "impact_parameter"), ("a_rstar_basis",)),
    }
    for key, (numeric, other) in section_fields.items():
        section = spec.get(key)
        if not isinstance(section, Mapping) or not set(numeric + other) <= section.keys():
            raise ValueError(f"depiction spec is missing required {key} fields")
        for field in numeric:
            v = section[field]
            strictly_positive = field in positive_fields
            if v is not None and (not _number(v) or v < 0 or (strictly_positive and v == 0)):
                requirement = "positive" if strictly_positive else "non-negative"
                raise ValueError(f"{key}.{field} must be a finite {requirement} number or null")
    for section, field in (("planet", "rp_rstar_basis"), ("orbit", "a_rstar_basis")):
        if spec[section][field] is not None and not _text(spec[section][field]):
            raise ValueError(f"{section}.{field} must be text or null")
    planet = spec["planet"]
    if not isinstance(planet["rp_rearth_modeled"], bool) or (planet["rp_rearth_modeled"] and not planet["rp_rearth"]):
        raise ValueError("planet.rp_rearth_modeled must be a boolean and requires a radius when true")
    color = spec["star"]["star_rgb"]
    if not isinstance(color, str) or len(color) != 7 or color[0] != "#" or any(
        ch not in "0123456789abcdefABCDEF" for ch in color[1:]
    ):
        raise ValueError("star_rgb must be a hex RGB tint")
    regime = spec["planet"]["regime"]
    if not isinstance(regime, str) or regime not in _REGIMES:
        raise ValueError("depiction spec has an invalid regime")
    teq = spec["planet"]["teq_k_range"]
    if teq is not None and (
        not isinstance(teq, (list, tuple)) or len(teq) != 2
        or not all(_number(v) and v > 0 for v in teq) or teq[0] > teq[1]
    ):
        raise ValueError("teq_k_range must contain two ordered positive finite temperatures")

    measured, unmeasured = spec.get("measured_constraints"), spec.get("unmeasured")
    if not isinstance(measured, list) or any(not isinstance(row, Mapping) for row in measured):
        raise ValueError("depiction spec requires a measured_constraints list of objects")
    for row in measured:
        if not all(_text(row.get(key)) for key in ("parameter", "unit", "source")):
            raise ValueError("each measured constraint requires parameter, unit and source text")
        error = row.get("uncertainty")
        if not _number(row.get("value")) or "uncertainty" not in row or (
            error is not None and (not _number(error) or error < 0)
        ):
            raise ValueError("measured constraints require a finite value and finite uncertainty or null")
    if not isinstance(unmeasured, list) or not all(_text(item) for item in unmeasured) or (
        not set(_ART_UNMEASURED).issubset(unmeasured)
    ):
        raise ValueError("depiction spec requires an unmeasured list with the standard artistic choices")
    result = dict(spec)
    supplied_digest = result.pop("spec_sha256", None)
    try:
        calculated_digest = _digest(result)
    except (TypeError, ValueError) as exc:
        raise ValueError("depiction spec must consist of finite JSON values") from exc
    if supplied_digest != calculated_digest:
        raise ValueError("depiction spec SHA-256 does not match its canonical body")
    return dict(spec)


def _label(x: int, y: int, value: str, *, color: str = "#94a3b8", size: int = 12) -> str:
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}">{escape(value)}</text>'


def _silhouette(x: float, y: float, radius: float, sigma: float | None) -> list[str]:
    parts = [f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{radius:.6g}" fill="#0a1019"/>']
    if sigma:
        for edge in (radius - sigma, radius + sigma):
            if edge > 0:
                parts.append(
                    f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{edge:.6g}" fill="none" '
                    'stroke="#c9a252" stroke-dasharray="3 2"><title>1σ radius bounds</title></circle>'
                )
    return parts


def _transit_panel(star: Mapping[str, Any], planet: Mapping[str, Any],
                   orbit: Mapping[str, Any], uid: str) -> list[str]:
    tint = star["star_rgb"]
    ratio, ratio_err = planet["rp_rstar"], planet["rp_rstar_err"]
    impact = orbit["impact_parameter"]
    x, y, r = 141, 138, 80
    parts = [
        (
            f'<defs><radialGradient id="{uid}-star">'
            f'<stop stop-color="{tint}"/><stop offset=".72" stop-color="{tint}" stop-opacity=".84"/>'
            f'<stop offset="1" stop-color="{tint}" stop-opacity=".48"/></radialGradient>'
            f'<clipPath id="{uid}-transit"><rect x="12" y="38" width="276" height="183"/></clipPath></defs>'
        ),
        _label(18, 27, "Transit geometry", color="#e8eef5", size=15),
        f'<circle cx="{x}" cy="{y}" r="{r}" fill="url(#{uid}-star)" stroke="{tint}" stroke-opacity=".35"/>',
    ]
    if ratio or impact is not None:
        chord_y = y - r * (impact or 0)
        if chord_y >= 38:
            parts.append(f'<g clip-path="url(#{uid}-transit)">')
            parts.append(f'<path d="M24 {chord_y:.3f} H260" stroke="#0a1019" stroke-dasharray="4 4"/>')
            parts.append(f'<path d="M24 {chord_y:.3f} H260" stroke="#c9a252" stroke-dasharray="4 4" stroke-opacity=".75"/>')
            if ratio:
                parts.extend(_silhouette(x, chord_y, r * ratio, r * ratio_err if ratio_err else None))
            parts.append("</g>")
        else:
            parts.append(_label(18, 65, "Transit chord lies beyond this panel"))
    b_label = f"b = {impact:.3g}" if impact is not None else "b assumed central" if ratio else "b unmeasured"
    parts.append(_label(18, 242, b_label))
    parts.append(_label(18, 262, f"Rₚ/R★ = {ratio:.3g}" if ratio else "Rₚ/R★ unmeasured"))
    if planet["rp_rstar_basis"]:
        for index, line in enumerate(planet["rp_rstar_basis"].split(" · ")):
            parts.append(_label(18, 288 + index * 14, line, size=10))
    if ratio and ratio < 0.04:
        parts.extend([
            '<rect x="190" y="224" width="92" height="48" rx="4" fill="#1a2738" stroke="#c9a252"/>',
            _label(200, 252, "5× inset", color="#e8eef5", size=11),
        ])
        parts.extend(_silhouette(258, 248, 5 * r * ratio, 5 * r * ratio_err if ratio_err else None))
    return parts


# Black-body temperatures in the NASA NSSDCA planetary fact sheets.
_TEMPERATURE_REFERENCES = (("Jupiter", 109.9), ("Mars", 209.8), ("Venus", 226.6), ("Earth", 254.0), ("Mercury", 439.6))


def _temperature_panel(teq: list[float] | None, separation_basis: str | None) -> list[str]:
    def ruler_x(kelvin: float) -> float:
        return 328 + 404 * math.log(max(100, min(3000, kelvin)) / 100) / math.log(30)

    parts = [
        _label(316, 27, "Equilibrium temperature (K)", color="#e8eef5", size=15),
        '<path d="M328 81 H732" stroke="#94a3b8"/>',
    ]
    for tick in (100, 300, 1000, 3000):
        x = ruler_x(tick)
        parts.append(f'<path d="M{x:.3f} 77 v8" stroke="#94a3b8"/>')
        parts.append(_label(round(x) - 13 - (4 if tick == 3000 else 0), 99, str(tick), size=10))
    for (name, temperature), (label_x, label_y) in zip(
        _TEMPERATURE_REFERENCES, ((317, 117), (367, 117), (397, 133), (438, 117), (496, 117)), strict=True
    ):
        x = ruler_x(temperature)
        parts.append(f'<path d="M{x:.3f} 85 V{label_y - 9} H{label_x + 8}" fill="none" stroke="#94a3b8" stroke-opacity=".55"/>')
        parts.append(_label(label_x, label_y, name, size=10))
    if teq is None:
        parts.append(_label(316, 55, "T_eq unmeasured"))
    else:
        x1, x2 = map(ruler_x, teq)
        parts.append(f'<path d="M{x1:.3f} 69 H{x2:.3f}" stroke="#c9a252" stroke-width="6" stroke-linecap="round"/>')
        label = "Albedo band · A_B = 0.0–0.7 · full heat redistribution"
        if teq[0] < 100 or teq[1] > 3000:
            label = "Albedo band · A_B = 0.0–0.7 · clipped to ruler"
        parts.append(_label(316, 55, label, color="#c9a252"))
        if separation_basis and separation_basis.startswith("Kepler’s"):
            parts.append(f'<g><title>{escape(separation_basis)}</title>')
            parts.append(_label(556, 130, "a/R★ from Kepler’s law", size=10))
            parts.append("</g>")
    return parts


def _quantity(value: float | None, unit: str, uncertainty: float | None = None) -> str:
    if value is None:
        return "Unmeasured"
    return f"{value:.4g} {unit}" if uncertainty is None else f"{value:.4g} ± {uncertainty:.3g} {unit}"


def render_system_plate_svg(spec: Mapping[str, Any], expected_candidate_id: str | None = None) -> str:
    validated = validate_depiction_spec(spec, expected_candidate_id)
    star, planet, orbit = (validated[key] for key in ("star", "planet", "orbit"))
    uid = "t4-" + validated["spec_sha256"]
    title = f"T4 System Plate for {validated['target']}"
    teq = planet["teq_k_range"]
    mass, mass_err = planet["mp_mearth"], planet["mp_err_mearth"]
    radius = _quantity(planet["rp_rearth"], "R⊕", planet["rp_err_rearth"])
    if planet["rp_rearth_modeled"]:
        radius += " (from depth)"
    rows = (
        ("Rₚ", radius),
        ("P", _quantity(orbit["period_days"], "d", orbit["period_err_days"])),
        ("T_eff", _quantity(star["teff_k"], "K", star["teff_err_k"])),
        ("T_eq", f"{teq[0]:.4g}–{teq[1]:.4g} K (model)" if teq else "Unmeasured"),
        ("Mₚ", _quantity(mass, "M⊕", mass_err) if mass is not None else "Mass unmeasured (no precision-gated RV)"),
        ("Regime", planet["regime"].replace("_", " ").capitalize()),
    )
    parts = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" class="t4-system-plate" viewBox="0 0 760 340" '
            f'role="img" aria-label={quoteattr(title)} font-family="system-ui, sans-serif">'
        ),
        f"<title>{escape(title)}</title>",
        '<rect width="760" height="340" fill="#0a1019"/>',
        '<path d="M300 0 V314 M300 143 H760 M0 314 H760" stroke="#1a2738"/>',
        *_transit_panel(star, planet, orbit, uid),
        *_temperature_panel(teq, orbit["a_rstar_basis"]),
        _label(316, 163, "System parameters", color="#e8eef5", size=15),
    ]
    for index, (label, reading) in enumerate(rows):
        y = 185 + index * 21
        parts.extend([
            f'<path d="M316 {y + 6} H742" stroke="#1a2738"/>',
            _label(316, y, label), _label(418, y, reading, color="#e8eef5"),
        ])
    parts.extend([
        _label(18, 331, "T4 system plate drawn from measured geometry without unmeasured surface detail.",
               color="#c9a252", size=10),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"


def _reviewed_sky_record(record: Any) -> Any:
    if not isinstance(record, dict) or record.get("schema") != _SKY_RECORD_SCHEMA:
        return record
    checks = record.get("checks")
    if not isinstance(checks, list):
        raise DepictionGateError("reviewed sky record requires artifact checks")
    # Keep every check so malformed or non-passed rows fail the same depiction gate.
    audit = [{"test": check.get("name"), "state": check.get("state")} if isinstance(check, dict) else check
             for check in checks]
    if "audit" in record:
        require_depiction_gate(record)
    identifier = record.get("id")
    candidate_id = "CYG-" + identifier.upper() if _text(identifier) else None
    return record | {"audit": audit, "candidate_id": record.get("candidate_id", candidate_id)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m cygnus.publish.depiction", description=__doc__)
    command = parser.add_subparsers(dest="command", required=True).add_parser("build")
    command.add_argument("record", type=Path)
    command.add_argument("--posteriors", type=Path)
    command.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        record = _reviewed_sky_record(json.loads(args.record.read_text(encoding="utf-8")))
        posteriors = json.loads(args.posteriors.read_text(encoding="utf-8")) if args.posteriors else None
        spec = build_depiction_spec(record, posteriors)
        plate = render_system_plate_svg(spec)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "depiction_spec.json").write_text(
            json.dumps(spec, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
        )
        (args.out / "system_plate.svg").write_text(plate, encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"depiction error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
