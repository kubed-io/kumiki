"""The HTTP server over more than one command: a real process, asked while another
command of the app runs."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.unit

SOURCE = """
import asyncio, os, signal, socket, sys, threading, urllib.request
from contextlib import asynccontextmanager
from kubed.core import *
from kubed.core import App, KubedError
from kubed.http import Assembling, api
from kubed.server import Server, ServerModule
PORT = os.environ["PORT"]
def say(*what): print(*what, flush=True)
def ask(path, **given):
    url = f"http://127.0.0.1:{PORT}/{path}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, **given), timeout=10) as got:
            say("got", got.read().decode())
    except OSError as error: say("got", type(error).__name__)
def asks(path, **given):
    thread = threading.Thread(target=ask, args=(path,), kwargs=given)
    thread.start()
    return thread
def signals(after): threading.Timer(after, os.kill, (os.getpid(), signal.SIGTERM)).start()
@api.get("/hi")
async def hi() -> int: return 1
@api.get("/slow")
async def slow() -> int: say("asked"); await asyncio.sleep(0.8); return 2
@api.post("/stop")
async def stop_it(run: Run) -> int: run.stop(); return 3
@command
async def work(): await asyncio.to_thread(ask, "hi")
@command
async def nap(): await asyncio.sleep(0.3)
@hook("server:draining")
def draining(): say("draining")
app = App("acme", version="1")
def run(*words):
    try: code = app.run(*words)
    except KubedError as error: code = app.report(error)
    say(words[0], int(code))
"""


@pytest.fixture
def process(tmp_path):
    """What ``main`` printed, its exit code and its log."""

    def go(main: str, port: int | None = None) -> tuple[list[str], int, str]:
        (tmp_path / "acme.py").write_text(SOURCE + textwrap.dedent(main))
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = port or free.getsockname()[1]
        done = subprocess.run(
            [sys.executable, "acme.py"],
            cwd=tmp_path,
            env={**os.environ, "PORT": str(port)},
            capture_output=True,
            text=True,
            timeout=40,
        )
        return done.stdout.splitlines(), done.returncode, done.stderr

    return go


def test_it_answers_while_others_run_and_finishes_at_the_stop(process):
    said, code, err = process("""
    for each in ("start", "work", "work"): run(each)
    slow = asks("slow")
    for each in ("nap", "stop"): run(each)
    slow.join()
    run("stop")
    ask("hi")  # nothing was opened for that
    for each in ("start", "work", "stop"): run(each)
    """)
    work = ["got 1", "work 0"]
    assert said == [
        *("start 0", *work, *work, "asked", "nap 0", "draining", "got 2", "stop 0"),
        *("stop 0", "got URLError", "start 0", *work, "draining", "stop 0"),
    ]
    assert (code, err.count("listening on")) == (0, 2)
    assert "nothing has started" not in err


def test_a_request_can_stop_it(process):
    main = """
    run("start")
    asked = asks("stop", method="POST")
    for each in ("nap", "stop"): run(each)
    asked.join()
    """
    said, code, _ = process(main)
    # It tells the command that runs, and the main function goes on to the next.
    assert (said[0], sorted(said[1:]), code) == (
        *("start 0", ["draining", "got 3", "nap 1", "stop 0"], 0),
    )
    said, code, _ = process("""
    threading.Timer(1.5, ask, ("stop",), {"method": "POST"}).start()
    run("serve")
    """)
    assert (sorted(said), code) == (["draining", "got 3", "serve 0"], 0)


def test_one_that_was_left_is_an_error_that_names_the_line(process):
    _, code, err = process('app.run("start")')
    assert code == 1
    assert "acme has ended, and the server HttpServer still runs" in err
    assert 'app.run("start")' in err.partition("was started here:")[2]


@pytest.mark.parametrize("command", ["start", "serve"])
def test_a_port_that_is_taken_is_said_once_and_can_be_had_later(process, command):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        said, _, err = process(f'run("{command}"); run("stop"); run("nap")', port)
    assert said == [f"{command} 2", "stop 0", "nap 0"]
    assert err.count(f"can't listen on 127.0.0.1:{port}") == 1
    assert "stopping" not in err and "serves" not in err


LIFE = """
@hook("http:assembling")
def put(http: Assembling):
    @asynccontextmanager
    async def life(app):
        say("begins")
        try: await asyncio.sleep(0.6); yield
        finally: say("ends")
    http.app.router.lifespan_context = life
"""


def test_a_signal_during_the_start(process):
    main = """
    @hook("http:assembling")
    def soon(http: Assembling): signals(0.3)
    run("start")
    run("nap")
    """
    said, code, err = process(LIFE + textwrap.dedent(main))
    assert [each for each in said if each != "draining"] == [
        *("begins", "ends", "start 143", "nap 0")
    ]
    assert code == 0
    assert "CRITICAL" not in err


def test_who_waits_no_longer_for_the_start_leaves_nothing_of_it(process):
    main = """
    @command
    async def brief(server: Server, module: ServerModule):
        try:
            async with asyncio.timeout(0.3): await module.start(server)
        except TimeoutError: say("no longer")
    run("brief")
    ask("hi")
    say(len(asyncio.all_tasks(app._runner.get_loop())))
    """
    said, code, err = process(LIFE + textwrap.dedent(main))
    said = [each for each in said if each != "draining"]
    assert said == ["begins", "ends", "no longer", "brief 0", "got URLError", "0"]
    assert (code, "ERROR" in err) == (0, False)


def test_a_lifespan_that_fails_comes_out_of_start(process):
    said, _, err = process("""
    @hook("http:assembling")
    def put(http: Assembling):
        @asynccontextmanager
        async def life(app): raise Unavailable("no db"); yield
        http.app.router.lifespan_context = life
    run("start"); run("nap")
    """)
    assert said == ["start 1", "nap 0"]
    assert err.count("no db") == 1


def test_a_signal_while_it_stops_lets_it_finish(process):
    said, code, _ = process("""
    run("start")
    slow = asks("slow")
    run("nap")
    signals(0.2)
    run("stop")
    slow.join()
    """)
    assert said == ["start 0", "asked", "nap 0", "draining", "got 2", "stop 0"]
    assert code == 0
