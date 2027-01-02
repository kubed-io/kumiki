"""Standard input is MCP's where that speaks on it, and no setting reads it by a dash."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

MAIN = """
from kubed.core import App, file, setting
from kubed.core.errors import Misconfigured
from kubed.mcp.serving.wire import Wire
setting("body", dict, default={}, read=file)
app = App("a", args=["--body", "-"], autoload=False)
app.load("config")
"""


@pytest.mark.parametrize(
    ("code", "said"),
    [
        ("Wire()\napp.config.body", "body (arg --body): a dash is standard input, and"),
        ("app.config.body\nWire()", "MCP speaks on standard input, and the setting"),
        ("Wire().give_back()\nprint(app.config.body)", "{'a': 1}"),
    ],
)
def test_a_dash_and_mcp(code: str, said: str) -> None:
    done = subprocess.run(
        [sys.executable, "-c", MAIN + code],
        input="a: 1",
        capture_output=True,
        text=True,
    )
    assert said in done.stdout + done.stderr
