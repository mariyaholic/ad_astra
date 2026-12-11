"""Pytest bootstrap: make ``src`` importable without installing the package."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


@pytest.fixture
def tmp_scratch(monkeypatch, tmp_path):
    """Scratch root redirected into the test tree (created up front)."""
    d = tmp_path / "scratch"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(d))
    return d


@pytest.fixture
def ledger_factory(monkeypatch, tmp_path):
    """Ledger factory pointed at a per-test sqlite file."""
    from cygnus.ledger import Ledger

    created: list[Ledger] = []

    def _make() -> Ledger:
        led = Ledger(tmp_path / "ledger.sqlite")
        created.append(led)
        return led

    yield _make
    for led in created:
        led.close()


@pytest.fixture(autouse=True)
def _closed_gaia_datalink_breaker(monkeypatch):
    """The DR4 DataLink breaker is process state; each test starts with it closed and the bulk route offline."""
    from cygnus import triage_gaia_dr4

    def offline(source):
        raise OSError("bulk route is offline in tests")

    monkeypatch.setattr(triage_gaia_dr4, "_bulk_loader", offline)
    triage_gaia_dr4.reset_breaker()
    yield
    triage_gaia_dr4.reset_breaker()


@pytest.fixture(autouse=True)
def _offline_moving_object_lookup(monkeypatch):
    """The triage SkyBoT lookup is a live service; tests that need it pass their own ``lookup``."""
    from cygnus import triage_background

    def offline(*args, **kwargs):
        raise OSError("SkyBoT is offline in tests")

    monkeypatch.setattr(triage_background, "skybot_lookup", offline)
