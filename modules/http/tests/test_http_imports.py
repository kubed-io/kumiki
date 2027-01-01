"""What importing kubed.http loads."""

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


def test_no_file_of_the_library_loads_mcp() -> None:
    _run(
        "import importlib, pkgutil, sys\n"
        "import kubed.http\n"
        "for name in kubed.http.__all__:\n"
        "    getattr(kubed.http, name)\n"
        "for each in pkgutil.walk_packages(kubed.http.__path__, 'kubed.http.'):\n"
        "    if not each.name.startswith('kubed.http.tests'):\n"
        "        importlib.import_module(each.name)\n"
        "assert 'kubed.http.probes.probes' in sys.modules\n"
        "bad = [m for m in sys.modules\n"
        "       if m.split('.')[0] in ('fastmcp', 'mcp') or m.startswith('kubed.mcp')]\n"
        "assert not bad, bad"
    )


def test_the_answers_load_no_async_library() -> None:
    _run(
        "import sys\n"
        "from kubed.http import Readiness\n"
        "assert Readiness(status='ok').detail is None\n"
        "assert not {'anyio', 'starlette'} & set(sys.modules)"
    )
