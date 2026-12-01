"""Execute a multi-archive campaign with its own step registry and ledger namespace."""

from __future__ import annotations

from pathlib import Path

from ..campaign.runner import (
    RECORD_SCHEMA,
    SLUG,
    SPEC_SCHEMA,
    _fingerprint,
    _read_spec,
    _run,
    _validate_spec,
    write_record,
)
from ..campaign.runner import (
    Context as CampaignContext,
)
from ..campaign.runner import (
    _hash as _hash,
)
from ..config import WORKTREE
from ..ledger import Ledger
from .steps import STEPS

# These names also belong to the multi-archive runner interface.
__all__ = ["Context", "SpecError", "SPEC_SCHEMA", "SLUG", "RECORD_SCHEMA", "STEPS",
           "load_spec", "code_fingerprint", "run", "write_record"]


class SpecError(ValueError):
    pass


class Context(CampaignContext):
    multi = True


def load_spec(path: str | Path) -> dict:
    path = Path(path)
    return _validate_spec(path, _read_spec(path), STEPS, SpecError, multi=True)


def code_fingerprint() -> str:
    """Hash the shared runner as well as the multi-archive implementation."""
    pkg = Path(__file__).resolve().parent
    return _fingerprint(sorted(pkg.glob("*.py")) + sorted((pkg / "archives").glob("*.py"))
                        + [pkg.parent / "catalogue.py", pkg.parent / "priorart.py"]
                        + sorted((pkg.parent / "campaign").glob("*.py")) + [pkg.parent / "coordinates.py"])


def run(spec_path: str | Path, *, ledger: Ledger, root: Path = WORKTREE, force: bool = False,
        until: str | None = None, echo=print) -> dict:
    return _run_spec(load_spec(spec_path), ledger=ledger, root=root, force=force, until=until, echo=echo)


def _run_spec(spec: dict, *, ledger: Ledger, root: Path = WORKTREE, force: bool = False,
              until: str | None = None, echo=print) -> dict:
    ctx = Context(spec, ledger, root)
    return _run(ctx, STEPS, code_fingerprint(), write_record, force=force, until=until, echo=echo)
