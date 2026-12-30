"""What importing kubed.core loads."""

from __future__ import annotations

import subprocess
import sys


def _run(code: str) -> None:
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr


def test_importing_core_loads_no_mcp_library() -> None:
    _run(
        "import sys\n"
        "import kubed.core\n"
        "for name in kubed.core.__all__:\n"
        "    getattr(kubed.core, name)\n"
        "bad = [m for m in ('fastmcp', 'mcp', 'kubed.mcp') if m in sys.modules]\n"
        "assert not bad, bad"
    )


def test_importing_the_extension_points_loads_no_dependency() -> None:
    _run(
        "import sys\n"
        "from kubed.core import Group, Implementations\n"
        "bad = [m for m in ('anyio', 'pydantic') if m in sys.modules]\n"
        "assert not bad, bad"
    )
