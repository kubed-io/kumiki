"""What the workspace has installed is no part of a test of the core alone."""

from __future__ import annotations

from importlib import metadata
from typing import Any

import pytest

from kubed.core import plugins


@pytest.fixture(autouse=True)
def only_its_own_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our other modules list plugins, which an app would load by itself. A test has
    those that it installs."""
    found = metadata.entry_points

    def entry_points(**asked: Any) -> Any:
        points = found(**asked)
        if asked.get("group") != plugins.GROUP:
            return points
        ours = [e for e in points if e.dist and e.dist.name.startswith("kubed-")]
        return metadata.EntryPoints(e for e in points if e not in ours)

    monkeypatch.setattr(metadata, "entry_points", entry_points)
