"""The fixture ``testing``: an app in a test, and nothing left of it afterwards."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time

import httpx2
import pytest

from kubed.core import App, Invalid, Run, Workers
from kubed.core.errors import Missing
from kubed.devtools.testing import Testing
from kubed.http.module import HttpModule

pytestmark = pytest.mark.unit

SHOP = """
from __future__ import annotations
import asyncio
from typing import Annotated
from kubed.core import *
from kubed.core import App
from kubed.http import api
SEEN = []
@setting("shop")
class Settings:
    name: str = setting(default="corner")
class Router:
    async def ask(self): raise RuntimeError("the real one")
    async def log_out(self): ...
@client(stop="log_out")
def router() -> Router: return Router()
class Hub:
    async def close(self): SEEN.append("closed")
@client(stop="close")
def hub() -> Hub: return Hub()
@service
class Shop:
    def __init__(self, router: Router, its: Settings): self.router, self.its = router, its
@command
async def check(shop: Shop, loud: Annotated[bool, Field(arg="--loud")] = False):
    return f"{shop.its.name} is {await shop.router.ask()}" + "!" * loud
@before("check")
def first(): SEEN.append("before")
@after("check")
def last(): SEEN.append("after")
@worker
async def poll():
    SEEN.append("polls")
    try: await asyncio.Event().wait()
    finally: SEEN.append("polled")
@command
async def work(workers: Workers): await workers.start("poll")
@command
async def wait(run: Run):
    async def waits(): SEEN.append("waits"); await asyncio.Event().wait()
    await run.hold(waits)
    SEEN.append("waited")
@api.get("/name")
async def name(its: Settings) -> str: return its.name
"""


class Fake:
    """It has no ``log_out``, and nobody asks it for that."""

    async def ask(self) -> str:
        return "well"


@pytest.fixture
def main(written):
    assert HttpModule  # imported above, or ``written`` forgets it after the first test
    return written.load("shop_app.main", SHOP)


@pytest.fixture
def shop(main):
    return lambda **given: App("shop", file="shop_app.main", version="1", **given)


@pytest.fixture
def another(monkeypatch):
    """What a test has as ``testing``, whose end is in the middle of this one."""
    return lambda **theirs: Testing(theirs, monkeypatch)


# --- An app in a test -----------------------------------------------------------------


async def test_in_an_async_test(testing, shop, main):
    app = testing(shop(), {main.Router: Fake()}, shop={"name": "north"})
    its = await app.get(main.Shop)
    assert its.its.name == app.config.shop.name == "north"
    assert await app.call("check", "--loud") == "north is well!"
    assert await app.get(main.Shop) is its
    assert main.SEEN == ["before", "after"]


async def test_the_flags_of_settings_count(testing, shop, main):
    app = testing(shop(), {main.Router: Fake()})
    said = await app.call("--shop-name", "north", "check", "--loud")
    assert said == "north is well!"


def test_in_a_plain_test(testing, shop, main, capsys):
    app = testing(shop(), {main.Router: Fake()})
    its = app.get_now(main.Shop)
    assert app.run("check") == 0
    assert capsys.readouterr().out == "corner is well\n"
    assert app.get_now(main.Shop) is its
    assert main.SEEN == ["before", "after"]


async def test_what_is_wrong_comes_out(testing, shop, main):
    app = testing(shop())
    with pytest.raises(RuntimeError, match="the real one"):
        await app.call("check")
    with pytest.raises(Invalid, match="--nope"):
        await app.call("check", "--nope")
    with pytest.raises(Missing, match="nope"):
        await app.call("nope")
    assert main.SEEN == ["before", "after"]


def test_each_says_what_the_other_kind_of_test_has(testing, shop):
    app = testing(shop())
    for ask, instead in ((app.get, "get_now"), (app.call, "run")):
        with pytest.raises(RuntimeError, match=rf"a plain test that is app\.{instead}"):
            ask(Run)

    async def in_a_loop():
        for ask, instead in ((app.get_now, "get"), (app.run, "call")):
            with pytest.raises(RuntimeError, match=rf"await app\.{instead}\("):
                ask(Run)

    asyncio.run(in_a_loop())


async def test_one_that_goes_on_is_told_to_stop(testing, shop, main):
    app = testing(shop())
    waits = app.call("wait")
    with pytest.raises(RuntimeError, match="is running already"):
        app.call("check")
    await asyncio.sleep(0.01)
    (await app.get(Run)).stop()
    assert await waits is None
    assert main.SEEN == ["waits", "waited"]


class TestInAClass:
    @pytest.mark.parametrize("name", ["north", "south"])
    async def test_a_method_with_parameters(self, testing, shop, main, name):
        app = testing(shop(), {main.Router: Fake()}, shop={"name": name})
        assert await app.call("check") == f"{name} is well"


# --- What is left of it ---------------------------------------------------------------


async def test_what_is_left_running_is_stopped(another, shop, main, caplog):
    testing = another()
    async with testing.in_its_loop():
        app = testing(shop(), {main.Router: Fake()}, server={"port": 0})
        await app.get(main.Hub)
        await app.call("start")
        await app.call("work")
        await asyncio.sleep(0.01)
        (up,) = [each for each in caplog.messages if "listening on" in each]
        async with httpx2.AsyncClient(base_url=up.split()[-1]) as http:
            assert (await http.get("/name")).json() == "corner"
            # An app of which no command runs isn't about to stop.
            assert (await http.get("/ready")).status_code == 200
        app.call("wait")
        await asyncio.sleep(0.01)
    assert main.SEEN == ["polls", "waits", "waited", "polled", "closed"]
    with pytest.raises(httpx2.ConnectError):
        httpx2.get(up.split()[-1])
    assert not [each for each in caplog.records if each.levelno >= logging.WARNING]


def test_so_it_is_in_a_plain_one(another, shop, main):
    testing = another()
    app = testing(shop(), {main.Router: Fake()})
    assert app.get_now(main.Hub)
    assert app.run("work") == 0
    testing.end()
    assert main.SEEN == ["polls", "polled", "closed"]
    assert app.app._runner is None


async def test_one_that_has_only_just_begun(another, shop, main):
    testing = another()
    began = time.monotonic()
    async with testing.in_its_loop():
        goes = testing(shop()).call("wait")
    assert goes.done()
    assert time.monotonic() - began < 1


async def test_a_worker_that_the_test_started_itself(another, shop, main):
    testing = another()
    async with testing.in_its_loop():
        await (await testing(shop()).get(Workers)).start("poll")
        await asyncio.sleep(0)
    assert main.SEEN == ["polls", "polled"]


def test_one_that_runs_in_a_thread(another, shop, main):
    testing = another()
    app, codes = testing(shop()), []
    thread = threading.Thread(target=lambda: codes.append(app.run("wait")))
    thread.start()
    while not main.SEEN:
        time.sleep(0.01)
    testing.end()
    thread.join(5)
    assert codes == [0]
    assert main.SEEN == ["waits", "waited"]


async def test_what_doesnt_end_is_cut_off_and_what_fails_comes_out(
    another, shop, main, monkeypatch
):
    monkeypatch.setattr("kubed.devtools.testing.ending.PATIENCE", 0.05)

    async def hangs(_hub):
        main.SEEN.append("hangs")
        await asyncio.Event().wait()

    async def fails(_hub):
        raise ValueError("no end")

    monkeypatch.setattr(main.Hub, "close", hangs)
    testing = another()
    async with testing.in_its_loop():
        await testing(shop()).get(main.Hub)
    assert main.SEEN == ["hangs"]
    monkeypatch.setattr(main.Hub, "close", fails)
    testing = another()
    with pytest.raises(ExceptionGroup, match="what was left of shop") as failed:
        async with testing.in_its_loop():
            await testing(shop()).call("work")
            await testing(shop()).get(main.Hub)
            await asyncio.sleep(0)
    assert failed.group_contains(ValueError, match="no end")
    assert main.SEEN == ["hangs", "polls", "polled"]  # the other one all the same


def test_the_log_and_the_signals_are_put_back(another, shop):
    root = logging.getLogger()
    before = root.level, root.handlers[:], signal.getsignal(signal.SIGTERM)
    testing = another()
    app = testing(shop(), logging={"level": "ERROR"})
    threading.Timer(0.05, os.kill, (os.getpid(), signal.SIGTERM)).start()
    assert app.run("wait") == 0
    assert signal.getsignal(signal.SIGTERM) is not before[2]
    testing.end()
    assert (root.level, root.handlers, signal.getsignal(signal.SIGTERM)) == before


# --- Whoever runs the tests -----------------------------------------------------------


def test_nothing_of_whoever_runs_the_tests_counts(another, shop, monkeypatch):
    theirs = {"SHOP_NAME": "mine", "CONFIG_FILE": "/nowhere.yaml", "PATH": "/bin"}
    for name, value in theirs.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LOG_LEVEL", "ERROR")  # which the suite set
    testing = another(**theirs, LOG_LEVEL="DEBUG")
    assert testing(shop()).config.shop.name == "corner"
    assert testing(shop()).config.logging.level == "ERROR"
    assert os.environ["PATH"] == "/bin"


def test_what_the_test_sets_counts(testing, shop, monkeypatch):
    assert testing(shop(), env={"SHOP_NAME": "north"}).config.shop.name == "north"
    assert testing(shop(), env={"LOG_LEVEL": "ERROR"}).config.shop.name == "corner"
    monkeypatch.setenv("SHOP_NAME", "south")
    assert testing(shop()).config.shop.name == "south"
    assert testing(shop(args=["--shop-name", "x"])).config.shop.name == "x"


# --- In a suite of its own ------------------------------------------------------------

HEAD = """
import asyncio, os, sys
import pytest
from kubed.core import App, worker, command, Workers
@worker(every=60)
async def poll(): await asyncio.Event().wait()
@command
async def work(workers: Workers): await workers.start_all()
@command
def say(): return os.environ.get("MINE", "nothing")
def app(): return App("acme", file=__name__, version="1")
"""


@pytest.fixture
def suite(tmp_path):
    """Runs ``source`` as somebody's tests, and gives what pytest says."""

    def run(source: str, *options: str, head: str = HEAD) -> str:
        (tmp_path / "test_acme.py").write_text(head + textwrap.dedent(source))
        alone = ("-c", os.devnull, "--rootdir", tmp_path, "-p", "no:cacheprovider")
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *alone, *options, tmp_path],
            env={**os.environ, "MINE": "theirs"},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        assert "left something running" not in done.stderr
        return done.stdout

    return run


BOTH = """
@pytest.mark.{0}
async def test_async(testing):
    it = testing(app())
    await it.call("work")
    assert await it.call("say") == "nothing"
def test_plain(testing):
    assert testing(app()).run("work") == 0
def test_it_is_theirs_again(): assert os.environ["MINE"] == "theirs"
"""


def test_with_pytest_asyncio(suite):
    assert "3 passed" in suite(BOTH.format("asyncio"), "-p", "no:randomly")


@pytest.mark.parametrize("beside", [(), ("-p", "no:asyncio")])
def test_with_anyio(suite, beside):
    backend = "@pytest.fixture\ndef anyio_backend(): return 'asyncio'\n"
    said = suite(backend + BOTH.format("anyio"), "-p", "no:randomly", *beside)
    assert "3 passed" in said


def test_what_an_async_fixture_left_ends_with_its_loop(suite):
    source = """
    import pytest_asyncio
    @pytest_asyncio.fixture
    async def working(testing):
        it = testing(app())
        await it.call("work")
        return it
    def test_plain(working): assert working.config.names()
    @pytest.mark.asyncio
    async def test_async(working): assert await working.call("say") == "nothing"
    """
    assert "2 passed" in suite(source)


def test_it_costs_nothing_in_a_suite_that_doesnt_use_it(suite):
    suite(
        """
        import sys
        def test_it():
            ours = {each for each in sys.modules if each.startswith("kubed.")}
            assert ours == {
                "kubed.devtools",
                "kubed.devtools.testing",
                "kubed.devtools.testing.plugin",
            }
        """,
        head="",
    )
