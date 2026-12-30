"""What importing kubed.server loads."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


def _run(code: str) -> None:
    """``code`` in a new interpreter, as another test may have imported them here."""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr


def test_no_file_of_the_module_loads_mcp() -> None:
    _run(
        "import importlib, pkgutil, sys\n"
        "import kubed.server\n"
        "for name in kubed.server.__all__:\n"
        "    getattr(kubed.server, name)\n"
        "for each in pkgutil.walk_packages(kubed.server.__path__, 'kubed.server.'):\n"
        "    if not each.name.startswith('kubed.server.tests'):\n"
        "        importlib.import_module(each.name)\n"
        "assert 'kubed.server.stop.stop' in sys.modules\n"
        "bad = [m for m in sys.modules\n"
        "       if m.split('.')[0] in ('fastmcp', 'mcp') or m.startswith('kubed.mcp')]\n"
        "assert not bad, bad"
    )


def test_the_settings_load_no_uvicorn() -> None:
    _run(
        "import sys\n"
        "from kubed.server import ServerSettings\n"
        "assert (ServerSettings().host, ServerSettings().port) == ('127.0.0.1', 8000)\n"
        "assert 'uvicorn' not in sys.modules"
    )
