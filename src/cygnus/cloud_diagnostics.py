"""Run budgeted T3 diagnostics and summarize the results for human review."""
from __future__ import annotations

import csv
import json
import math
import re
import zipfile
from collections.abc import Mapping
from datetime import datetime
from numbers import Real
from pathlib import Path
from urllib.parse import urlsplit

from .fileio import sha256_file
from .ledger import now_utc


def _finite_number(value):
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def _file(root, entry, suffixes):
    from .cloud import inside
    from .config import scratch_dir

    rel = entry.get("path", "")
    path = inside(scratch_dir(), rel[8:]) if rel.startswith("scratch:") else inside(root, rel)
    cap = {".json": 1, ".csv": 8, ".npz": 64, ".fits": 64}.get(path.suffix, 0) * 1024**2
    if path.suffix not in suffixes or not path.is_file() or path.stat().st_size > cap:
        raise ValueError("T3 input is missing, oversized or has an unsupported file type")
    expected = entry.get("sha256", "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or sha256_file(path) != expected:
        raise ValueError("T3 input checksum mismatch")
    return path


def _packet(root, entry, target, suffixes):
    if entry.get("target") != target.get("name") or entry.get("tic") != target.get("tic"):
        raise ValueError("T3 packet target identity differs from the refreshed source")
    event = target.get("defining_events", {}).get(entry.get("event_label"))
    if (event is None or type(entry.get("event_bjd")) not in (int, float) or
            not math.isclose(event, entry["event_bjd"], rel_tol=0, abs_tol=1e-8)):
        raise ValueError("T3 packet event differs from the measured defining event")
    source = entry.get("provenance", {})
    if any(not source.get(k) for k in ("archive", "product_id", "url", "retrieved_utc", "method")):
        raise ValueError("T3 packet lacks exact source provenance")
    url = urlsplit(source["url"])
    stamp = datetime.fromisoformat(source["retrieved_utc"].replace("Z", "+00:00"))
    if url.scheme != "https" or not url.hostname or url.username or url.password or stamp.tzinfo is None:
        raise ValueError("T3 source URL/time provenance is invalid")
    data = _file(root, entry, suffixes)
    if not entry.get("validation"):
        return None, "no checksum-bound input-quality validation receipt"
    validation_path = _file(root, entry["validation"], (".json",))
    validation = json.loads(validation_path.read_text())
    if (validation.get("target") != target.get("name") or validation.get("input_sha256") != entry["sha256"] or
            validation.get("state") != "passed" or not validation.get("checks") or
            not all(c.get("state") == "passed" and c.get("source") for c in validation["checks"])):
        return None, "input-quality receipt is absent/inconclusive/failed or bound to another input"
    return data, None


def _rv(root, entry, target):
    import numpy as np
    from .analysis.rv import fit_transit_tied_orbit

    path, reason = _packet(root, entry, target, (".csv",))
    if path is None:
        return {"ran": False, "state": "not_tested", "note": reason}
    if entry.get("time_standard") != "BJD_TDB" or entry.get("velocity_unit") != "km/s" or entry.get("rv_frame") != "barycentric":
        raise ValueError("RV packet needs BJD_TDB, barycentric velocities and km/s; no implicit conversion")
    from itertools import islice
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(islice(csv.DictReader(stream), 10001))
    if len(rows) > 10000:
        raise ValueError("RV table exceeds the bounded 10000-row input contract")
    arrays = [np.array([float(r[k]) for r in rows]) for k in ("time_bjd_tdb", "rv_kms", "sigma_kms")]
    if len(rows) < 6 or not all(np.isfinite(a).all() for a in arrays) or np.any(arrays[2] <= 0) or len(np.unique(arrays[0])) < 6:
        raise ValueError("RV fit needs at least six finite distinct epochs with positive uncertainties")
    periods = entry.get("periods_days", [])
    jitters = entry.get("jitters_kms", [0.])
    if not 1 <= len(periods) <= 32 or not 1 <= len(jitters) <= 10 or any(
            type(p) not in (int, float) or not math.isfinite(p) or p <= 0 for p in periods):
        raise ValueError("RV trial-period grid must be finite, positive and bounded")
    if any(type(j) not in (int, float) or not math.isfinite(j) or j < 0 for j in jitters):
        raise ValueError("RV jitter grid must be finite and nonnegative")
    transit = entry.get("event_bjd")
    if transit is None or not math.isfinite(float(transit)):
        raise ValueError("RV fit needs a verified transit epoch")
    result = fit_transit_tied_orbit(*arrays, float(transit), periods, jitters_kms=jitters)
    if not result["fits"]:
        raise ValueError("RV fit emitted no usable conditional fits")
    return {"ran": True, "state": "inconclusive", "result": result, "input_sha256": entry["sha256"],
            "provenance": entry["provenance"], "validation": entry["validation"],
            "note": "Conditional orbit fits only; no period selection, companion mass or independent validation."}


def _prf(root, entry, target):
    import numpy as np
    from .analysis.prf import profile_source_preference

    path, reason = _packet(root, entry, target, (".npz",))
    if path is None:
        return {"ran": False, "state": "not_tested", "note": reason}
    if entry.get("instrument") != "TESS" or entry.get("pixel_unit") != "cutout_pixel" or entry.get("flux_unit") != "electron/s":
        raise ValueError("PRF packet needs TESS, cutout_pixel positions and electron/s image/error units")
    with zipfile.ZipFile(path) as archive:
        if len(archive.infolist()) > 8 or sum(i.file_size for i in archive.infolist()) > 64 * 1024**2:
            raise ValueError("PRF packet exceeds its decompressed memory budget")
    with np.load(path, allow_pickle=False) as data:
        diff, sigma, prf = (np.asarray(data[k], float) for k in ("difference", "sigma", "prf"))
    if (diff.ndim != 2 or sigma.shape != diff.shape or prf.ndim != 2 or max(diff.shape) > 101 or
            prf.shape != (117, 117) or not all(np.isfinite(a).all() for a in (diff, sigma, prf)) or
            np.any(sigma <= 0) or np.any(prf < 0) or prf.sum() <= 0):
        raise ValueError("invalid PRF/difference image/error arrays")
    positions, shifts, floors = entry.get("positions", {}), entry.get("shifts", []), entry.get("floors", [.01, .03, .05])
    if (not isinstance(positions, Mapping) or not 2 <= len(positions) <= 20 or target["name"] not in positions
            or not isinstance(shifts, (tuple, list)) or not 1 <= len(shifts) <= 100
            or not isinstance(floors, (tuple, list)) or not 2 <= len(floors) <= 10):
        raise ValueError("PRF test needs target/competitor positions and bounded registration/model-floor sensitivity grids")
    for pair in [*positions.values(), *shifts]:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not all(map(_finite_number, pair)):
            raise ValueError("PRF positions and registration shifts must be pairs of finite numbers")
    if any(not _finite_number(f) or f <= 0 for f in floors):
        raise ValueError("PRF model floors must be finite and positive")
    result = profile_source_preference(diff, sigma, prf, positions, shifts=shifts, floors=floors)
    return {"ran": True, "state": "inconclusive", "result": result, "input_sha256": entry["sha256"],
            "provenance": entry["provenance"], "validation": entry["validation"],
            "note": "Source preference under supplied models; no automatic on-target pass or independent-sky claim."}


def _metadata(target, archives):
    from .multi.archives.base import get
    from .multi.archives.base import Target

    queries, results = [], {}
    for name in archives:
        adapter = get(name)
        tap = adapter.tap_csv
        owned_tap = "tap_csv" in vars(adapter)

        def capture(endpoint, query, _name=name, _tap=tap, **kwargs):
            queries.append({"archive": _name, "endpoint": endpoint, "query": query, "retrieved_utc": now_utc()})
            return _tap(endpoint, query, **kwargs)

        adapter.tap_csv = capture
        try:
            refs = adapter.discover(Target(name=target["name"], ra_deg=float(target["ra_deg"]),
                                           dec_deg=float(target["dec_deg"]), tic=target.get("tic")), limit=20)
            results[name] = {"state": "answered", "products": [r.as_dict() for r in refs]}
        except Exception as exc:
            results[name] = {"state": "unavailable", "error": f"{type(exc).__name__}: {exc}"}
        finally:
            if owned_tap:
                adapter.tap_csv = tap
            else:
                delattr(adapter, "tap_csv")
    return {"ran": all(r["state"] == "answered" for r in results.values()), "state": "inconclusive",
            "archives": results, "queries": queries,
            "note": "Metadata only. A cone/box match does not establish source identity, public bytes or RV precision."}


def run_diagnostics(root, record, inputs, requested, *, target=None, archives=("koa",),
                    stage_dir=None, out_dir=None, auto_build=False, builders=None):
    """Run requested tests and record the inputs used to execute them."""
    from . import t3_packets

    target = target or next(iter(record.get("targets", [])), {})
    builders = builders or {}
    defaults = {"rv_fit": t3_packets.build_rv_packet_from_stage,
                "prf_source_fit": t3_packets.build_prf_packet_from_stage}
    events, aliases = target.get("defining_events", {}), target.get("period_aliases", ())
    if stage_dir is not None:
        try:
            events, aliases = t3_packets._stage_events(root, stage_dir, target)
        except (OSError, TypeError, ValueError, KeyError):
            events, aliases = [], []
    tests = {}
    packets = {}
    for name in requested:
        if name not in ("archive_metadata", "rv_fit", "prf_source_fit", "independent_sky"):
            raise ValueError("unsupported T3 diagnostic")
        if not target.get("name"):
            tests[name] = {"ran": False, "state": "not_tested", "note": "The exact target identity is unavailable."}
        elif name == "archive_metadata":
            tests[name] = _metadata(target, archives)
        elif name == "independent_sky":
            sky_check = builders.get(name, t3_packets.check_independent_sky)
            tests[name] = sky_check(
                target, defining_events=events, period_aliases=aliases,
                discovery_products=[*record.get("products", []), *target.get("discovery_products", ()),
                                    *(e.get("product") for e in events if isinstance(e, dict) and e.get("product"))],
                discovery_sectors=target.get("discovery_sectors", ()))
        else:
            entry = inputs.get(name)
            untested = {"ran": False, "state": "not_tested", "note": "A provenance-bound input packet is required."}
            if not entry and auto_build:
                builder = builders.get(name, defaults[name])
                built = (builder(Path(root), stage_dir, out_dir, target=target)
                         if stage_dir is not None and out_dir is not None else
                         {"built": False, "reason": "The T2 and T3 output directories are required for packet building."})
                if built["built"]:
                    entry = built["packet"]
                else:
                    untested["build_note"] = built["reason"]
            tests[name] = (_rv if name == "rv_fit" else _prf)(Path(root), entry, target) if entry else untested
            if entry:
                packets[name] = entry
    result = {"schema": "cygnus.cloud_diagnostics/1", "tests": tests,
              "complete": bool(tests) and all(row["ran"] for row in tests.values()),
              "note": "Completion records which diagnostics ran. Review the scientific sources behind the validation receipts."}
    if packets:
        result["packets"] = packets
    if stage_dir is not None:
        result["defining_events"] = [
            {"label": e["label"], "product_id": e["product"], **{k: e["fit"][k] for k in
             ("mid_bjd", "duration_h", "depth_ppm", "depth_err_ppm")}} for e in events]
        result["period_aliases_days"] = t3_packets._alias_periods(aliases)
    return result


def _blend_preference(test, name):
    result = test.get("result", {})
    floors = result.get("per_floor", {})
    if not test.get("ran") or result.get("preference_flips") is not False or not floors or not name:
        return None
    bests = {row.get("best", result.get("best")) for row in floors.values()}
    if len(bests) != 1:
        return None
    best = next(iter(bests))
    if best is None or best == name:
        return None
    differences = {}
    for floor, row in floors.items():
        scores = row.get("chi2", {})
        target_chi2, best_chi2 = scores.get(name), scores.get(best)
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (target_chi2, best_chi2)):
            return None
        differences[floor] = target_chi2 - best_chi2
    if min(differences.values()) >= 25:
        return {"preferred_source": best, "delta_chi2_per_floor": differences}
    return None


def _best_rv_fit(test):
    if not test.get("ran"):
        return None
    fits = [fit for fit in test.get("result", {}).get("fits", ())
            if _finite_number(fit.get("chi2"))]
    return min(fits, key=lambda fit: fit["chi2"], default=None)


def _next_observations(record, target, diagnostics, stage_aliases=()):
    from .t3_packets import _alias_periods

    position = next(iter(record.get("targets", [])), {})
    ra = target.get("ra_deg", position.get("ra_deg"))
    dec = target.get("dec_deg", position.get("dec_deg"))
    epochs = diagnostics.get("tests", {}).get("independent_sky", {}).get("tested_epochs", [])
    aliases = _alias_periods(target.get("period_aliases", stage_aliases) or
                             diagnostics.get("period_aliases_days") or epochs)
    events = diagnostics.get("defining_events", [])
    measured_depth = next((e.get("depth_ppm") for e in events if e.get("depth_ppm") is not None), None)
    return [
        {"instrument": "Ground-based time-series photometer with seeing-limited imaging",
         "frame": target.get("frame", position.get("frame", "ICRS")),
         "ra_deg": ra, "dec_deg": dec, "tmag": target.get("tmag"),
         "depth_ppm": measured_depth if measured_depth is not None else target.get("depth_ppm"),
         "period_aliases_days": aliases, "catalogue_period_days": target.get("period_days"),
         "defining_events_bjd_tdb": target.get("defining_events", {}),
         "reason": "Observe a predicted window with flanking baseline and resolve the target and nearby stars."},
        {"instrument": "Stabilized high-resolution optical spectrograph",
         "frame": target.get("frame", position.get("frame", "ICRS")),
         "ra_deg": ra, "dec_deg": dec, "tmag": target.get("tmag"),
         "depth_ppm": measured_depth if measured_depth is not None else target.get("depth_ppm"),
         "period_aliases_days": aliases, "catalogue_period_days": target.get("period_days"),
         "defining_events_bjd_tdb": target.get("defining_events", {}),
         "reason": "Obtain at least six barycentric RV epochs across trial phases and inspect line profiles."},
    ]


def synthesize_t3_verdict(record, diagnostics, target):
    """Recommend a review outcome from the recorded diagnostics."""
    tests = diagnostics["tests"]
    prf = _blend_preference(tests.get("prf_source_fit", {}), target.get("name"))
    rv = _best_rv_fit(tests.get("rv_fit", {}))
    amplitude = rv.get("semiamplitude_kms") if rv else None
    error = rv.get("formal_error_kms") if rv else None
    sky = tests.get("independent_sky", {})
    sky_passed = sky.get("ran") is True and sky.get("state") == "passed"
    verdict = {"schema": "cygnus.t3_verdict/1", "target": target.get("name"),
               "record_id": record.get("id"), "evidence_unchanged": True, "automated_promotion": False,
               "independent_sky_passed": sky_passed,
               "next_observations": [], "evidence": record.get("evidence")}
    if prf is not None:
        verdict.update(verdict="recommend_close_blend", detail=prf,
                       reason="The same competing source improves chi-square by at least 25 at every PRF model floor.")
    elif (_finite_number(amplitude) and abs(amplitude) >= 5
          and _finite_number(error) and error > 0 and abs(amplitude) / error >= 5):
        verdict.update(verdict="recommend_close_companion", detail=rv,
                       reason="The minimum chi-square transit-tied fit has a semiamplitude of at least 5 km/s "
                              "and a formal significance of at least 5 sigma. Review the model and potential line blending.")
    elif sky.get("ran") and sky.get("state") == "failed":
        verdict.update(verdict="recommend_close_independent_null",
                       reason="Independent photometry rules out the defining depth in the covered surviving alias windows.")
    elif tests and all(test.get("ran") for test in tests.values()):
        reason = ("The independent-sky check passed. Review the injection-recovery and evidence requirements for T4."
                  if sky_passed else "The requested diagnostics ran. T4 review still needs a passing independent epoch.")
        verdict.update(verdict="ready_for_human_review", reason=reason)
    elif (tests.get("archive_metadata", {}).get("ran")
          and not any(diagnostics.get("packets", {}).get(name) or tests.get(name, {}).get("ran")
                      for name in ("rv_fit", "prf_source_fit"))):
        verdict.update(verdict="archival_ceiling", reason="Archive metadata are available. RV and PRF input packets are missing.",
                       next_observations=_next_observations(record, target, diagnostics))
    else:
        verdict.update(verdict="incomplete", reason="The requested diagnostics need additional inputs or usable archive coverage.")
    return verdict


def render_t3_dossier(record, diagnostics, verdict, target):
    """Render the diagnostic results, source receipts and review decision as Markdown."""
    position = next(iter(record.get("targets", [])), {})
    tests = diagnostics["tests"]
    lines = ["# CYGNUS CANDIDATE DOSSIER", "", f"## {target.get('name', record.get('id', 'Target'))}", "",
             f"The Cygnus record ID is `{record.get('id', 'unavailable')}`. "
             f"The recorded evidence level is **{record.get('evidence') or 'unassigned'}**.",
             "", "## Review recommendation", "", f"**{verdict['verdict']}**", "", verdict["reason"],
             "", "## Position and measured event", ""]
    ra = target.get("ra_deg", position.get("ra_deg"))
    dec = target.get("dec_deg", position.get("dec_deg"))
    if ra is not None and dec is not None:
        frame = target.get("frame", position.get("frame", "ICRS"))
        epoch = target.get("epoch", position.get("epoch", "unavailable"))
        lines.append(f"The target position is RA {ra}°, Dec {dec}° in {frame} at epoch {epoch}.")
    for entry in diagnostics.get("defining_events", []):
        description = (f"Event {entry['label']} has a midpoint of {entry['mid_bjd']} BJD_TDB "
                       f"and a duration of {entry['duration_h']} hours.")
        depth, uncertainty = entry.get("depth_ppm"), entry.get("depth_err_ppm")
        if _finite_number(depth):
            measurement = f"{depth} ± {uncertainty}" if _finite_number(uncertainty) else str(depth)
            description += f" The measured depth is {measurement} ppm."
        lines.append(description)
    if not diagnostics.get("defining_events"):
        for label, mid in target.get("defining_events", {}).items():
            lines.append(f"Event {label} has a midpoint of {mid} BJD_TDB.")
    if _finite_number(target.get("depth_ppm")):
        lines.append(f"The catalogue reports a depth of {target['depth_ppm']} ppm.")
    periods = ", ".join(f"{float(period):.8g}" for period in diagnostics.get("period_aliases_days") or ()
                        if _finite_number(period))
    if periods:
        lines.append(f"The surviving trial periods in days are {periods}.")

    lines.extend(["", "## Diagnostic results and provenance", ""])
    labels = {"archive_metadata": "Archive metadata", "prf_source_fit": "PRF source fit",
              "rv_fit": "Transit-tied RV fit", "independent_sky": "Independent-epoch photometry"}
    for name, test in tests.items():
        state = test["state"].replace("_", " ")
        lines.append(f"### {labels[name]}")
        lines.extend(["", f"The recorded state is {state}. {test.get('note', '')}"])
        if test.get("build_note"):
            lines.append(test["build_note"])
        source = test.get("provenance")
        if source:
            lines.append(f"Input `{source['product_id']}` came from {source['archive']} "
                         f"with retrieval recorded at {source['retrieved_utc']}. {source['method']}")
            lines.append(f"The input SHA-256 is `{test['input_sha256']}`. [Archive product]({source['url']})")
        for query in test.get("queries", ()):
            lines.append(f"The {query['archive']} query ran at {query['retrieved_utc']}. "
                         f"The query string is in `diagnostics.json`. [Archive endpoint]({query['endpoint']})")
        for product in test.get("products", ()):
            lines.append(f"Independent product `{product['product_id']}` spans "
                         f"{product['start_bjd_tdb']} to {product['end_bjd_tdb']} BJD_TDB.")
        epochs = test.get("tested_epochs", ())
        if epochs:
            measured = sum(isinstance(depth := row.get("depth_ppm"), (int, float)) and _finite_number(depth)
                           for row in epochs)
            lines.append(f"Photometry yielded {measured} local depth measurements across {len(epochs)} predicted "
                         "product windows. Coverage and depth uncertainties are in `diagnostics.json`.")
        if test.get("excluded_same_pixel"):
            lines.append(f"The independent check excluded {len(test['excluded_same_pixel'])} products "
                         "that matched the discovery data or lacked separate TESS sector identity.")
        if name == "prf_source_fit":
            for floor, fit in test.get("result", {}).get("per_floor", {}).items():
                lines.append(f"At model floor {floor}, the lowest chi-square source is `{fit['best']}`.")
        if name == "rv_fit" and (fit := _best_rv_fit(test)):
            period, amplitude, error = (fit.get(key) for key in ("period_days", "semiamplitude_kms", "formal_error_kms"))
            if all(map(_finite_number, (period, amplitude, error))):
                lines.append(f"The lowest chi-square fit has period {float(period):.8g} days and semiamplitude "
                             f"{float(amplitude):.6g} ± {float(error):.6g} km/s under the trial orbit and nuisance model.")
            else:
                lines.append("The lowest chi-square fit has incomplete period, semiamplitude, or uncertainty measurements.")
        lines.append("")

    lines.extend(["## Competing explanations and follow-up", "",
                  "A dip can come from the target or a nearby eclipsing source. The PRF fit compares the "
                  "supplied source positions. The RV fit tests velocity changes tied to a trial transit "
                  "ephemeris. The photometry checks for repetition at predicted observing epochs.", ""])
    for observation in verdict.get("next_observations", ()):
        lines.append(f"- Use a {observation['instrument'].lower()}. {observation['reason']}")
    if not verdict.get("next_observations"):
        lines.append("Review the diagnostic inputs, coverage and conditional fits before deciding the next observation.")
    lines.extend(["", "## Reproduction", "",
                  "Use `SPEC.yaml` with the cloud run plan and the verified T2 checkpoint. "
                  "`INPUTS.json` identifies the supplied and built packets. `diagnostics.json` contains their "
                  "check results and `sky_record.json` retains the upstream vetting checks.", ""])
    return "\n".join(lines)
