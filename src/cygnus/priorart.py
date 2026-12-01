"""Prior-Art / Known-Object Gate.

Detects 'already known' collisions before any candidate leaves the worktree
(AGENTS.md protocol step 6; design & gates in ``ANALYSIS_STACK.md § Prior-Art``).

Contract:

* every candidate passes through this gate before evidence can rise above
  ``unverified_lead``;
* offline mode (``allow_network=False``) records every network service as
  ``not_tested`` — never ``passed`` — matching the audit-state discipline;
* each service adapter result string carries the epoch-relative phrasing
  ('no match / match detail as of <date>'), never a bare 'uncataloged'.
"""

from __future__ import annotations

import os
from urllib.parse import urlencode

from .candidate_record import CandidateRecord
from .coordinates import sep_arcsec as _sep_arcsec
from .ledger import Ledger, now_utc

# Domain -> services whose catalog results must be pinned (incl. versions).
SERVICES_BY_DOMAIN: dict[str, tuple[str, ...]] = {
    "planetary": (
        "NASA_Exoplanet_Archive",
        "TESS_TOI",
        "SIMBAD",
        "ExoFOP",
        "SPOC_DV_reports",
        "VSX",
        "Villanova_Kepler_EB",
        "ADS_literature",
    ),
    "variables": (
        "VSX",
        "SIMBAD",
        "GCVS",
        "ASAS_SN_variable_catalog",
        "ZTF_periodic_catalogs",
        "ADS_literature",
    ),
    "dark_companion": (
        "Gaia_NSS_TAP",
        "Gaia_black_hole_papers_ADS",
        "ADS_literature",
    ),
    "brown_dwarf": (
        "UltracoolSheet_style_compilations",
        "Montreal_White_Dwarf_DB",
        "ADS_literature",
    ),
    "solar_system": ("MPC", "SkyBoT", "NEOCP"),
    "lsb": ("SMUDGes_and_UDG_catalogs", "ADS_literature"),
    "transient": ("TNS", "ATel", "ALeRCE", "Gaia_alerts", "ADS_literature"),
    "microlensing": ("OGLE_EWS", "KMTNet_events", "ADS_literature"),
    "any": (),
}


CATALOGUE_SERVICES = ("NASA_Exoplanet_Archive", "TESS_TOI", "VSX", "SIMBAD")


def check_skybot(
    ra_deg: float | None,
    dec_deg: float | None,
    epoch_iso: str | None,
    *,
    radius_as: float = 10.0,
) -> str:
    """SkyBoT known-solar-system-object cone search (astroquery.imcce).

    Anonymous VO service [see DATA_SOURCES.md]. Must be called with the exact
    observation epoch because encoded trails are epoch-dependent.
    """
    if ra_deg is None or dec_deg is None or epoch_iso is None:
        return "not_tested (SkyBoT requires ra/dec/epoch inputs)"
    try:
        from astroquery.imcce import Skybot  # type: ignore
    except ImportError:
        return "not_tested (astroquery extras not installed)"
    try:
        import astropy.units as u
        from astropy.coordinates import SkyCoord
        from astropy.time import Time

        coord = SkyCoord(ra_deg * u.deg, dec_deg * u.deg, frame="icrs")
        table = Skybot.cone_search(
            coord,
            radius=u.Quantity(radius_as, u.arcsec),
            epoch=Time(epoch_iso, scale="utc"),
        )
        n = 0 if table is None else len(table)
        if n == 0:
            return f"no known SSO within {radius_as}\" (retrieved {now_utc()})"
        return (
            f"MATCH: {n} known SSO(s) within {radius_as}\" at epoch "
            f"{epoch_iso} — treat as known object, not a new discovery"
        )
    except Exception as exc:  # noqa: BLE001 - Record external service and parser failures as inconclusive.
        return f"inconclusive (SkyBoT error: {exc.__class__.__name__}: {exc})"


def apply_gate(
    candidate: CandidateRecord,
    *,
    domain: str = "any",
    allow_network: bool = False,
    ledger: Ledger | None = None,
    ra_deg: float | None = None,
    dec_deg: float | None = None,
    epoch_iso: str | None = None,
) -> dict[str, str]:
    """Run the prior-art gate and return {service: result-line} for the record.

    Offline scaffold default: every network-backed service is recorded
    ``not_tested`` with its concrete blocker, so the audit trail is explicit
    rather than silently skipped. Ledger rows are written when available.
    """
    results: dict[str, str] = {}
    catalogue_checks = {}
    services = tuple(SERVICES_BY_DOMAIN.get(domain, ()))
    for svc in services:
        if svc == "SkyBoT":
            if not allow_network:
                results[svc] = "not_tested (offline scaffold; rerun with allow_network=True)"
            else:
                results[svc] = check_skybot(ra_deg, dec_deg, epoch_iso)
        elif svc in CATALOGUE_SERVICES:
            if not allow_network:
                results[svc] = "not_tested (offline; rerun with allow_network=True)"
            elif ra_deg is None or dec_deg is None:
                results[svc] = "not_tested (cone search needs ra/dec)"
            else:
                check = catalogue_audit(ra_deg, dec_deg, services=[svc])[svc]
                catalogue_checks[svc] = check
                results[svc] = check["result"]
        else:
            results[svc] = "not_tested (adapter not implemented in scaffold)"
    if ledger is not None:
        for svc, res in results.items():
            check = catalogue_checks.get(svc)
            query = check["query"] if check else f"domain={domain}"
            if check and not query.startswith(check["endpoint"]):
                query = f"{check['endpoint']} {query}"
            ledger.add_prior_art(
                service=svc,
                result=res,
                gate="prior_art",
                query=query,
                candidate_id=candidate.candidate_id,
                retrieved_utc=check["retrieved_utc"] if check else None,
            )
    return results


# ------------------------------------------------------------------ catalogue cone-search adapters
# Anonymous TAP services (DATA_SOURCES.md). Each returns a dated result line and the query verbatim,
# so the ledger's prior_art table records exactly what was asked and when. Errors are reported as
# errors (state 'error'), never as 'no match'.
_EXO_TAP = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"
_VIZIER_TAP = "https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync"
_VIZIER_CFA_ASU = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
_VIZIER_IDIA_ASU = "https://vizier.idia.ac.za/viz-bin/asu-tsv"
_SIMBAD_TAP = "https://simbad.idia.ac.za/simbad/sim-tap/sync"
_SIMBAD_CFA_TAP = "https://simbad.cfa.harvard.edu/simbad/sim-tap/sync"
_SIMBAD_CDS_TAP = "https://simbad.cds.unistra.fr/simbad/sim-tap/sync"
_VSX_COLUMNS = ("Name", "Type", "Period", "RAJ2000", "DEJ2000")
_CONE_TIMEOUT = (3.0, 6.0)


class _InvalidCatalogueResponse(RuntimeError):
    pass


def _is_tap_outage(exc: Exception) -> bool:
    import requests

    if isinstance(exc, (requests.ConnectionError, requests.Timeout, _InvalidCatalogueResponse)):
        return True
    if isinstance(exc, requests.HTTPError):
        code = getattr(exc.response, "status_code", None)
        return code in (403, 404, 408, 429) or (isinstance(code, int) and 500 <= code <= 599)
    return False


def _vsx_asu_params(adql: str) -> dict:
    import re

    m = re.search(r"CIRCLE\('[^']+',\s*([-+0-9.]+),\s*([-+0-9.]+),\s*([0-9.]+)\)", adql)
    if not m or '"B/vsx/vsx"' not in adql:
        raise ValueError("Unsupported VizieR ADQL for CfA VSX fallback")
    ra, dec, r_deg = float(m.group(1)), float(m.group(2)), float(m.group(3))
    return {
        "-source": "B/vsx/vsx",
        "-c": f"{ra:.7f}{dec:+.7f}",
        "-c.rs": f"{r_deg * 3600.0:.6f}",
        "-out": ",".join(_VSX_COLUMNS),
        "-out.max": "500",
    }


def _vizier_cfa_vsx(params: dict, timeout: float | tuple[float, float], *, endpoint: str = _VIZIER_CFA_ASU) -> list[dict]:
    import requests

    r = requests.get(endpoint, params=params, headers={"User-Agent": "cygnus-priorart/0.1"}, timeout=timeout)
    r.raise_for_status()
    if any(flag in r.text.lower() for flag in ("query_status=error", "query_status=overflow")):
        raise _InvalidCatalogueResponse("CfA VizieR did not return a complete VSX table")
    lines = [ln for ln in r.text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        comments = [ln.strip() for ln in r.text.splitlines() if ln.lstrip().startswith("#")]
        has_table = any("B_vsx_vsx" in c or "B/vsx/vsx" in c for c in comments)
        declared = {
            c.split("\t")[1].strip() for c in comments
            if c.startswith("#Column\t") and len(c.split("\t")) >= 2
        }
        if has_table and set(_VSX_COLUMNS) <= declared:
            return []
        raise _InvalidCatalogueResponse("CfA VizieR did not return a complete VSX table")
    headers = [h.strip() for h in lines[0].split("\t")]
    if not set(_VSX_COLUMNS) <= set(headers):
        raise _InvalidCatalogueResponse("CfA VizieR did not return a complete VSX table")
    start = next((i + 1 for i, line in enumerate(lines[1:3], 1) if set("".join(line.split())) == {"-"}), 1)
    if start == 1 and len(lines) > start:
        parts = [part.strip().lower() for part in lines[start].split("\t")]
        if len(parts) == len(headers):
            units = dict(zip(headers, parts))
            if (not units["Name"] and not units["Type"] and units["Period"] in ("", "d")
                    and units["RAJ2000"] in ("deg", "h:m:s") and units["DEJ2000"] in ("deg", "d:m:s")):
                start += 1
    rows = []
    for ln in lines[start:]:
        parts = [p.strip() for p in ln.split("\t")]
        if len(parts) != len(headers):
            raise _InvalidCatalogueResponse("CfA VizieR returned an incomplete VSX row")
        rows.append(dict(zip(headers, parts)))
    if len(rows) >= int(params["-out.max"]):
        raise _InvalidCatalogueResponse("CfA VizieR VSX reached the row cap")
    return rows


def _tap_csv(url: str, adql: str, columns: tuple[str, ...], timeout: float | tuple[float, float]) -> list[dict]:
    import csv
    import io

    import requests

    r = requests.post(url, data={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql},
                      headers={"User-Agent": "cygnus-priorart/0.1"}, timeout=timeout)
    r.raise_for_status()
    reader = csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))
    if not set(columns) <= set(reader.fieldnames or ()):
        raise _InvalidCatalogueResponse("TAP response is missing the requested CSV columns")
    rows = list(reader)
    if any(None in row or any(row[c] is None for c in columns) for row in rows):
        raise _InvalidCatalogueResponse("TAP returned an incomplete CSV row")
    return rows


def _cone(ra, dec, r_deg, racol, deccol, frame="ICRS"):
    return f"CONTAINS(POINT('{frame}', {racol}, {deccol}), CIRCLE('{frame}', {ra:.7f}, {dec:.7f}, {r_deg:.7f})) = 1"


def _adapters(ra: float, dec: float, radius_arcsec: float) -> dict:
    import math

    r = radius_arcsec / 3600
    dra = r / max(0.01, math.cos(math.radians(dec)))
    return {
        "NASA_Exoplanet_Archive": (_EXO_TAP, f"SELECT pl_name, hostname, ra, dec, pl_orbper, pl_tranmid, pl_trandur FROM pscomppars WHERE {_cone(ra, dec, r, 'ra', 'dec')}",
                                   lambda row: f"{row['pl_name']} (host {row['hostname']})", ("ra", "dec")),
        # the TOI table does not support CONTAINS; box query then an exact separation cut below
        "TESS_TOI": (_EXO_TAP, (f"SELECT toi, tid, tfopwg_disp, ra, dec, pl_orbper, pl_tranmid, pl_trandurh "
                                f"FROM toi WHERE ra BETWEEN {ra - dra:.7f} AND {ra + dra:.7f} "
                                f"AND dec BETWEEN {dec - r:.7f} AND {dec + r:.7f}"),
                     lambda row: f"TOI-{row['toi']} (TIC {row['tid']}, disposition {row['tfopwg_disp'] or 'none'})", ("ra", "dec")),
        "VSX": (_VIZIER_TAP, f'SELECT "Name", "Type", "Period", RAJ2000, DEJ2000 FROM "B/vsx/vsx" WHERE {_cone(ra, dec, r, "RAJ2000", "DEJ2000")}',
                lambda row: f"{row['Name'].strip()} (type {row['Type'].strip() or '?'}, P {row['Period'] or '—'} d)", ("RAJ2000", "DEJ2000")),
        "SIMBAD": (_SIMBAD_TAP, f"SELECT main_id, otype, ra, dec FROM basic WHERE {_cone(ra, dec, r, 'ra', 'dec')}",
                   lambda row: f"{row['main_id']} ({row['otype']})", ("ra", "dec")),
    }


def catalogue_audit(ra_deg: float, dec_deg: float, *, radius_arcsec: float = 30.0,
                    services: list[str] | None = None, fetch=None) -> dict[str, dict]:
    """Cone-search known-object catalogues around a position (ICRS, J2000; no proper-motion propagation
    is applied, so fast movers can fall outside a small radius — use ≥ 30″ for nearby stars).

    Returns the endpoint, query, UTC, attempts and rows for each service. ``state`` is ``done`` or
    ``error``; a ``done`` result with no rows reads "no match in <service> within r″ as of <date>".
    """
    out = {}
    for svc, (url, adql, fmt, (rc, dc)) in _adapters(ra_deg, dec_deg, radius_arcsec).items():
        if services and svc not in services:
            continue
        mirrors = {_SIMBAD_TAP: (_SIMBAD_CFA_TAP, _SIMBAD_CDS_TAP),
                   _VIZIER_TAP: (_VIZIER_CFA_ASU, _VIZIER_IDIA_ASU)}.get(url, ())
        routes = [url, *mirrors] if fetch is None else [url]
        if os.environ.get("CYGNUS_MIRROR_FIRST") == "1" and len(routes) > 1:
            routes = [routes[1], routes[0], *routes[2:]] if svc == "SIMBAD" else routes[1:] + routes[:1]
        attempts = []
        try:
            for endpoint in routes:
                attempt = {"endpoint": endpoint, "query": adql}
                attempts.append(attempt)
                try:
                    asu = _vsx_asu_params(adql) if endpoint in (_VIZIER_CFA_ASU, _VIZIER_IDIA_ASU) else None
                    if fetch is not None:
                        rows = fetch(endpoint, adql)
                    elif asu:
                        attempt["query"] = f"{endpoint}?{urlencode(asu)}"
                        rows = _vizier_cfa_vsx(asu, _CONE_TIMEOUT, endpoint=endpoint)
                    else:
                        columns = tuple(c.strip().strip('"') for c in adql.split(" FROM ", 1)[0][7:].split(","))
                        rows = _tap_csv(endpoint, adql, columns, _CONE_TIMEOUT)
                    break
                except Exception as exc:
                    attempt["error"] = f"{type(exc).__name__}: {exc}"
                    if endpoint == routes[-1] or not _is_tap_outage(exc):
                        raise
                finally:
                    ts = attempt["retrieved_utc"] = now_utc()
            rows = [x for x in rows if x.get(rc) not in (None, "") and
                    _sep_arcsec(ra_deg, dec_deg, float(x[rc]), float(x[dc])) <= radius_arcsec]
            names = [fmt(x) for x in rows]
            if names:
                res = f"{len(names)} match(es) in {svc} within {radius_arcsec:g}\" as of {ts}: " + "; ".join(names[:12]) + \
                      ("" if len(names) <= 12 else f"; +{len(names) - 12} more")
            else:
                res = f"no match in {svc} within {radius_arcsec:g}\" as of {ts}"
            out[svc] = {"state": "done", "result": res, **attempt, "matches": names, "rows": rows}
        except Exception as exc:  # noqa: BLE001 - an outage is inconclusive, never 'no match'
            out[svc] = {"state": "error", "result": f"inconclusive ({svc} query failed as of {ts}: {type(exc).__name__}: {str(exc)[:200]})",
                        **attempt, "matches": [], "rows": []}
        out[svc]["attempts"] = attempts
    return out


def event_ephemeris_screen(event_bjd: float, rows: list[dict], *, tolerance_days: float = 1.0) -> list[dict]:
    """Flag possible published ephemeris coincidences for manual timing/TTV review.

    This is a deliberately broad screen, not an identity or false-alarm test.
    A missing period/epoch cannot clear a lead; catalogues may omit TTVs.
    """
    import math

    matches = []
    for row in rows:
        try:
            period = float(row["pl_orbper"])
            epoch = float(row["pl_tranmid"])
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (period, epoch)) or period <= 0:
            continue
        cycle = round((event_bjd - epoch) / period)
        predicted = epoch + cycle * period
        residual = event_bjd - predicted
        if abs(residual) <= tolerance_days:
            matches.append({"name": row.get("pl_name") or f"TOI-{row.get('toi')}",
                            "event_bjd": event_bjd, "cycle": cycle,
                            "predicted_bjd": predicted, "residual_days": residual,
                            "screen_tolerance_days": tolerance_days,
                            "period_days": period, "reference_epoch_bjd": epoch})
    return matches


def review_event_time_prior_art(catalogues: dict[str, dict], events: list[dict]) -> tuple[list[dict], str, str]:
    """Shared campaign-runner review state for the broad published-time screen."""
    timing = []
    for services in catalogues.values():
        rows = (services.get("NASA_Exoplanet_Archive", {}).get("rows", [])
                + services.get("TESS_TOI", {}).get("rows", []))
        for event in events:
            timing.extend(event_ephemeris_screen(float(event["event_bjd"]), rows))
    if not events:
        return timing, "not_tested", "no repeat events to compare"
    if timing:
        names = ", ".join(sorted({m["name"] for m in timing}))
        return timing, "inconclusive", (
            f"{len(timing)} possible published-ephemeris overlap(s) within 1 d ({names}); "
            "inspect individual published mid-times/TTVs before candidate promotion; "
            "the screening tolerance does not prove identity")
    return timing, "inconclusive", (
        "no 1-d published-ephemeris overlap in answered catalogue rows; "
        "missing ephemerides and TTVs remain untested")
