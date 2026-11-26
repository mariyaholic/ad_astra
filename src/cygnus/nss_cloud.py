"""Screen Gaia DR3 NSS orbits for spectroscopic dark-companion leads."""

from __future__ import annotations

import argparse
import io
import json
import re
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime
from math import isfinite
from pathlib import Path
from xml.etree.ElementTree import ParseError
from xml.parsers.expat import ExpatError

import yaml

from . import skyrecord
from .analysis.nss import (
    NEGATIVE_CONTROLS,
    SpectroscopicOrbit,
    spectroscopic_mass_constraint,
    triage_nss,
)
from .fileio import atomic_write_json, atomic_write_text
from .ledger import now_utc
from .multi.archives.astronomy import GAIA_TAP, GaiaAdapter
from .multi.archives.base import AdapterError, AdapterUnavailable

GAIA_NSS_TAP = f"{GAIA_TAP}/sync"
GAIA_AIP_NSS_TAP = "https://gaia.aip.de/tap/sync"
DEFAULT_NSS_CONFIG = {
    "solution_types": ["SB1", "AstroSpectroSB1"],
    "top": 25,
    "min_mass_function_msun": 0.0,
    "max_goodness_of_fit": 10.0,
    "min_significance": 5.0,
    "max_ruwe": 2.0,
}

_RV_SOLUTIONS = ("SB1", "AstroSpectroSB1")
_SOLUTION_TYPES = (*_RV_SOLUTIONS, "SB2", "Orbital")
_SCAN_PERIODS = (63.0, 182.625, 365.25)
_POSITION_SOURCE = "Gaia DR3 ICRS J2016.0"
_NUMERIC_FIELDS = {
    "ra_deg": "g.ra",
    "dec_deg": "g.dec",
    "period_days": "n.period",
    "period_error_days": "n.period_error",
    "rv_amplitude_kms": "n.semi_amplitude_primary",
    "rv_amplitude_error_kms": "n.semi_amplitude_primary_error",
    "eccentricity": "n.eccentricity",
    "eccentricity_error": "n.eccentricity_error",
    "gmag": "g.phot_g_mean_mag",
    "ruwe": "g.ruwe",
    "ipd_frac_multi_peak": "g.ipd_frac_multi_peak",
    "goodness_of_fit": "n.goodness_of_fit",
    "significance": "n.significance",
}
_ORBIT_FIELDS = ("period_days", "rv_amplitude_kms", "eccentricity")
_ORBIT_ERRORS = ("period_error_days", "rv_amplitude_error_kms", "eccentricity_error")
_MASS_FIELDS = ("primary_mass_msun", "primary_mass_error_msun")
_COLUMNS = ", ".join((
    "n.source_id", "n.nss_solution_type", *_NUMERIC_FIELDS.values(),
    "a.mass_flame", "a.mass_flame_lower", "a.mass_flame_upper",
))
_JOIN = (
    "FROM gaiadr3.nss_two_body_orbit AS n "
    "JOIN gaiadr3.gaia_source AS g ON n.source_id = g.source_id "
    "LEFT OUTER JOIN gaiadr3.astrophysical_parameters AS a ON n.source_id = a.source_id"
)
_CHECK_NAMES = {
    "known_object_literature": "Gaia NSS known-object and literature review",
    "scan_law_alias": "Gaia NSS scan-law period aliases",
    "blend_or_triple": "Gaia NSS blend or triple indicators",
    "solution_quality": "Gaia NSS solution quality",
    "rv_systematics": "Gaia NSS radial-velocity systematics",
}
_MASS_CAVEAT = (
    "The spectroscopic mass function f(M) sets a minimum edge-on companion mass conditional on the "
    "adopted primary mass and a two-body orbit. A direct companion-mass measurement requires more "
    "information. Luminous companions, triples and other inclinations remain possible. "
    "Unresolved light can bias the adopted FLAME primary mass."
)


def _finite_float(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def normalize_nss_config(raw: dict | None) -> dict:
    """Fill defaults and validate the inputs used to select and screen rows."""
    if raw is not None and (not isinstance(raw, dict) or raw.keys() - DEFAULT_NSS_CONFIG.keys()):
        raise ValueError("invalid NSS config keys")
    config = {**DEFAULT_NSS_CONFIG, **(raw or {})}
    types = config["solution_types"]
    if not isinstance(types, (list, tuple)) or not types or any(t not in _SOLUTION_TYPES for t in types):
        raise ValueError("solution_types must list supported Gaia NSS solution types")
    config["solution_types"] = list(dict.fromkeys(types))
    if type(config["top"]) is not int or not 1 <= config["top"] <= 200:
        raise ValueError("top must be an integer from 1 to 200")
    for key in DEFAULT_NSS_CONFIG.keys() - {"solution_types", "top"}:
        number = config[key]
        if type(number) not in (int, float) or _finite_float(number) is None:
            raise ValueError(f"{key} must be a finite number")
    return config


def _source_id(value) -> str:
    sid = str(value) if type(value) in (int, str) else ""
    if not re.fullmatch(r"[0-9]{1,19}", sid) or int(sid) > 2**63 - 1:
        raise ValueError("Gaia DR3 source_id must be a decimal integer in the catalogue range")
    return str(int(sid))


def _coordinates(ra, dec) -> tuple[float, float]:
    ra, dec = _finite_float(ra), _finite_float(dec)
    if ra is None or dec is None or not (0 <= ra <= 360 and -90 <= dec <= 90):
        raise ValueError("ra_deg and dec_deg must be finite and within the sky coordinate ranges")
    return ra % 360.0, dec


def _candidate(raw: dict, endpoint: str, adql: str, retrieved: str) -> dict:
    sid = _source_id(raw.get("source_id"))
    row = {key: _finite_float(raw.get(column.split(".")[1])) for key, column in _NUMERIC_FIELDS.items()}
    row["ra_deg"], row["dec_deg"] = _coordinates(row["ra_deg"], row["dec_deg"])
    mass, lower, upper = (_finite_float(raw.get(f)) for f in ("mass_flame", "mass_flame_lower", "mass_flame_upper"))
    mass = mass if mass is not None and mass > 0 else None
    error = None
    if mass is not None and lower is not None and upper is not None and lower <= mass <= upper:
        error = _finite_float(max(mass - lower, upper - mass))
    return dict(
        row, name=f"Gaia DR3 {sid}", gaia_dr3_id=sid,
        nss_solution_type=(raw.get("nss_solution_type") or "").strip(),
        primary_mass_msun=mass, primary_mass_error_msun=error,
        catalogue_endpoint=endpoint, catalogue_query=adql, catalogue_retrieved_utc=retrieved,
        position_source=_POSITION_SOURCE, epoch="J2016.0",
    )


def _aip_rows(adapter, adql):
    from astropy.io.votable import parse
    from numpy.ma import is_masked

    from .ingest.tap import normalize_votable_bytes

    payload = {"REQUEST": "doQuery", "LANG": "ADQL", "QUERY": adql, "FORMAT": "votable"}
    response = adapter.http_get(GAIA_AIP_NSS_TAP, params=payload, timeout=12.0)
    response.raise_for_status()
    try:
        votable = parse(io.BytesIO(normalize_votable_bytes(response.content)))
    except (ExpatError, ParseError, ValueError) as exc:
        raise AdapterError(f"Gaia@AIP returned an invalid VOTable ({exc})") from exc
    statuses = [str(info.value).upper() for info in votable.iter_info() if info.name == "QUERY_STATUS"]
    if any(status != "OK" for status in statuses):
        raise AdapterError(f"Gaia@AIP VOTable query status {', '.join(statuses)}")
    table = votable.get_first_table().to_table(use_names_over_ids=True)
    projection = re.sub(r"^SELECT TOP \d+ ", "", adql.split(" FROM ", 1)[0])
    required = {column.strip().rsplit(".", 1)[-1] for column in projection.split(",")}
    if not required <= set(table.colnames):
        raise AdapterError("Gaia@AIP VOTable is missing requested source or orbit fields")
    rows = []
    for item in table:
        raw = {}
        for key in table.colnames:
            value = item[key]
            raw[key] = None if is_masked(value) else value.item() if hasattr(value, "item") else value
        raw["source_id"] = _source_id(raw["source_id"])
        rows.append(raw)
    return rows


def _fetch_rows(adql: str, fetch, *, adapter=None) -> tuple[list[dict], str, str, str]:
    from requests import RequestException

    endpoint = GAIA_NSS_TAP
    if fetch is not None:
        return fetch(adql), endpoint, adql, now_utc()
    adapter = adapter or GaiaAdapter()
    try:
        rows = adapter.tap_csv(endpoint, adql)
    except (RequestException, OSError, AdapterError) as esa_error:
        endpoint = GAIA_AIP_NSS_TAP
        adql = adql.replace("LEFT OUTER JOIN", "LEFT JOIN")
        try:
            rows = _aip_rows(adapter, adql)
        except (OSError, RuntimeError, ValueError, LookupError) as aip_error:
            raise AdapterUnavailable(f"Gaia NSS query failed at ESA ({esa_error}) and {endpoint} ({aip_error})") from aip_error
    return rows, endpoint, adql, now_utc()


def fetch_nss_candidates(config: dict, *, fetch=None) -> list[dict]:
    """Return the bounded significance-ranked Gaia sample with query provenance."""
    config = normalize_nss_config(config)
    types = ", ".join(f"'{t}'" for t in config["solution_types"])
    # Finite range predicates exclude NULL, NaN and infinity at TAP before applying TOP.
    finite_orbit = " AND ".join(
        f"{_NUMERIC_FIELDS[field]} BETWEEN -1.7976931348623157E308 AND 1.7976931348623157E308"
        for field in _ORBIT_FIELDS
    )
    adql = (
        f"SELECT TOP {config['top']} {_COLUMNS} {_JOIN} "
        f"WHERE n.nss_solution_type IN ({types}) AND {finite_orbit} "
        "AND g.ra BETWEEN 0 AND 360 AND g.dec BETWEEN -90 AND 90 "
        "ORDER BY n.significance DESC, n.source_id ASC"
    )
    raw_rows, endpoint, adql, retrieved = _fetch_rows(adql, fetch)
    candidates = []
    for raw in raw_rows[:config["top"]]:
        try:
            row = _candidate(raw, endpoint, adql, retrieved)
        except ValueError:
            continue
        if row["nss_solution_type"] in config["solution_types"] and all(row[f] is not None for f in _ORBIT_FIELDS):
            candidates.append(row)
    return candidates


def refresh_nss_target(row: dict, *, fetch=None) -> dict:
    """Fetch a unique solution for the exact Gaia DR3 source ID."""
    sid = row.get("gaia_dr3_id")
    if sid is None or sid == "":
        match = re.fullmatch(r"Gaia DR3 ([0-9]+)", str(row.get("name", "")))
        sid = match[1] if match else None
    sid = _source_id(sid)
    adql = f"SELECT TOP 2 {_COLUMNS} {_JOIN} WHERE n.source_id = {sid}"
    rows, endpoint, adql, retrieved = _fetch_rows(adql, fetch)
    if len(rows) != 1 or _source_id(rows[0].get("source_id")) != sid:
        raise ValueError(f"expected exactly one Gaia DR3 NSS row for source {sid}")
    return validate_nss_target_row(_candidate(rows[0], endpoint, adql, retrieved))


def validate_nss_target_row(row: dict) -> dict:
    """Validate the target identity, position and retrieval provenance."""
    if not isinstance(row, dict):
        raise ValueError("NSS target row must be a mapping")  # noqa: TRY004 - The validator uses ValueError.
    name = row.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.splitlines()) != 1:
        raise ValueError("NSS target name is required on one line")
    sid = _source_id(row.get("gaia_dr3_id"))
    ra, dec = _coordinates(row.get("ra_deg"), row.get("dec_deg"))
    query = row.get("catalogue_query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("NSS target catalogue_query is required")
    timestamp = row.get("catalogue_retrieved_utc")
    if isinstance(timestamp, str) and timestamp.endswith("Z"):
        timestamp = timestamp[:-1] + "+00:00"
    try:
        retrieved = datetime.fromisoformat(timestamp)
        if retrieved.utcoffset() is None:
            raise ValueError("missing time zone")
    except (TypeError, ValueError) as exc:
        raise ValueError("catalogue_retrieved_utc must be a timezone-aware ISO-8601 timestamp") from exc
    return dict(row, gaia_dr3_id=sid, ra_deg=ra, dec_deg=dec)


def _threshold_control(*comparisons: bool | None) -> str:
    if False in comparisons:
        return "triggered"
    return "unknown" if None in comparisons else "clear"


def _controls(row: dict, config: dict, external_controls) -> dict:
    fit, sig, period, ruwe, peaks = (row[key] for key in (
        "goodness_of_fit", "significance", "period_days", "ruwe", "ipd_frac_multi_peak",
    ))
    quality = _threshold_control(
        fit <= config["max_goodness_of_fit"] if fit is not None else None,
        sig >= config["min_significance"] if sig is not None else None,
        True if all(row[f] is not None and row[f] >= 0 for f in _ORBIT_ERRORS) else None,
    )
    blend = _threshold_control(
        ruwe <= config["max_ruwe"] if ruwe is not None else None,
        peaks <= 10 if peaks is not None else None,
    )
    alias = "unknown"
    if period is not None:
        alias = "triggered" if any(p * 0.97 <= period <= p * 1.03 for p in _SCAN_PERIODS) else "clear"
    external = dict(external_controls or {})
    if external.keys() - {"known_object_literature", "rv_systematics"}:
        raise ValueError("external_controls accepts known_object_literature and rv_systematics")
    return dict(external, solution_quality=quality, blend_or_triple=blend, scan_law_alias=alias)


def _mass_constraint(row: dict):
    if row.get("nss_solution_type") not in _RV_SOLUTIONS:
        return None, "This solution type falls outside the SB1 and AstroSpectroSB1 mass screen. A photocentre orbit alone cannot supply primary RV."
    values = {f: row[f] for f in (*_ORBIT_FIELDS, *_ORBIT_ERRORS, *_MASS_FIELDS)}
    if any(v is None for v in values.values()):
        return None, "The mass screen requires finite orbit measurements, a FLAME primary mass and their uncertainties."
    try:
        mass = asdict(spectroscopic_mass_constraint(SpectroscopicOrbit(**values, primary_rv_is_measured=True)))
        function_interval = mass["mass_function_interval_msun"]
        companion_interval = mass["minimum_companion_interval_msun"]
        if all(isfinite(v) for v in (mass["mass_function_msun"], mass["minimum_companion_msun"],
                                     *function_interval, *companion_interval)):
            mass.update(mass_function_interval_msun=list(function_interval),
                        minimum_companion_interval_msun=list(companion_interval))
            return mass, "The intervals use the supplied error widths as simultaneous input bounds."
    except (ValueError, OverflowError):
        pass
    return None, "The orbit or its uncertainty bounds fall outside the domain of the mass calculation."


def _write_screen(root: Path, out: Path, row: dict, config: dict, triage: dict, *, cid: str) -> str:
    rel = out.relative_to(root)
    paths = {field: (rel / filename).as_posix() for field, filename in (
        ("spec", "SPEC.yaml"), ("report", "REPORT.md"), ("search_log", "SEARCH_LOG.md"),
    )}
    sid = row["gaia_dr3_id"]
    title = f"Gaia DR3 {sid} NSS companion screen"
    product_id = f"gaiadr3.nss_two_body_orbit source_id {sid}"
    summary = {
        "lead": "The Gaia orbit passed the mass-function threshold with no triggered controls. The result is an Unverified lead.",
        "artifact": "At least one negative control triggered. The screen rejected the orbit as a dark-companion lead.",
        "null": "The screen retained zero leads for this Gaia source.",
    }[triage["outcome"]]
    states = {"clear": "passed", "triggered": "failed", "unknown": "not_tested"}
    checks = [
        {"name": _CHECK_NAMES[key], "state": states[triage["controls"][key]], "reported_as": triage["controls"][key]}
        for key in NEGATIVE_CONTROLS
    ]
    target = {key: row[key] for key in ("name", "gaia_dr3_id", "ra_deg", "dec_deg")}
    target.update(frame="ICRS", epoch="J2016.0", position_source=_POSITION_SOURCE)
    record = {
        "schema": skyrecord.SCHEMA, "id": cid, "title": title,
        "kind": "Gaia NSS companion screen", "status": "completed",
        "outcome": {"lead": "lead", "artifact": "pipeline_check", "null": "bounded_null"}[triage["outcome"]],
        "evidence": triage["evidence"], "date": now_utc()[:10], "summary": summary,
        **paths, "targets": [target], "products": [{"id": product_id, "archive": "gaia"}], "checks": checks,
    }
    spec = {
        "campaign_id": cid, "mode": "nss_companion", "nss": config, "targets": [target],
        "source_row": "SOURCE_ROW.json",
        "external_controls": {key: triage["controls"][key] for key in ("known_object_literature", "rv_systematics")},
    }
    atomic_write_text(out / "SPEC.yaml", yaml.safe_dump(spec, sort_keys=False))
    atomic_write_json(out / "SOURCE_ROW.json", row)
    atomic_write_json(out / "NSS_TRIAGE.json", triage)
    lines = [f"# {title}", "", summary, "",
             f"The screen used `{product_id}` and the Gaia DR3 source and FLAME tables.",
             f"The mass-function threshold was {config['min_mass_function_msun']:g} solar masses.",
             "", "## Negative controls", "",
             "| Check | Screen result |", "| --- | --- |"]
    lines.extend(f"| {c['name']} | {c['reported_as']} |" for c in checks)
    lines.extend(["", "## Mass constraint", ""])
    mass = triage["mass_constraint"]
    if mass is not None:
        for key, label in (("mass_function", "f(M)"), ("minimum_companion", "The minimum edge-on companion mass")):
            lower, upper = mass[f"{key}_interval_msun"]
            lines.append(f"{label} is {mass[f'{key}_msun']:.6g} solar masses "
                         f"with an input-error envelope of {lower:.6g} to {upper:.6g} solar masses.")
        lines.append("")
    lines.extend(triage["caveats"])
    lines.extend(["", "The Gaia significance statistic and these cuts leave the search-wide false-alarm rate uncalibrated.",
                  "Independent radial velocities across orbital phases can test the Gaia orbit.",
                  "", "[Source row](SOURCE_ROW.json) · [Triage measurements](NSS_TRIAGE.json) · [Search log](SEARCH_LOG.md)"])
    atomic_write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    endpoint = row.get("catalogue_endpoint") or "an unspecified endpoint"
    atomic_write_text(out / "SEARCH_LOG.md",
                      f"# Gaia NSS source selection\n\n"
                      f"The screen evaluated one source, Gaia DR3 {sid}, using a row retrieved from "
                      f"{endpoint} at {row['catalogue_retrieved_utc']}.\n\n"
                      f"The source row records this ADQL query.\n\n"
                      f"```sql\n{row['catalogue_query']}\n```\n\n{summary}\n")
    if problems := skyrecord.validate(record, root):
        raise ValueError("invalid Gaia NSS sky record: " + ", ".join(problems))
    atomic_write_json(out / skyrecord.FILENAME, record)
    return summary


def run_nss_screen(root, out, row, config, *, ledger=None, external_controls=None, cid=None) -> dict:
    """Record a bounded catalogue screen and its measured inputs."""
    row = validate_nss_target_row(row)
    config = normalize_nss_config(config.get("nss", config) if isinstance(config, dict) else config)
    root, out = Path(root).resolve(), Path(out).resolve()
    if out == root or not out.is_relative_to(root):
        raise ValueError("NSS output directory must be a subdirectory of the run root")
    row.update({key: _finite_float(row.get(key)) for key in (*_NUMERIC_FIELDS, *_MASS_FIELDS)})
    controls = _controls(row, config, external_controls)
    reviewed = triage_nss(row["gaia_dr3_id"], controls)
    if cid is None:
        cid = f"gaia-dr3-{row['gaia_dr3_id']}"
    mass, caveat = _mass_constraint(row)
    outcome = "null"
    if reviewed.status == "rejected":
        outcome = "artifact"
    elif mass is not None and mass["mass_function_msun"] >= config["min_mass_function_msun"]:
        outcome = "lead"
    triage = {
        "source_id": reviewed.source_id, "nss_solution_type": row.get("nss_solution_type"),
        "status": reviewed.status, "controls": dict(reviewed.controls), "mass_constraint": mass,
        "outcome": outcome, "evidence": "Unverified lead" if outcome == "lead" else None,
        "caveats": [caveat, _MASS_CAVEAT],
    }
    receipt = out / "runner" / "RUN_SUMMARY.json"
    with ledger.recorded_run("cygnus.nss_cloud") if ledger is not None else nullcontext() as run:
        atomic_write_json(receipt, {"complete": False})
        summary = _write_screen(root, out, row, config, triage, cid=cid)
        if run is not None:
            run.summary = summary
        atomic_write_json(receipt, {"complete": True})
    return {"complete": True, "executed": ["nss_screen"], "triage": triage}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    screen = commands.add_parser("screen", help="Screen one Gaia DR3 source")
    source = screen.add_mutually_exclusive_group(required=True)
    source.add_argument("--row", type=Path, help="Read a saved source row without querying Gaia")
    source.add_argument("--source-id", help="Refresh a specific Gaia DR3 source")
    source.add_argument("--live", action="store_true", help="Refresh the first source from a bounded Gaia query")
    screen.add_argument("--config", type=Path, help="Read a YAML NSS config, cloud recipe or saved SPEC.yaml")
    screen.add_argument("--root", type=Path, default=Path.cwd())
    screen.add_argument("--out", type=Path, required=True, help="Output subdirectory of the run root")
    args = parser.parse_args(argv)
    try:
        settings = yaml.safe_load(args.config.read_text(encoding="utf-8")) if args.config else None
        controls = None
        if isinstance(settings, dict):
            controls = settings.get("external_controls")
            if settings.get("schema") == "cygnus.cloud/1":
                settings = settings.get("nss") or {}
            else:
                settings = settings.get("nss", settings)
        config = normalize_nss_config(settings)
        if args.row:
            row = json.loads(args.row.read_text(encoding="utf-8"))
        elif args.source_id is not None:
            row = refresh_nss_target({"gaia_dr3_id": args.source_id})
        else:
            candidates = fetch_nss_candidates(config)
            if not candidates:
                raise ValueError("the bounded Gaia NSS query returned no usable rows")
            row = refresh_nss_target(candidates[0])
        result = run_nss_screen(args.root, args.root / args.out, row, config, external_controls=controls)
    except (AdapterError, OSError, ValueError, yaml.YAMLError) as exc:
        screen.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
