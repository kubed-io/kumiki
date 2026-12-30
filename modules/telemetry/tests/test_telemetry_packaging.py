"""How the module is packaged: its version, its namespace, and every folder in the wheel."""

from __future__ import annotations

import tomllib
from importlib.metadata import version
from pathlib import Path

import kubed
import kubed.telemetry

MODULE = Path(__file__).parents[1]


def test_kubed_is_a_namespace():
    assert getattr(kubed, "__file__", None) is None


def test_version_is_the_distributions():
    assert kubed.telemetry.__version__ == version("kubed-telemetry")


def test_every_folder_of_code_is_packaged():
    """setuptools takes the list literally: a folder left out is missing from the wheel."""
    tool = tomllib.loads((MODULE / "pyproject.toml").read_text())["tool"]
    folders = {
        ".".join(("kubed.telemetry", *init.parent.relative_to(MODULE).parts))
        for init in MODULE.rglob("__init__.py")
        if not {"tests", "build"} & set(init.relative_to(MODULE).parts)
    }
    assert set(tool["setuptools"]["packages"]) == folders
