"""``await app.run_async(...)``: ``app.run`` for who is in a loop already. And what has
``@command`` in the place of its name, for both."""

from __future__ import annotations

import asyncio
import itertools
import os
import signal
import subprocess
import sys
import textwrap
import threading
from typing import Any

import pytest

from kubed.core import App, Worker, Workers
from kubed.core.errors import Missing
from kubed.core.run import APP

pytestmark = pytest.mark.unit

NUMBERS = itertools.count()

SOURCE = """
from __future__ import annotations
import asyncio, sys
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
@command
async def check(name: Annotated[str, Field(arg="--name")] = "you"):
    "Says who it is."
    print("checks")
    return f"it is {name}"
@before("check")
def first(): SEEN.append("before")
@after("check")
async def last(ended: CommandEnded): SEEN.append(type(ended.error).__name__)
@command
def code(): return Exit.FAILED
@command
def leaves(): sys.exit(7)
@command
def says(): sys.exit("no way")
@command
async def hold(run: Run):
    async def waits(): SEEN.append("holds"); await asyncio.Event().wait()
    await run.hold(waits)
    await asyncio.sleep(0.01)
    SEEN.append("finished")
@after("hold")
async def after_it(ended: CommandEnded):
    await asyncio.sleep(0.01)
    SEEN.append("after")
@command
async def fails(): raise Unavailable("away")
@command
async def cut():
    try: await asyncio.Event().wait()
    finally:
        SEEN.append("ends")
        await asyncio.sleep(MORE)
        SEEN.append("ended")
MORE = 0.01
@worker(every=0.001)
async def poll():
    SEEN.append("round")
@command
async def start(workers: Workers): await workers.start("poll")
@command
async def stop(workers: Workers): await workers.stop_all()
"""


@pytest.fixture
def make(written):
    def made(more: str = "", **options: Any) -> tuple[App, Any]:
        name = f"acme_run{next(NUMBERS)}.main"
        module = written.load(name, SOURCE + textwrap.dedent(more))
        given: dict[str, Any] = {
            "version": "1",
            "autoload": False,
            "args": [],
            **options,
        }
        return App("acme", file=name, **given), module

    return made


async def until(so: Any) -> None:
    async with asyncio.timeout(20):
        while not so():
            await asyncio.sleep(0.001)


# --- The same as app.run --------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "given"),
    [
        (["check"], {}),
        (["check", "--name", "ann"], {}),
        (["check"], {"name": "bob"}),
        (["code"], {}),
        (["leaves"], {}),
        (["says"], {}),
        (["fails"], {}),
        (["chekc"], {}),
        (["check", "--nope"], {}),
        (["check", "--help"], {}),
        (["--help"], {}),
        (["nope", "--help"], {}),
        (["--version"], {}),
        ([], {}),
    ],
)
def test_it_is_the_same(make, capsys, words, given):
    found = []
    for how in ("run", "run_async"):
        app, module = make()
        try:
            if how == "run":
                code: Any = app.run(*words, **given)
            else:
                code = asyncio.run(app.run_async(*words, **given))
        except Exception as error:  # noqa: BLE001 - each has to end in the same
            code = type(error), str(error)
        out, err = capsys.readouterr()
        found.append((code, out, err, module.SEEN))
    assert found[0] == found[1]


def test_the_modules_are_loaded_and_the_apps_own_help_is_there(
    make, monkeypatch, capsys
):
    loaded = []
    app, _ = make(autoload=True)
    monkeypatch.setattr(app.modules, "load_all", lambda: loaded.append(1))
    assert asyncio.run(app.run_async("code")) == 1
    assert loaded
    app, module = make(args=["--help"])
    assert asyncio.run(app.run_async("check")) == 0
    assert "--log-level" in capsys.readouterr().out and module.SEEN == []


async def test_app_run_in_a_loop_says_what_to_do(make):
    app, module = make()
    with pytest.raises(RuntimeError, match=r"await app\.run_async\(\.\.\.\)"):
        app.run("check")
    assert await app.run_async("check") == 0
    assert module.SEEN == ["before", "NoneType"]


async def test_whoever_calls_it_has_nothing_of_the_app(make):
    app, _ = make("@command\ndef who(app: App): SEEN.append(app)")
    handlers = {
        each: signal.getsignal(each) for each in (signal.SIGINT, signal.SIGTERM)
    }
    goes = asyncio.create_task(app.run_async("hold"))
    await asyncio.sleep(0.01)
    assert {each: signal.getsignal(each) for each in handlers} == handlers
    goes.cancel()
    await asyncio.wait([goes])
    assert await app.run_async("code") == 1
    assert APP.get() is None


# --- How one that holds ends ----------------------------------------------------------


async def test_it_ends_when_it_is_told_to(make):
    app, module = make()
    goes = asyncio.create_task(app.run_async("hold"))
    await until(lambda: module.SEEN)
    threading.Thread(target=app._run.stop).start()
    assert await goes == 0
    assert module.SEEN == ["holds", "finished", "after"]


async def test_it_ends_well_when_it_is_cancelled(make):
    app, module = make()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await app.run_async("hold")
    assert module.SEEN == ["holds", "finished", "after"]
    assert await app.run_async("code") == 1  # and then it can go on


async def test_its_hooks_after_it_are_not_cut_off(make):
    app, module = make(
        "@after('code')\nasync def slow():\n"
        "    SEEN.append('slow'); await asyncio.sleep(0.05); SEEN.append('whole')"
    )
    goes = asyncio.create_task(app.run_async("code"))
    await until(lambda: module.SEEN)
    goes.cancel()
    with pytest.raises(asyncio.CancelledError):
        await goes
    assert module.SEEN == ["slow", "whole"]


async def test_who_cancels_twice_cuts_it_short(make):
    app, module = make()
    module.MORE = 60
    goes = asyncio.create_task(app.run_async("cut"))
    await asyncio.sleep(0.01)
    goes.cancel()
    await until(lambda: module.SEEN)
    assert not goes.done()
    goes.cancel()
    await asyncio.wait([goes], timeout=20)
    assert goes.cancelled() and module.SEEN == ["ends"]
    assert not app._run.going


async def test_cancelled_before_it_has_begun(make):
    app, module = make()
    goes = asyncio.create_task(app.run_async("check"))
    await asyncio.sleep(0)
    goes.cancel()
    await asyncio.wait([goes])
    assert goes.cancelled() and module.SEEN == []
    assert await app.run_async("check") == 0


def test_a_loop_that_ends_all_lets_it_finish(make):
    app, module = make()

    async def main() -> None:
        main.goes = asyncio.create_task(app.run_async("cut"))  # type: ignore[attr-defined]
        await asyncio.sleep(0.02)

    asyncio.run(main())
    assert module.SEEN == ["ends", "ended"]


async def test_two_at_a_time_is_an_error(make):
    app, module = make()
    goes = asyncio.create_task(app.run_async("hold"))
    await until(lambda: module.SEEN)
    for again in (app.run_async("code"), asyncio.to_thread(app.run, "code")):
        with pytest.raises(RuntimeError, match="acme is running already"):
            await again
    app._run.stop()
    assert await goes == 0


async def test_one_app_in_a_command_of_another(make):
    inner, its = make()
    outer, module = make(
        "@command\nasync def both(): SEEN.append(await INNER.run_async('hold'))"
    )
    module.INNER = inner
    goes = asyncio.create_task(outer.run_async("both"))
    await until(lambda: its.SEEN)
    outer._run.stop()
    assert await goes == 1  # as any command that was told to stop and didn't hold
    assert its.SEEN == ["holds", "finished", "after"]


# --- Between two of them --------------------------------------------------------------


async def test_what_was_started_goes_on(make):
    app, module = make()
    assert await app.run_async("start") == 0
    there = len(module.SEEN)
    await until(lambda: len(module.SEEN) > there + 2)
    assert await app.run_async("stop") == 0
    assert not (await app.container.get(Workers)).list()["poll"]


async def test_what_it_dies_of_between_two_comes_out_of_the_next(make):
    app, _ = make()
    await app.run_async("start")
    loop: Any = await app.container.get(Worker, "poll")
    loop._last.task.cancel()  # as somebody does who ends all tasks
    await until(lambda: not loop.running)
    with pytest.raises(RuntimeError, match="the worker poll was cancelled"):
        await app.run_async("code")
    assert await app.run_async("code") == 1


def test_what_goes_on_in_another_loop_is_no_silent_wait(make):
    app, _ = make()
    assert app.run("start") == 0
    with pytest.raises(RuntimeError, match="worker poll goes on in another event loop"):
        asyncio.run(app.run_async("stop"))
    assert app.run("stop") == 0


async def test_a_config_of_the_apps_own_that_is_made_async(make):
    app, module = make("""
        class Own(ConfigService):
            def get(self, path): return "own"
        @provide(symbol=ConfigService)
        async def own() -> Own: return Own()
        remove(Setting, "logging")
        @command
        def asks(config: ConfigService): SEEN.append(config.get("x"))
    """)
    assert await app.run_async("asks") == 0
    assert module.SEEN == ["own"]


PROCESS = """
app = App("acme", version="1", autoload=False, args=[])
async def main():
    await app.run_async("start")
    {more}
asyncio.run(main())
"""


@pytest.mark.parametrize("hears", [False, True])
@pytest.mark.parametrize(
    ("more", "code"), [("", 1), ("await app.run_async('stop')", 0)]
)
def test_a_forgotten_worker_is_an_error_at_the_end(tmp_path, more, code, hears):
    source = SOURCE
    if hears:  # that its loop ends, and returns as if nothing was
        source = source.replace("@worker(every=0.001)\n", "")
        source += textwrap.dedent("""
            @provide(symbol=Annotated[Worker, Label("poll")])
            class Hears(Worker):
                async def work(self):
                    try: await asyncio.Event().wait()
                    except asyncio.CancelledError: pass
        """)
    (tmp_path / "acme.py").write_text(source + PROCESS.format(more=more))
    done = subprocess.run(
        [sys.executable, "acme.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == code, done.stderr
    assert ("the worker poll still runs" in done.stderr) is bool(code)
    assert ("in start" in done.stderr) is bool(code)


# --- What has @command, for its name --------------------------------------------------

MORE = """
@command("up", "serve")
class Up:
    def __call__(self, name: Annotated[str, Field(arg="name")] = "x"): SEEN.append(f"up {name}")
@commands
class Service:
    @command
    def find(self, name: Annotated[str, Field(arg="name")]): SEEN.append(f"find {name}")
@service
class Box:
    @command("in-box")
    async def lid(self): SEEN.append("lid")
@before("service find")
def sees(): SEEN.append("sees")
def plain(): ...
"""
PLUG = """
from kubed.core import KubedModule, command
SEEN = []
class Plug(KubedModule):
    @command
    def dig(self): SEEN.append("dug")
"""


def test_it_is_the_command_that_it_is_here(make, capsys):
    app, module = make(MORE)
    assert app.run(module.check, "--name", "ann") == 0
    assert capsys.readouterr().out == "checks\nit is ann\n"
    assert app.run(module.Up, "web") == app.run(module.Up, name="y") == 0
    assert app.run(module.Service.find, "web") == app.run(module.Box.lid) == 0
    assert asyncio.run(app.run_async(module.Up)) == 0
    its = ["up web", "up y", "sees", "find web", "lid", "up x"]
    assert module.SEEN == ["before", "NoneType", *its]  # noqa: SIM300
    assert app.run(module.Service.find, "--help") == 0
    assert "usage: acme service find NAME" in capsys.readouterr().out


def test_a_modules_is_one_once_it_is_loaded_and_wherever_it_was_moved(make, written):
    plug = written.load("plug", PLUG)
    more = "move(Command, 'dig', 'burrow')\n@command\ndef dig(): SEEN.append('mine')"
    app, module = make(more)
    with pytest.raises(Missing, match=r"Plug\.dig .*is no command of this app"):
        app.run(plug.Plug.dig)
    app.load(plug.Plug)
    assert app.run(plug.Plug.dig) == app.run(module.dig) == 0
    assert (plug.SEEN, module.SEEN) == (["dug"], ["mine"])


def test_the_apps_own_takes_its_place_and_a_removed_one_is_gone(make, written):
    plug = written.load("plug", PLUG)
    app, module = make("@command\ndef dig(): SEEN.append('mine')")
    app.load(plug.Plug)
    assert app.run(plug.Plug.dig) == 0
    assert module.SEEN == ["mine"]
    app, _ = make("remove(Command, 'dig')")
    app.load(plug.Plug)
    with pytest.raises(Missing, match="is no command of this app"):
        app.run(plug.Plug.dig)


def test_what_is_no_command_says_so(make):
    app, module = make(MORE)
    for each in (module.plain, module.Box, print):
        with pytest.raises(TypeError, match=r"is no command, so far: app\.run takes"):
            app.run(each)


def test_the_simplest_app_has_one_command_and_no_loop_of_anybody(tmp_path):
    source = """
import sys
from kubed.core import App, Command, command
@command
def hello(): return "hello"
app = App("hello", version="1", autoload=False)
code = app.run(hello)
assert app.container.names(Command) == ["hello"]
assert not {"pydantic", "concurrent.futures.thread"} & {*sys.modules}, sys.modules.keys()
sys.exit(code)
"""
    (tmp_path / "hello.py").write_text(source)
    done = subprocess.run(
        [sys.executable, "hello.py"], cwd=tmp_path, capture_output=True, text=True
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "hello\n", "")


def test_a_signal_of_app_run_is_as_it_was(make):
    app, module = make()
    threading.Timer(0.1, os.kill, (os.getpid(), signal.SIGTERM)).start()
    assert app.run("hold") == 0
    assert module.SEEN == ["holds", "finished", "after"]
