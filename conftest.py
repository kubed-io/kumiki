"""Collect a module's folder as a plain directory.

A module's folder is also its package. pytest would import its __init__.py a
second time, under the folder's name, with modules/ on sys.path, where modules/mcp
hides the SDK.
"""

import sys
from pathlib import Path

import pytest

# The fixtures that several test files share: core's, and those of telemetry and mcp.
pytest_plugins = ["telemetry_fixtures", "written_files", "app_ends"]


def pytest_collect_directory(path: Path, parent: pytest.Collector) -> pytest.Dir | None:
    if (path / "pyproject.toml").is_file():
        return pytest.Dir.from_parent(parent, path=path)
    return None


@pytest.fixture(autouse=True)
def no_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    """An app takes the arguments of its process, and those of a test are pytest's."""
    monkeypatch.setattr(sys, "argv", sys.argv[:1])
