"""Rank-based weekly T2-to-T3 promotion (draft, opt-in).

The strict triage gate (``t2_triage._triage_target``) promotes a target only
when all nine promotion gates in ``triage_gates.GATES`` pass. Across 138 held
targets that rule produced zero T3 targets (docs/T2_TRIAGE_V3.md). This module
adds a second route that runs after triage, once per ISO week:

1. Every held T2 triage result whose best positive-depth event, or a
   multi-epoch stack of its open events, reaches the discovery S/N floor
   (``triage_gates.BUCKET_MIN_SNR``) is eligible.
2. Eligible targets are ranked by passed strict gates, then by fewer failed
   checks, then by the ranking S/N.
3. The top ``quota`` targets not promoted in an earlier week move to T3 with
   disposition ``promoted_t3_weekly``.

Failed and inconclusive checks do not veto the weekly route. They are written
to each promoted target as notes, with their source, and they lower its rank.
Closures (known signals, artifacts, detection floor) stay closed: a closed
target is not held at T2 and never enters the ranking.

The weekly route never raises evidence. A weekly T3 target stays an
Unverified lead, and ``campaign.tiers.decide`` refuses T4 for it until every
strict gate passes and every failed note is resolved.
"""

from __future__ import annotations

import datetime as dt
import math

from . import triage_gates

SCHEMA = "cygnus.t3_weekly_promotion/1"
ROUTE = "weekly_rank"
DISPOSITION = "promoted_t3_weekly"
EVIDENCE = "Unverified lead"
DEFAULT_QUOTA = 3
# A held target with at most this many unmet strict gates counts as a near miss.
NEAR_MISS_MAX_UNMET = 2
# Depth-consistency test for a stack: chi-square p-value floor across the stacked events.
STACK_MIN_P = 0.01
# Longest over shortest stacked event duration.
STACK_MAX_DURATION_RATIO = 2.0


def _finite(value):
    return triage_gates._finite(value)


def iso_week(when: dt.datetime | dt.date | None = None) -> str:
    """``YYYY-Www`` for ``when`` (UTC today by default)."""
    when = when or dt.datetime.now(dt.timezone.utc)
    year, week, _ = when.isocalendar()
    return f"{year}-W{week:02d}"


def target_key(doc: dict) -> str:
    target = (doc or {}).get("target") or {}
    return f"tic:{target['tic']}" if target.get("tic") else f"slug:{target.get('slug')}"


def _chi2_sf(x: float, k: int) -> float:
    """Chi-square survival function for integer ``k`` degrees of freedom."""
    if k <= 0:
        return 1.0
    if x <= 0:
        return 1.0
    if k % 2 == 0:
        term = total = math.exp(-x / 2)
        for i in range(1, k // 2):
            term *= (x / 2) / i
            total += term
        return min(1.0, total)
    total = math.erfc(math.sqrt(x / 2))
    term = math.sqrt(2 * x / math.pi) * math.exp(-x / 2)
    for i in range(1, (k + 1) // 2):
        total += term
        term *= x / (2 * i + 1)
    return min(1.0, total)


def stack_events(events) -> dict:
    """Inverse-variance stack of every open positive-depth event at a distinct epoch.

    All open events enter; the stack never picks a favourable subset, so its
    S/N carries no extra selection beyond the triage event census. The stack
    is refused when fewer than two distinct epochs remain, when durations
    differ by more than ``STACK_MAX_DURATION_RATIO``, or when the depths are
    inconsistent (chi-square p below ``STACK_MIN_P``). The stack tests depth
    consistency across epochs; it does not phase-fold on a period and does not
    establish one.
    """
    rows = []
    for ev in events or []:
        if not isinstance(ev, dict) or ev.get("closure"):
            continue
        depth, err, mid = (_finite(ev.get(k)) for k in ("depth_ppm", "depth_err_ppm", "mid_bjd"))
        if depth is None or depth <= 0 or not err or err <= 0 or mid is None:
            continue
        rows.append({"label": ev.get("label"), "product": ev.get("product"), "mid_bjd": mid,
                     "duration_h": _finite(ev.get("duration_h")), "depth_ppm": depth, "depth_err_ppm": err,
                     "localization": ev.get("localization")})
    rows.sort(key=lambda r: r["mid_bjd"])
    distinct = []
    for row in rows:
        width = max((row["duration_h"] or 0), (distinct[-1]["duration_h"] or 0) if distinct else 0) / 24
        if distinct and abs(row["mid_bjd"] - distinct[-1]["mid_bjd"]) <= width:
            # The same transit seen twice (two products of one sector): keep the tighter measurement.
            if row["depth_err_ppm"] < distinct[-1]["depth_err_ppm"]:
                distinct[-1] = row
            continue
        distinct.append(row)
    receipt = {"method": "inverse-variance depth stack over distinct epochs (not phase-folded)",
               "events": distinct, "state": "refused"}
    if len(distinct) < 2:
        receipt["note"] = f"{len(distinct)} distinct open epoch(s); a stack needs two or more."
        return receipt
    durations = [r["duration_h"] for r in distinct if r["duration_h"]]
    if durations and max(durations) / min(durations) > STACK_MAX_DURATION_RATIO:
        receipt["note"] = (f"durations span {min(durations):.2f}-{max(durations):.2f} h, more than a factor "
                           f"{STACK_MAX_DURATION_RATIO:g} apart.")
        return receipt
    weights = [1 / r["depth_err_ppm"] ** 2 for r in distinct]
    mean = sum(w * r["depth_ppm"] for w, r in zip(weights, distinct)) / sum(weights)
    err = 1 / math.sqrt(sum(weights))
    chi2 = sum(w * (r["depth_ppm"] - mean) ** 2 for w, r in zip(weights, distinct))
    dof = len(distinct) - 1
    p = _chi2_sf(chi2, dof)
    receipt.update(n_epochs=len(distinct), depth_ppm=mean, depth_err_ppm=err, snr=mean / err,
                   chi2=chi2, dof=dof, p_consistent=p)
    if p < STACK_MIN_P:
        receipt["note"] = f"depths inconsistent across epochs (chi2 {chi2:.2f} on {dof} dof, p {p:.3g})."
        return receipt
    off_target = [r["label"] for r in distinct if r["localization"] == "failed"]
    receipt["state"] = "stacked"
    receipt["note"] = (f"{len(distinct)} epochs stack to {mean:,.0f} +/- {err:,.0f} ppm (S/N {mean / err:.2f}); "
                       f"chi2 {chi2:.2f} on {dof} dof. The stack does not test a period or localize the source.")
    if off_target:
        receipt["note"] += f" Events with failed localization are included: {', '.join(map(str, off_target))}."
    return receipt


def _notes(doc: dict) -> list[dict]:
    """Failed and inconclusive checks recorded against a target, each with its source."""
    diagnostics = doc.get("diagnostics") or {}
    event = ((doc.get("discovery") or {}).get("best_event")) or {}
    notes = []
    for gate in diagnostics.get("unmet_promotion_gates") or []:
        conflict = (diagnostics.get("gate_conflicts") or {}).get(gate)
        notes.append({"check": gate, "state": "failed" if conflict else "unmet", "source": "strict T3 gate",
                      "note": conflict or "not passed (missing, inconclusive or failed)"})
    for key, state in (event.get("checks") or {}).items():
        if state in ("failed", "inconclusive"):
            notes.append({"check": f"discovery {key}", "state": state, "source": "discovery event check"})
    loc = (doc.get("target") or {}).get("loc")
    if loc in ("failed", "inconclusive"):
        notes.append({"check": "discovery localization", "state": loc, "source": "triage localization"})
    for key, note in (diagnostics.get("gate_conflicts") or {}).items():
        if key.startswith("check:"):
            notes.append({"check": key[6:], "state": "failed", "source": "triage re-measurement", "note": note})
    return notes


def assess(doc: dict) -> dict | None:
    """Ranking row for one ``cygnus.t2_triage_target/1`` document, or ``None`` when ineligible.

    Eligible: tier T2, a strict-gate diagnostic and a ranking S/N at or above
    the discovery floor from the best event or, for a near miss, the stack.
    """
    target = (doc or {}).get("target") or {}
    diagnostics = (doc or {}).get("diagnostics") or {}
    unmet = diagnostics.get("unmet_promotion_gates")
    if target.get("tier") != "T2" or not isinstance(unmet, list):
        return None
    discovery = doc.get("discovery") or {}
    best = discovery.get("best_event") or {}
    best_snr = _finite(best.get("snr"))
    if best_snr is None:
        depth, err = _finite(best.get("depth_ppm")), _finite(best.get("depth_err_ppm"))
        best_snr = depth / err if depth is not None and err else None
    near_miss = len(unmet) <= NEAR_MISS_MAX_UNMET or (best_snr or 0) < triage_gates.BUCKET_MIN_SNR
    stack = stack_events(discovery.get("events")) if near_miss else None
    stacked_snr = stack.get("snr") if stack and stack["state"] == "stacked" else None
    if (_finite(best.get("depth_ppm")) or 0) <= 0:
        best_snr = None
    candidates = [s for s in (best_snr, stacked_snr) if s is not None]
    rank_snr = max(candidates) if candidates else None
    notes = _notes(doc)
    row = {"key": target_key(doc), "name": target.get("name"), "tic": target.get("tic"),
           "slug": target.get("slug"), "batch": target.get("batch"),
           "passed_gates": len(triage_gates.GATES) - len(unmet), "unmet_gates": list(unmet),
           "failed_notes": sum(n["state"] == "failed" for n in notes), "notes": notes,
           "best_snr": best_snr, "near_miss": near_miss, "stack": stack, "rank_snr": rank_snr,
           "rank_source": "stack" if stacked_snr is not None and rank_snr == stacked_snr else "best_event",
           "strict_gates_passed": not unmet}
    if rank_snr is None or rank_snr < triage_gates.BUCKET_MIN_SNR:
        row["ineligible"] = f"ranking S/N {rank_snr if rank_snr is not None else 'missing'} below floor"
    return row


def rank_key(row: dict):
    return (-row["passed_gates"], row["failed_notes"], -(row["rank_snr"] or 0), str(row["name"]))


def weekly_promotion(results, *, week: str, quota: int = DEFAULT_QUOTA, prior_receipts=(), utc: str) -> dict:
    """Rank held T2 results and promote the top ``quota`` for ``week``.

    ``prior_receipts`` are earlier ``cygnus.t3_weekly_promotion/1`` documents.
    A week that already has a receipt is refused so one week cannot promote
    twice; targets promoted in an earlier week are skipped.
    """
    if quota < 0:
        raise ValueError("quota must be nonnegative")
    promoted_before, weeks = set(), set()
    for receipt in prior_receipts or ():
        if (receipt or {}).get("schema") != SCHEMA:
            continue
        weeks.add(receipt.get("week"))
        promoted_before.update(row["key"] for row in receipt.get("promoted", []))
    if week in weeks:
        raise ValueError(f"week {week} already has a weekly promotion receipt")
    latest = {}
    for doc in results:
        if (doc or {}).get("schema") not in (None, "cygnus.t2_triage_target/1"):
            continue
        key = target_key(doc)
        finished = ((doc.get("transitions") or [{}])[-1] or {}).get("utc") or ""
        if key not in latest or finished >= latest[key][0]:
            latest[key] = (finished, doc)
    rows = [row for row in (assess(doc) for _, doc in latest.values()) if row is not None]
    eligible = sorted((r for r in rows if "ineligible" not in r and r["key"] not in promoted_before), key=rank_key)
    promoted = []
    for position, row in enumerate(eligible[:quota], 1):
        promoted.append({**row, "rank": position, "tier": "T3", "disposition": DISPOSITION,
                         "evidence": EVIDENCE, "route": ROUTE, "week": week})
    return {
        "schema": SCHEMA, "week": week, "generated_utc": utc, "quota": quota, "route": ROUTE,
        "policy": {
            "eligibility": f"held T2 with ranking S/N >= {triage_gates.BUCKET_MIN_SNR:g} (best event or stack)",
            "rank": "passed strict gates desc, failed notes asc, ranking S/N desc, name",
            "failed_checks": "recorded as notes; they lower rank and do not veto",
            "near_miss": f"unmet strict gates <= {NEAR_MISS_MAX_UNMET} or best event S/N below the floor",
            "stack": f"inverse-variance over distinct open epochs; depth chi-square p >= {STACK_MIN_P}",
            "evidence": f"unchanged; every weekly T3 target stays an {EVIDENCE}",
            "t4": "strict: campaign.tiers.decide requires every strict gate passed and no failed note",
        },
        "screened": len(rows), "eligible": len(eligible), "skipped_already_promoted":
            sum(r["key"] in promoted_before for r in rows),
        "promoted": promoted,
        "ranked": [{k: r[k] for k in ("key", "name", "passed_gates", "failed_notes", "rank_snr", "rank_source")}
                   for r in eligible],
        "ineligible": [{"key": r["key"], "name": r["name"], "reason": r["ineligible"]}
                       for r in rows if "ineligible" in r],
    }


def apply_to_ledger(ledger: dict, receipt: dict) -> list[str]:
    """Move each promoted ledger entry to T3, keeping its previous state in ``history``.

    Returns the keys changed. Entries that are no longer held at T2 are left alone.
    """
    changed = []
    targets = ledger.setdefault("targets", {})
    for row in receipt.get("promoted", []):
        entry = targets.get(row["key"])
        if not entry or (entry.get("target") or {}).get("tier") != "T2":
            continue
        previous = {k: v for k, v in entry.items() if k != "history"}
        target = dict(entry["target"])
        transition = {"batch": f"t2-triage-weekly-{receipt['week']}-b1", "from_tier": "T2", "to_tier": "T3",
                      "disposition": DISPOSITION, "utc": receipt["generated_utc"]}
        target.update(tier="T3", disposition=DISPOSITION, prior_tier="T2",
                      transitions=[*(target.get("transitions") or []), transition])
        entry.update(target=target, history=[*entry.get("history", []), previous],
                     promotion={"route": ROUTE, "week": receipt["week"], "rank": row["rank"],
                                "evidence": EVIDENCE, "strict_gates_passed": row["strict_gates_passed"],
                                "unmet_gates": row["unmet_gates"], "notes": row["notes"],
                                "stack": row["stack"]})
        changed.append(row["key"])
    return changed
