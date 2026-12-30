"""What importing the module loads."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


def _loaded(code: str, names: tuple[str, ...]) -> str:
    """The modules of ``names`` that ``code`` loads in a new interpreter, as another test
    may have imported them here."""
    code += f"""
print([
    name
    for name in sys.modules
    if name.split(".")[0] in {names!r} or name.startswith("kubed.mcp")
])
"""
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_no_file_of_the_module_loads_mcp() -> None:
    code = """
import importlib, pkgutil, sys
import kubed.store
for each in pkgutil.walk_packages(kubed.store.__path__, "kubed.store."):
    if not each.name.startswith("kubed.store.tests"):
        importlib.import_module(each.name)
for name in kubed.store.__all__:
    getattr(kubed.store, name)
assert "kubed.store.inbox.inbox" in sys.modules
"""
    assert _loaded(code, ("fastmcp", "mcp")) == "[]"


def test_no_name_loads_an_engines_library() -> None:  # FAC-11
    code = """
import sys
from kubed.store import *
StoreSettings(engine="redis")
"""
    assert _loaded(code, ("anyio", "redis", "burner_redis")) == "[]"
