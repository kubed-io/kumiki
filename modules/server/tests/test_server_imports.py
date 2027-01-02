"""What importing and loading kubed.server costs."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "line",
    [
        "import kubed.server.task\nfrom kubed.server import *",
        "app.load('server'); app.run('idle')",
        "app.load('server'); app.run('--help')",
    ],
)
def test_it_loads_no_library(line):
    """In a new interpreter, as another test may have imported them here."""
    code = f"""
import sys
from kubed.core import App, command
@command
def idle(): ...
app = App("a", version="1", autoload=False, args=[])
before = set(sys.modules)
{line}
new = {{each.split(".")[0] for each in set(sys.modules) - before}}
assert not {{"uvicorn", "fastapi", "fastmcp", "mcp", "pydantic"}} & new, new
ours = [each for each in sys.modules if each.startswith("kubed.")]
assert {{each.split(".")[1] for each in ours}} <= {{"core", "config", "server"}}, ours
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
