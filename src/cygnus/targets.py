"""Target queue: a ranked list drawn from a declared pool, with the ranking rule and each target's
rationale recorded (AGENTS.md: "maintain a ranked target/lead queue and explain why each lead was
prioritized").

The ranking is a transparent heuristic, not a measurement. The default for single-transit pools is

    score = depth_ppm × sqrt(duration_h) × 10^(−0.2 (Tmag − 10))

i.e. deeper, longer transits on brighter stars (photon noise ∝ flux^−½) rank higher. Sector count
would be a natural extra factor, but the archive's TOI ``sectors`` column was empty for every row
when checked (2026-09-24), so it is not used.
"""

from __future__ import annotations

import csv
import io
import math
import re
import time
from collections.abc import Callable

from . import throttle
from .ledger import now_utc

EXO_TAP = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"
TOI_COLUMNS = ("toi", "tid", "tfopwg_disp", "ra", "dec", "st_tmag", "pl_trandep", "pl_trandurh", "pl_tranmid",
               "pl_orbper", "sectors", "toi_created", "rowupdate")
DEFAULT_FORMULA = "depth_ppm * sqrt(duration_h) * 10**(-0.2*(tmag-10))"


def _fetch(adql: str) -> list[dict]:
    import requests

    from .ingest.netio import _RETRY_STATUS, default_session, retry_delay

    data = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
    http = default_session()
    for attempt in range(1, 4):
        throttle.wait(EXO_TAP)
        try:
            response = http.post(EXO_TAP, data=data, headers={"User-Agent": "cygnus-targets/0.1"}, timeout=120)
        except requests.RequestException as exc:
            if attempt == 3:
                raise
            retry_after = exc.response.headers.get("Retry-After") if exc.response is not None else None
        else:
            if response.status_code not in _RETRY_STATUS or attempt == 3:
                response.raise_for_status()
                if response.text.lstrip().startswith("<"):
                    raise RuntimeError(f"TAP error: {response.text[:300]}")
                return list(csv.DictReader(io.StringIO(response.text)))
            retry_after = response.headers.get("Retry-After")
        time.sleep(retry_delay(attempt, retry_after))


def _f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def score_toi(row: dict) -> tuple[float | None, str]:
    depth, dur, tmag = _f(row.get("pl_trandep")), _f(row.get("pl_trandurh")), _f(row.get("st_tmag"))
    if None in (depth, dur, tmag):
        return None, "not ranked: depth, duration or Tmag missing in the TOI table"
    s = depth * math.sqrt(dur) * 10 ** (-0.2 * (tmag - 10))
    return s, f"depth {depth:.0f} ppm, duration {dur:.2f} h, Tmag {tmag:.2f} → score {s:.0f}"


def build_queue(params: dict, fetch=_fetch) -> dict:
    """``params``: ``source`` (only ``nasa_exoplanet_archive.toi``), ``where`` (ADQL condition),
    ``top`` (queue length)."""
    if params.get("source", "nasa_exoplanet_archive.toi") != "nasa_exoplanet_archive.toi":
        raise ValueError(f"unsupported pool source {params.get('source')!r}")
    where = params.get("where", "pl_orbper IS NULL AND tfopwg_disp IN ('PC','APC')")
    adql = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE {where}"
    rows = fetch(adql)
    ranked, unranked = [], []
    for r in rows:
        s, why = score_toi(r)
        entry = {"name": f"TOI-{r['toi']}", "tic": int(float(r["tid"])), "ra_deg": _f(r["ra"]), "dec_deg": _f(r["dec"]),
                 "tmag": _f(r["st_tmag"]), "depth_ppm": _f(r["pl_trandep"]), "duration_h": _f(r["pl_trandurh"]),
                 "t0_bjd": _f(r["pl_tranmid"]), "period_days": _f(r.get("pl_orbper")),
                 "disposition": r.get("tfopwg_disp") or "",
                 "toi_rowupdate": r.get("rowupdate"), "score": s, "rationale": why}
        (ranked if s is not None else unranked).append(entry)
    ranked.sort(key=lambda e: (-e["score"], e["name"]))
    for i, e in enumerate(ranked, 1):
        e["rank"] = i
    top = int(params.get("top", 20))
    return {"query": adql, "endpoint": EXO_TAP, "pool_size": len(rows), "unranked": [(e["name"], e["rationale"]) for e in unranked],
            "ranking": {"formula": DEFAULT_FORMULA, "note": "heuristic for ordering work, not a measurement"},
            "queue": ranked[:top]}


def _tic_id(value) -> int | None:
    match = re.fullmatch(r"([0-9]+)(?:\.0+)?", str(value).strip())
    try:
        return (int(match.group(1)) or None) if match else None
    except ValueError:
        return None


def bulk_fetcher(rows: list[dict]) -> Callable[[str], list[dict]]:
    """Serve exact TIC lookups from preloaded TOI rows."""
    by_tic = {}
    for row in rows:
        tid = _tic_id(row.get("tid"))
        if tid is not None:
            by_tic.setdefault(tid, []).append(row)

    def fetch(adql: str) -> list[dict]:
        m = re.search(r"\btid\s*=\s*(\d+)", adql)
        if not m:
            raise ValueError(f"bulk fetcher only covers single-TOI tid queries, got: {adql[:120]}")
        tid = int(m.group(1))
        return list(by_tic.get(tid, ()))
    return fetch


def bulk_refresh_rows(rows: list[dict], *, fetch=None, chunk_size: int = 100) -> Callable[[str], list[dict]]:
    """Fetch current TOI rows in bounded queries and retain each TIC's query receipt."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    tids = list(dict.fromkeys(tid for row in rows if (tid := _tic_id(row.get("tic"))) is not None))
    all_rows = []
    provenance = {}
    for start in range(0, len(tids), chunk_size):
        chunk = tids[start:start + chunk_size]
        adql = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE tid IN ({', '.join(map(str, chunk))})"
        all_rows.extend((fetch or _fetch)(adql))
        retrieved_utc = now_utc()
        provenance.update({tid: (adql, retrieved_utc) for tid in chunk})
    lookup = bulk_fetcher(all_rows)
    lookup._provenance = provenance
    return lookup


def refresh_queue_target(row: dict, fetch=None) -> dict:
    """Re-read the exact TOI/TIC at claim time; fail closed on missing or changed identity.

    Queue CSVs are prioritization snapshots, not current ephemerides. The live TOI
    period must reach the spec so periodic targets receive an ephemeris veto.
    The query, retrieval time and archive row-update date are carried forward.
    """
    name = str(row.get("name") or "")
    if not re.fullmatch(r"TOI-\d+\.\d+", name):
        raise ValueError(f"invalid queued TOI identifier: {name!r}")
    tic = _tic_id(row["tic"])
    if tic is None:
        raise ValueError(f"{name}: invalid TIC identifier")
    adql = f"SELECT {', '.join(TOI_COLUMNS)} FROM toi WHERE tid = {tic}"
    rows = (fetch or _fetch)(adql)
    catalogue_query, retrieved_utc = getattr(fetch, "_provenance", {}).get(tic) or (adql, now_utc())
    matches = [r for r in rows if f"TOI-{r.get('toi')}" == name
               and _tic_id(r.get("tid")) == tic]
    if len(matches) != 1:
        raise ValueError(f"{name} / TIC {tic}: expected exactly one current TOI row, got {len(matches)}")
    r = matches[0]
    epoch = _f(r.get("pl_tranmid"))
    if epoch is None:
        raise ValueError(f"{name}: current TOI row has no transit epoch")
    refreshed = dict(row)
    refreshed.update({
        "ra_deg": _f(r.get("ra")), "dec_deg": _f(r.get("dec")),
        "tmag": _f(r.get("st_tmag")), "depth_ppm": _f(r.get("pl_trandep")),
        "duration_h": _f(r.get("pl_trandurh")), "t0_bjd": epoch,
        "period_days": _f(r.get("pl_orbper")),
        "disposition": r.get("tfopwg_disp") or "",
        "toi_rowupdate": r.get("rowupdate") or "",
        "catalogue_query": catalogue_query, "catalogue_retrieved_utc": retrieved_utc,
    })
    return refreshed
