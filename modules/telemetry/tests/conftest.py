"""Fixtures shared by every test of the module."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def quiet_signals(no_gc_pause_logs, no_probe):
    """No GC pause warning and no Pyroscope probe: see ``telemetry_fixtures``."""
