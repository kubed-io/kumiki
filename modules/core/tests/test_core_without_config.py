"""The core alone, in a process where neither ``kubed.config`` nor a library for YAML
can be imported."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

APP = """
import logging, sys
for name in ("kubed.config", "yaml"): sys.modules[name] = None
from typing import Annotated
from kubed.core import App, ConfigService, Field, SecretStr, Setting, command, setting
REGION = setting("region", default="north")
@setting("server")
class Server:
    port: int = setting(default=8000, ge=1)
    token: SecretStr = setting(default="s3cret-token")
@command
def show(region: REGION, server: Server, its: Setting[str], config: ConfigService,
         to: Annotated[int, Field(arg="-n --to", doc="Where to.")] = 1):
    '''Shows it.'''
    logging.getLogger("x").info("it is %s", server.token.get_secret_value())
    print(region, server.port, server.token, its, its.source, to, config["server.port"])
setting("its", default="code")
app = App("alone", version="1", autoload=False, args=[])
sys.exit(app.run(*sys.argv[1:]))
"""


def _run(*words: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-c", APP, *words]
    return subprocess.run(
        command, capture_output=True, text=True, env={"REGION": "env", "PATH": ""}
    )


def test_it_runs_a_command_with_the_coded_defaults():
    done = _run("show", "-n", "3")
    assert done.stdout == "north 8000 ********** code its default 3 8000\n", done.stderr
    assert done.stderr.endswith("INFO x: it is ***\n")


def test_its_help_says_what_a_command_takes_and_no_setting():
    done = _run("show", "--help")
    assert done.stdout == (
        "usage: alone show [flags]\n\nShows it.\n\n"
        "flags:\n  -n, --to NUMBER  Where to. [default 1]\n"
    ), done.stderr
    assert "--region" not in _run("--help").stdout
    wrong = _run("show", "--region", "x")
    assert "show doesn't take --region" in wrong.stderr
