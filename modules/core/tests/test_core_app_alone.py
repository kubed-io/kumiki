"""An app that answers on a port with nothing but the core: a class of its own whose
methods are commands, each started in a phase of its main function."""

from __future__ import annotations

import signal
import socket
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

SOURCE = """
import asyncio, sys
from kubed.core import App, Run, command, hook, service

def say(*what): print(*what, flush=True)

@service
class Site:
    def __init__(self): self.busy = set()

    @command
    async def setup(self): self.greeting = b"hello"

    @command
    async def connect(self):
        self.listens = await asyncio.start_server(self.answer, "127.0.0.1", 0)
        say("port", self.listens.sockets[0].getsockname()[1])

    @command
    async def serve(self, run: Run):
        await run.hold(asyncio.Event().wait)  # until a signal

    @hook("command:serve:after")
    async def shutdown(self):
        self.listens.close()
        await asyncio.wait(self.busy)
        say("closed")

    async def answer(self, reader, writer):
        self.busy.add(asyncio.current_task())
        await reader.readline()
        say("asked")
        await asyncio.sleep(0.3)
        writer.write(self.greeting)
        await writer.drain()
        writer.close()

app = App("acme", version="1", args=[])
for phase in ("setup", "connect", "serve"): code = app.run(phase)
sys.exit(code)
"""


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_phases_of_its_own_and_an_answer_that_is_finished(tmp_path, number):
    (tmp_path / "acme.py").write_text(SOURCE)
    with subprocess.Popen(
        [sys.executable, "acme.py"], cwd=tmp_path, stdout=-1, stderr=-1, text=True
    ) as process:
        port = int(process.stdout.readline().split()[1])
        with socket.create_connection(("127.0.0.1", port)) as asks:
            asks.sendall(b"?\n")
            assert process.stdout.readline() == "asked\n"
            process.send_signal(number)
            assert asks.recv(100) == b"hello"
        said, err = process.communicate(timeout=10)
    assert (said, process.returncode) == ("closed\n", 0)
    assert err == ""
    with socket.socket() as again:  # the port is free
        again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        again.bind(("127.0.0.1", port))


def test_nothing_of_a_server_is_loaded(tmp_path):
    source = SOURCE.replace("sys.exit(code)", "")
    source = source.replace('("setup", "connect", "serve")', '("setup", "--help")')
    source += "\nassert not [m for m in sys.modules if m.startswith('kubed.server')]"
    (tmp_path / "acme.py").write_text(
        source.replace("args=[]", "args=[], autoload=False")
    )
    line = [sys.executable, "acme.py"]
    done = subprocess.run(line, cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    for name in ("start", "stop"):
        assert f"  {name} " not in done.stdout


FORGETS = """
import asyncio, sys
from kubed.core import App, Background, KubedError, Unavailable, command, worker

@worker
async def poll(): await asyncio.Event().wait()
@command
async def begin(): Background(dig, "tunnel", "north", stop="`close`")
async def dig(): await asyncio.sleep(0.02); {how}
@command
async def work(): await asyncio.sleep(0.05)
app = App("acme", version="1", autoload=False, args=[])
app.run("begin")
"""


def test_what_a_module_has_going_is_named_when_it_was_forgotten(tmp_path):
    source = FORGETS.format(how="await asyncio.Event().wait()")
    (tmp_path / "acme.py").write_text(source + 'app.run("work")')
    line = [sys.executable, "acme.py"]
    done = subprocess.run(line, cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 1
    assert "acme has ended, and the tunnel north still runs" in done.stderr
    assert "the app's own code: `close`" in done.stderr
    assert 'Background(dig, "tunnel"' in done.stderr.partition("started here:")[2]


def test_what_it_dies_of_comes_out_of_the_command_that_runs(tmp_path):
    source = FORGETS.format(how="raise Unavailable('it fell in')")
    main = """
try: app.run("work")
except KubedError as error: print(app.report(error), app.run("work"))
"""
    (tmp_path / "acme.py").write_text(source + main)
    line = [sys.executable, "acme.py"]
    done = subprocess.run(line, cwd=tmp_path, capture_output=True, text=True)
    assert (done.stdout, done.returncode) == ("1 0\n", 0)
    assert "the tunnel north has ended with an error. It was started in" in done.stderr
