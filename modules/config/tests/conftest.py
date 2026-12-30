"""Fixtures shared by every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def no_config_from_the_runner(monkeypatch):
    """A load without ``environ=`` reads the process's ``CONFIG_FILE``, which a CI runner
    may have set: each test starts without it."""
    monkeypatch.delenv("CONFIG_FILE", raising=False)
