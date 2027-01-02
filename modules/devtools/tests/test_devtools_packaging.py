"""How the module is packaged: its version, its namespace, and every folder in the wheel."""

from __future__ import annotations

import tomllib
from importlib.metadata import entry_points, requires, version
from pathlib import Path

from packaging.requirements import Requirement

import kubed
import kubed.devtools

MODULE = Path(__file__).parents[1]


def test_kubed_is_a_namespace():
    assert getattr(kubed, "__file__", None) is None


def test_version_is_the_distributions():
    assert kubed.devtools.__version__ == version("kubed-devtools")


def test_every_folder_of_code_is_packaged():
    """setuptools takes the list literally: a folder left out is missing from the wheel."""
    tool = tomllib.loads((MODULE / "pyproject.toml").read_text())["tool"]
    folders = {
        ".".join(("kubed.devtools", *init.parent.relative_to(MODULE).parts))
        for init in MODULE.rglob("__init__.py")
        if not {"tests", "build"} & set(init.relative_to(MODULE).parts)
    }
    assert set(tool["setuptools"]["packages"]) == folders


def test_what_it_needs_brings_no_module_into_an_app():
    """An app loads what is installed beside it, and these are beside every app that is
    tested with them. What the server needs is the extra ``mcp``."""
    needed, seen = ["kubed-devtools"], set()
    while needed:
        name = needed.pop()
        seen.add(name)
        for each in map(Requirement, requires(name) or ()):
            if each.marker is None or each.marker.evaluate({"extra": ""}):
                needed += {each.name} - seen
    brings = {each.dist.name for each in entry_points(group="modules.kubed.io")}
    assert "kubed-core" in seen
    assert "kubed-mcp" in brings
    assert not brings & seen
