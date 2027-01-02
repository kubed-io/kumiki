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

import httpx2
import pytest

from kubed.core import App, Workers
from kubed.core.errors import Missing
from kubed.devtools.testing import tested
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
@hook("command:check:before")
def first(): SEEN.append("before")
@hook("command:check:after")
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
@command
async def run_the_workers(workers: Workers): await workers.run()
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


# --- An app in a test -----------------------------------------------------------------


async def test_in_an_async_test(testing, shop, main, capsys):
    app = testing(shop(), {main.Router: Fake()}, shop={"name": "north"})
    its = await app.get(main.Shop)
    assert its.its.name == app.config.shop.name == "north"
    assert await app.run_async("check", loud=True) == 0
    assert capsys.readouterr().out == "north is well!\n"
    assert await app.get(main.Shop) is its
    assert main.SEEN == ["before", "after"]


def test_in_a_plain_test(testing, shop, main, capsys):
    app = testing(shop(), {main.Router: Fake()})
    its = app.get_now(main.Shop)
    assert app.run("check", "--loud") == 0
    assert capsys.readouterr().out == "corner is well!\n"
    assert app.get_now(main.Shop) is its
    assert main.SEEN == ["before", "after"]


async def test_what_is_wrong_comes_out(testing, shop, main):
    app = testing(shop())
    with pytest.raises(RuntimeError, match="the real one"):
        await app.run_async("check")
    with pytest.raises(Missing, match="nope"):
        await app.run_async("nope")
    assert main.SEEN == ["before"]


class TestInAClass:
    @pytest.mark.parametrize("name", ["north", "south"])
    async def test_a_method_with_parameters(self, testing, shop, main, name, capsys):
        app = testing(shop(), {main.Router: Fake()}, shop={"name": name})
        assert await app.run_async(main.check) == 0
        assert capsys.readouterr().out == f"{name} is well\n"


# --- What is left of it ---------------------------------------------------------------


async def test_what_is_left_running_is_stopped(testing, shop, main, caplog):
    caplog.set_level("INFO")
    app = testing(shop(), {main.Router: Fake()}, server={"port": 0})
    await app.get(main.Hub)
    await app.run_async("start")
    await app.run_async("work")
    await asyncio.sleep(0.01)
    (up,) = [each for each in caplog.messages if "listening on" in each]
    async with httpx2.AsyncClient(base_url=up.split()[-1]) as http:
        assert (await http.get("/name")).json() == "corner"
        assert (await http.get("/ready")).status_code == 200
    await app.stop()
    assert main.SEEN == ["polls", "polled", "closed"]
    with pytest.raises(httpx2.ConnectError):
        httpx2.get(up.split()[-1])
    assert not [each for each in caplog.records if each.levelno >= logging.WARNING]


def test_so_it_is_in_a_plain_one(testing, shop, main):
    app = testing(shop(), {main.Router: Fake()})
    assert app.get_now(main.Hub)
    assert app.run("work") == 0
    app.end()
    assert main.SEEN == ["polls", "polled", "closed"]
    assert app.run("work") == 0  # as another process


@pytest.mark.parametrize("name", ["serve", "run-the-workers"])
async def test_one_that_goes_on_ends_with_its_task(testing, shop, main, name):
    app = testing(shop(), server={"port": 0})
    goes = asyncio.create_task(app.run_async(name))
    await asyncio.sleep(0.2)
    assert not goes.done()
    goes.cancel()
    await asyncio.wait([goes])
    assert main.SEEN in ([], ["polls", "polled"])
    assert not (await app.get(Workers)).list()["poll"]


async def test_what_doesnt_end_is_cut_off_and_what_fails_comes_out(
    testing, shop, main, monkeypatch
):
    monkeypatch.setattr(tested, "PATIENCE", 0.05)

    async def hangs(_hub):
        main.SEEN.append("hangs")
        await asyncio.Event().wait()

    async def fails(_hub):
        raise ValueError("no end")

    monkeypatch.setattr(main.Hub, "close", hangs)
    app = testing(shop())
    await app.get(main.Hub)
    await app.stop()
    assert main.SEEN == ["hangs"]
    monkeypatch.setattr(main.Hub, "close", fails)
    with pytest.raises(ExceptionGroup, match="what shop left") as failed:
        await app.stop()
    assert failed.group_contains(ValueError, match="no end")
    monkeypatch.setattr(main.Hub, "close", hangs)


def test_the_log_and_the_signals_are_put_back(testing, shop):
    root = logging.getLogger()
    before = root.level, root.handlers[:], signal.getsignal(signal.SIGTERM)
    with tested.put_back():
        app = testing(shop(), logging={"level": "ERROR"})
        threading.Timer(0.05, os.kill, (os.getpid(), signal.SIGTERM)).start()
        assert app.run("wait") == 0
        assert signal.getsignal(signal.SIGTERM) is not before[2]
    assert (root.level, root.handlers, signal.getsignal(signal.SIGTERM)) == before


# --- Whoever runs the tests -----------------------------------------------------------


def test_nothing_of_whoever_runs_the_tests_counts(shop, monkeypatch, request):
    theirs = {"SHOP_NAME": "mine", "CONFIG_FILE": "/nowhere.yaml", "PATH": "/bin"}
    for name, value in theirs.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LOG_LEVEL", "ERROR")  # which the suite set
    theirs["LOG_LEVEL"] = "DEBUG"
    testing = tested.Testing(theirs, monkeypatch, request.node.addfinalizer)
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
async def test_async(testing, capsys):
    it = testing(app())
    await it.run_async("work")
    assert await it.run_async("say") == 0
    assert capsys.readouterr().out.strip() == "nothing"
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
        await it.run_async("work")
        return it
    def test_plain(working): assert working.config.names()
    @pytest.mark.asyncio
    async def test_async(working): assert await working.run_async("say") == 0
    """
    assert "2 passed" in suite(source)


def test_what_several_apps_left_is_stopped_though_one_fails(suite):
    source = """
    from kubed.core import client
    class Hub:
        async def close(self): raise ValueError("no end")
    @client(stop="close")
    def hub() -> Hub: return Hub()
    async def leave(testing):
        one, other = testing(app()), testing(app())
        await one.run_async("work")
        await other.get(Hub)
    @pytest.mark.xfail(raises=ExceptionGroup, strict=True)
    @pytest.mark.asyncio
    async def test_async(testing): await leave(testing)
    def test_plain(testing):
        one, other = testing(app()), testing(app())
        assert one.run("work") == 0
        other.get_now(Hub)
        with pytest.raises(ExceptionGroup, match="left"): other.end()
    """
    assert "1 passed, 1 xfailed" in suite(source)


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
