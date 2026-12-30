"""What importing the module loads."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


def test_no_file_of_the_module_loads_mcp() -> None:
    """In a new interpreter, as another test may have imported them here."""
    code = """
import importlib, pkgutil, sys
import kubed.config
for each in pkgutil.walk_packages(kubed.config.__path__, "kubed.config."):
    if not each.name.startswith("kubed.config.tests"):
        importlib.import_module(each.name)
assert "kubed.config.loading.load" in sys.modules
print([
    name
    for name in sys.modules
    if name.split(".")[0] in ("fastmcp", "mcp") or name.startswith("kubed.mcp")
])
"""
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
