"""What the workspace has installed is no part of a test of the core alone."""

from __future__ import annotations

from importlib import metadata
from typing import Any

import pytest

from kubed.core import modules


@pytest.fixture(autouse=True)
def only_its_own_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our other libraries list modules, which an app would load by itself. A test has
    those that it installs."""
    found = metadata.entry_points

    def entry_points(**asked: Any) -> Any:
        points = found(**asked)
        if asked.get("group") != modules.GROUP:
            return points
        ours = [e for e in points if e.dist and e.dist.name.startswith("kubed-")]
        return metadata.EntryPoints(e for e in points if e not in ours)

    monkeypatch.setattr(metadata, "entry_points", entry_points)
