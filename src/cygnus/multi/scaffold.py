"""Per-target campaigns for known objects in a target queue, and drafts of their reports.

``new``    writes ``campaigns/<slug>.yaml`` for one queued target (a known-object test: fetch its
           SPOC light curves, calibrate the screen, check the catalogued transit is recovered,
           screen for further dips, cross-match catalogues).
``report`` drafts ``REPORT.md`` and ``SEARCH_LOG.md`` from the runner's saved outputs. Every number
           in them is copied from those outputs; nothing is inferred. The drafts say they are
           drafts until an agent or person reviews them and removes the marker.
``queue``  shows which queued targets have a campaign and how far each got, so several agents
           can split a queue without colliding.
"""

from __future__ import annotations

import math
from pathlib import Path

from ..campaign.scaffold import (
    CHECK_KNOWN,
    DRAFT_MARKER,
    EXO_TAP,
    TOI_POSITION_EPOCH,
    TOI_POSITION_NOTE,
    _draft_report,
    _f,
    _spec_for,
    _write_spec,
    claim_target,
    lookup_planet,
    pick_from_queue,
    position_epoch,
    print_queue,
    queue_status,
    read_queue,
    slug_for,
)
from ..campaign.scaffold import (
    target_from_row as _known_target_from_row,
)
from ..ledger import now_utc

__all__ = ["CHECK_KNOWN", "DRAFT_MARKER", "EXO_TAP", "TOI_POSITION_EPOCH", "TOI_POSITION_NOTE",
           "claim_target", "draft_report", "lookup_planet", "now_utc", "pick_from_queue", "position_epoch", "print_queue",
           "queue_status", "read_queue", "slug_for", "spec_for", "target_from_row", "write_spec"]


def _finite_float(value):
    if isinstance(value, bool):
        return None
    number = _f(value)
    return number if number is not None and math.isfinite(number) else None


def target_from_row(row: dict, source: str, *, allow_blind: bool = False) -> dict:
    """Normalise a target-queue row (``targets.build_queue`` columns)."""
    if allow_blind:
        from ..targets import _tic_id

        name = row.get("name")
        ra, dec = _finite_float(row.get("ra_deg")), _finite_float(row.get("dec_deg"))
        if not isinstance(name, str) or not name.strip() or ra is None or dec is None:
            raise ValueError("blind transit target needs a name and finite coordinates")
        if any(ord(ch) < 32 or ch in "\x7f\x85\u2028\u2029" for ch in name) or len(name.splitlines()) != 1:
            raise ValueError("blind transit target name must be on one line")
        if not (0 <= ra < 360 and -90 <= dec <= 90):
            raise ValueError("blind transit target coordinates are outside the sky coordinate ranges")
        return {"name": name, "ra_deg": ra, "dec_deg": dec, "tic": _tic_id(row.get("tic")),
                "t0_bjd": _finite_float(row.get("t0_bjd")), "position_source": row.get("position_source") or source,
                **{key: _finite_float(row.get(key)) for key in ("period_days", "depth_ppm", "duration_h", "tmag", "gmag")},
                **{key: row.get(key) for key in ("gaia_dr3_id", "kic", "epic", "epoch", "catalogue_query",
                                                 "catalogue_retrieved_utc", "catalogue_endpoint")}}
    return _known_target_from_row(row, source)


def spec_for(t: dict, *, parent: str | None, origin: str, seed: int, archives: str | None = None) -> str:
    """Build a known-object or blind transit spec with optional archive adapters."""
    return _spec_for(t, parent=parent, origin=origin, seed=seed, multi=True, archives=archives)


def write_spec(root: Path, t: dict, *, parent: str | None, origin: str, seed: int,
               archives: str | None = None) -> Path:
    return _write_spec(root, t, lambda: spec_for(t, parent=parent, origin=origin, seed=seed, archives=archives),
                       create_directory=True)


def draft_report(spec: dict, root: Path) -> list[Path]:
    return _draft_report(spec, root, multi=True)
