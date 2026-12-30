"""What importing kubed.telemetry loads."""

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


def test_importing_telemetry_loads_no_mcp_and_no_signal_package() -> None:
    _run(
        "import sys\n"
        "import kubed.telemetry, kubed.telemetry.otel, kubed.telemetry.source_links\n"
        "for name in kubed.telemetry.__all__:\n"
        "    getattr(kubed.telemetry, name)\n"
        "heavy = ('fastmcp', 'mcp', 'opentelemetry', 'pyroscope')\n"
        "bad = [m for m in sys.modules\n"
        "       if m.split('.')[0] in heavy or m.startswith('kubed.mcp')]\n"
        "assert not bad, bad"
    )


def test_no_file_of_the_module_loads_mcp() -> None:
    _run(
        "import importlib, pkgutil, sys\n"
        "import kubed.telemetry\n"
        "for each in pkgutil.walk_packages(kubed.telemetry.__path__, 'kubed.telemetry.'):\n"
        "    if not each.name.startswith('kubed.telemetry.tests'):\n"
        "        importlib.import_module(each.name)\n"
        "assert 'kubed.telemetry.otel.otel' in sys.modules\n"
        "bad = [m for m in sys.modules\n"
        "       if m.split('.')[0] in ('fastmcp', 'mcp') or m.startswith('kubed.mcp')]\n"
        "assert not bad, bad"
    )
