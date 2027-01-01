"""An app's own ``serve`` around a real HTTP server, stopped while it answers."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading

import httpx2
import pytest

pytestmark = pytest.mark.unit

SOURCE = """
import asyncio, sys
from kubed.core import App, Server, command, commands
from kubed.http import api

@api.get("/slow")
async def slow():
    print("asked", flush=True)
    await asyncio.sleep(0.8)
    return "done"

@commands("")
class Flow:
    def __init__(self, server: Server):
        self.server = server
    @command
    async def alone(self):
        await self.server.serve()
        print("after", flush=True)
@command
async def needs_it(server: Server):
    await server.serve()
    print("after", flush=True)

if __name__ == "__main__":
    sys.exit(App("acme", version="1", stop_within=10).run(sys.argv[1]))
"""


@pytest.fixture
def stopped(tmp_path):
    """Runs a command, stops it while it answers, and gives the answer's status, what
    was said and the exit code."""

    def run(name: str, graceful: str) -> tuple[int, str, int]:
        (tmp_path / "acme.py").write_text(SOURCE)
        answers, said = [], []
        with subprocess.Popen(
            [sys.executable, "acme.py", name],
            cwd=tmp_path,
            env={**os.environ, "PORT": "0", "GRACEFUL_TIMEOUT": graceful},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as process:
            for line in process.stdout:
                said.append(line)
                if "listening on" in line:
                    url = f"{line.split()[-1]}/slow"
                    asks = threading.Thread(
                        target=lambda url=url: answers.append(httpx2.get(url))
                    )
                    asks.start()
                if line == "asked\n":
                    process.send_signal(signal.SIGTERM)
            asks.join(10)
        return answers[0].status_code, "".join(said), process.returncode

    return run


@pytest.mark.parametrize("name", ["serve", "needs-it", "alone"])
def test_what_is_being_answered_is_finished(stopped, name):
    status, said, code = stopped(name, "5")
    assert (status, code) == (200, 0)
    assert ("after\n" in said) == (name != "serve")
    assert "stopping HttpServer: on SIGTERM" in said
    assert "stopped HttpServer" in said


@pytest.mark.parametrize("name", ["needs-it", "alone"])
def test_what_takes_longer_than_there_is_is_cut_off(stopped, name):
    status, said, code = stopped(name, "0.1")
    assert (status, code) == (503, 0)
    assert "GET /slow was cut off" in said
    assert "after\n" in said
