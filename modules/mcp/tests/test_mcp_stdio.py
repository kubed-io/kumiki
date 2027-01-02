"""An app on the core as a client starts it: a real process, asked on standard input."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

pytestmark = pytest.mark.unit

HEAD = """
import asyncio, os, subprocess, sys
from typing import Annotated
from kubed import mcp
from kubed.core import *
from kubed.core import App, KubedError
from kubed.server import Server, ServerModule
class Db: ...
@provide
async def db() -> Db:
    print("opened", flush=True)
    return Db()
@mcp.tool
async def slow(seconds: float, db: Db) -> str:
    await asyncio.sleep(seconds)
    return "done"
"""
MAIN = """
if __name__ == "__main__":
    app = App("acme", version="1.2.3")
    try:
        sys.exit(app.run(*sys.argv[1:]))
    except KubedError as error:
        sys.exit(app.report(error))
"""
STDIO = ("serve", "--transport", "stdio", "--graceful-timeout", "1.5")
MODERN = {
    "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "x", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
}


class Process:
    def __init__(self, file, *words):
        self.process = subprocess.Popen(
            [sys.executable, str(file), *words],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def send(self, method, number=None, **params):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if number is not None:
            message["id"] = number
        self.process.stdin.write(json.dumps(message) + "\n")

    def read(self):
        return json.loads(self.process.stdout.readline())

    def greet(self):
        about = {"name": "x", "version": "1"}
        its = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": about}
        self.send("initialize", 1, **its)
        said = self.read()["result"]
        self.send("notifications/initialized")
        return said

    def call(self, number, name="slow", **arguments):
        self.send("tools/call", number, name=name, arguments=arguments)

    def end(self, number=None):
        """The exit code, every answer, what was logged, and the seconds it took."""
        at = time.monotonic()
        if number is not None:
            self.process.send_signal(number)
        out, err = self.process.communicate(timeout=20)
        answers = {each.get("id"): each for each in map(json.loads, out.splitlines())}
        return self.process.returncode, answers, err, time.monotonic() - at


@pytest.fixture
def start(tmp_path):
    started = []

    def run(source="", *words, head=HEAD, main=MAIN):
        file = tmp_path / "main.py"
        file.write_text(head + textwrap.dedent(source) + main)
        started.append(Process(file, *(words or STDIO)))
        return started[-1]

    yield run
    for each in started:
        each.process.kill()
        each.process.__exit__(None, None, None)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_a_call_under_way_is_answered_when_it_stops(start, number):
    client = start()
    assert client.greet()["serverInfo"] == {"name": "acme", "version": "1.2.3"}
    client.call(2, seconds=0.8)
    client.send("ping", 3)
    assert client.read()["id"] == 3
    code, answers, err, _ = client.end(number)
    assert code == 0
    assert answers[2]["result"]["content"][0]["text"] == "done"
    assert f"on {number.name}" in err
    assert "ERROR" not in err


def test_what_takes_too_long_is_cut_off_before_anything_is_closed(start):
    client = start("@hook('command:*:after')\ndef close(db: Db): print('closed')")
    client.greet()
    client.call(2, seconds=60)
    client.send("ping", 3)
    client.read()
    code, answers, err, took = client.end(signal.SIGTERM)
    assert (code, took < 3) == (0, True), err
    assert "error" in answers[2]
    assert err.index("the tool slow was cut off: the app had to stop") < err.index(
        "closed"
    )
    assert "Traceback" not in err


ALONE_IN_IT = """
@command
async def alone(serve: Command):
    await serve()
    print("after", file=sys.stderr, flush=True)
@commands("")
class Own:
    def __init__(self, server: Server, module: ServerModule):
        self.server, self.module = server, module
    @command
    async def serve(self):
        await self.module.serve(self.server)
        print("after", file=sys.stderr, flush=True)
"""


@pytest.mark.parametrize("name", ["serve", "alone"])
@pytest.mark.parametrize("seconds", [0.5, 60])
def test_it_is_the_same_in_a_command_of_the_apps_own(start, name, seconds):
    client = start(ALONE_IN_IT, name, *STDIO[1:])
    client.greet()
    client.call(2, seconds=seconds)
    client.send("ping", 3)
    client.read()
    code, answers, err, took = client.end(signal.SIGTERM)
    assert (code, took < 3) == (0, True), err
    assert ("result" in answers[2]) == (seconds < 1)
    assert ("cut off" in err) == (seconds > 1)
    assert "after\n" in err


def test_without_the_key_server_it_has_the_same_time():
    from kubed.mcp import ServerSettings
    from kubed.mcp.serving.stdio import GRACEFUL

    assert ServerSettings().graceful_timeout == GRACEFUL


def test_a_call_in_a_thread_that_cant_be_ended_is_left_behind(start):
    """Serving ends. Python waits for the thread, as it does over HTTP, and a second
    signal ends that too."""
    client = start(
        "import time\n@mcp.tool\ndef stuck() -> str: time.sleep(60); return ''"
    )
    client.greet()
    client.call(2, "stuck")
    client.send("ping", 3)
    client.read()
    client.process.send_signal(signal.SIGTERM)
    err = ""
    while "stopped StdioServer" not in err:
        line = client.process.stderr.readline()
        assert line, err
        err += line
    time.sleep(0.5)
    assert client.process.poll() is None
    code, _, rest, took = client.end(signal.SIGTERM)
    assert (code, took < 1, rest) == (128 + signal.SIGTERM, True, "")
    assert "the tool stuck was cut off: the app had to stop" in err
    assert "stopped StdioServer" in err
    assert "Traceback" not in err


def test_what_was_asked_before_the_input_ended_is_answered(start):
    client = start()
    client.greet()
    client.call(2, seconds=0.2)
    client.process.stdin.write('{"jsonrpc": "2.0", "id": 3, "method": "ping"}')
    client.process.stdin.close()
    client.process.stdin = None
    code, answers, err, _ = client.end()
    assert (code, set(answers)) == (0, {2, 3})
    assert "what it served has ended" in err


def test_what_holds_nothing_up(start):
    """A stream that its client listens on, a call that was cancelled, and what is asked
    once it stops. What does hold it up has 15 seconds."""
    client = start()
    listens = {"notifications": {"toolsListChanged": True}}
    client.send("subscriptions/listen", 5, **listens, **MODERN)
    assert client.read()["method"].endswith("acknowledged")
    code, _, _, took = client.end(signal.SIGTERM)
    assert (code, took < 5) == (0, True)

    client = start()
    client.greet()
    client.call(2, seconds=60)
    client.send("notifications/cancelled", requestId=2)
    client.send("ping", 3)
    client.read()
    code, _, err, took = client.end(signal.SIGTERM)
    assert (code, took < 5, "cut off" in err) == (0, True, False)

    client = start()
    client.greet()
    client.call(2, seconds=1)
    client.send("ping", 3)
    client.read()
    client.process.send_signal(signal.SIGTERM)
    time.sleep(0.3)
    client.call("late", seconds=60)
    code, answers, _, _ = client.end()
    assert (code, "result" in answers[2]) == (0, True)
    assert answers["late"]["error"]["message"] == "The server is stopping"


def test_a_client_that_has_gone_or_does_not_read(start):
    client = start()
    client.greet()
    client.process.stdout.close()
    client.send("ping", 2)
    assert client.process.wait(10) == 0
    assert "Traceback" not in client.process.stderr.read()

    client = start("@mcp.tool\ndef long() -> str: return 'x' * 1_000_000")
    client.greet()
    client.call(2, "long")
    time.sleep(0.5)
    client.process.send_signal(signal.SIGTERM)
    assert client.process.wait(3) == 0


PRINTS = """
print("before", flush=False)
@mcp.instructions
def about(db: Db) -> str:
    return "Ask."
@mcp.tool
def talk() -> str:
    print("by Python", flush=True)
    os.write(1, b"by a library\\n")
    subprocess.run(["echo", "by a process"])
    return input() if sys.stdin.read() else "no input"
"""


def test_nothing_that_is_printed_is_in_the_protocol(start):
    client = start(PRINTS)
    assert client.greet()["instructions"] == "Ask."
    client.call(2, "talk")
    code, answers, err, _ = (client.read(), client.end(signal.SIGTERM))[1]
    assert (code, answers) == (0, {})
    for each in ("before", "opened", "by Python", "a library", "a process"):
        assert each in err


def test_what_an_app_prints_after_it_isnt_in_the_protocol_either(start):
    main = """
@command
def nomore(db: Db): print("cleaned up")
app = App("acme", version="1")
app.run("serve", "--transport", "stdio")
app.run("nomore")
try: app.run("serve", "--transport", "stdio")
except KubedError as error: sys.exit(app.report(error))
"""
    client = start(main=main)
    client.greet()
    client.process.stdin.close()
    client.process.stdin = None
    code, answers, err, _ = client.end()
    assert (code, answers) == (2, {})
    assert "cleaned up\n" in err
    assert "the only one that it can have" in err


@pytest.mark.parametrize("closed", ["<&-", ">&- </dev/null"])
def test_a_process_without_them_is_told(tmp_path, closed):
    (tmp_path / "main.py").write_text(HEAD + MAIN)
    done = subprocess.run(
        f"{sys.executable} main.py {' '.join(STDIO)} {closed}",
        cwd=tmp_path,
        shell=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert done.returncode == 2
    assert "this process has none" in done.stderr


def test_a_log_at_debug_has_nothing_that_was_sent(start):
    client = start("", *STDIO, "--log-level", "debug")
    client.greet()
    client.call(2, seconds="hunter2")
    client.call(3, "hunter2", hunter2="hunter2")
    client.send("resources/read", 4, uri="hunter2://hunter2")
    client.send("hunter2", 5)
    code, answers, err, _ = (time.sleep(0.5), client.end(signal.SIGTERM))[1]
    assert (code, set(answers)) == (0, {2, 3, 4, 5})
    assert "hunter2" not in err


@pytest.mark.parametrize(
    ("words", "lines"),
    [
        ((), 1),
        (("--log-level", "warning"), 0),
        (("--log-level", "warning", "--log-levels", "fastmcp=info"), 1),
    ],
)
def test_what_fastmcp_logs_is_in_our_form_and_at_our_level(start, words, lines):
    client = start(
        """
        import logging
        @mcp.tool
        def log() -> str: logging.getLogger("fastmcp.server").info("said"); return ""
        """,
        *STDIO,
        *words,
    )
    client.greet()
    client.call(2, "log")
    client.read()
    code, _, err, _ = client.end(signal.SIGTERM)
    assert code == 0
    assert err.count("INFO fastmcp.server: said") == err.count("said") == lines


# --- Which server ---------------------------------------------------------------------

SAYS = """
@hook("command:*:after")
def say():
    heavy = {"fastapi", "fastmcp", "uvicorn", "pydantic"} & set(sys.modules)
    print("loaded", *sorted(heavy), file=sys.stderr)
"""


def test_on_standard_input_nothing_listens_on_a_port(start):
    client = start("from kubed.http import api\n@api.get('/x')\ndef x(): ..." + SAYS)
    client.greet()
    code, _, err, _ = client.end(signal.SIGTERM)
    assert code == 0
    assert "serves StdioServer" in err
    assert "listening" not in err
    assert "fastapi" not in err


ALONE = MAIN.replace(
    '3")', '3", autoload=False)\n    app.load("config")\n    app.load(McpModule)'
)
ALONE = "from kubed.mcp.module import McpModule" + ALONE


def test_without_kubed_http_it_is_standard_input(start):
    client = start("", "serve", main=ALONE)
    client.greet()
    assert client.end(signal.SIGTERM)[0] == 0

    code, _, err, _ = start("", "serve", "--transport", "http", main=ALONE).end()
    assert code == 2
    assert "the transport is http, and this app has no HTTP server" in err
    code, _, err, _ = start("", "serve", "--transport", "sse", main=ALONE).end()
    assert code == 2
    assert "transport" in err


WORKER = """
import sys
from kubed.core import App, KubedError, Run, Workers, command, hook, worker
from kubed import mcp
@worker(every=0.01)
async def go(run: Run): run.stop()
@command
async def work(workers: Workers): await workers.run()
@mcp.middleware
class Counts: ...
"""


def test_an_app_with_nothing_of_mcp_does_not_serve_it(start):
    """Nor does it read a setting of it, or load what serves it."""
    os.environ["TRANSPORT"] = "nonsense"
    try:
        code, _, err, _ = start(SAYS, "work", head=WORKER).end()
    finally:
        del os.environ["TRANSPORT"]
    assert code == 0, err
    assert "serves the worker go" in err
    assert "loaded\n" in err


def test_a_hook_alone_is_served_when_it_puts_something_in(start):
    hook = """
    @hook("mcp:assembling")
    def more(it: mcp.Assembling):
        if "{it}" == "tool": it.server.tool(lambda: "hi", name="greet")
    """
    head = WORKER.partition("@worker")[0]
    client = start(hook.replace("{it}", "tool"), head=head)
    client.greet()
    client.call(2, "greet")
    assert client.read()["result"]["content"][0]["text"] == "hi"
    assert client.end(signal.SIGTERM)[0] == 0
    code, _, err, _ = start(hook, head=head).end()
    assert (code, "serve needs a Server, and there is none" in err) == (2, True)
