"""``def`` and ``async def`` are alike wherever somebody can wait, and where nobody can,
an async one is refused."""

from __future__ import annotations

import asyncio
import itertools
import subprocess
import sys
import textwrap
import threading
from contextvars import ContextVar
from typing import Any

import pytest

from kubed.core import App, ConfigService, Container, Parser, Worker, setting
from kubed.core.errors import Missing
from kubed.core.serving.loop import Loop
from kubed.core.waiting import beside, is_async

pytestmark = pytest.mark.unit

NUMBERS = itertools.count()

HEAD = """
from __future__ import annotations
import asyncio, sys, threading, time
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
class Thing:
    async def open(self): SEEN.append("open")
"""


@pytest.fixture
def make(written):
    def made(source: str, **options: Any) -> tuple[App, Any]:
        name = f"acme_waits{next(NUMBERS)}.main"
        module = written.load(name, HEAD + textwrap.dedent(source))
        given: dict[str, Any] = {
            "version": "1",
            "autoload": False,
            "args": [],
            **options,
        }
        return App("acme", file=name, **given), module

    return made


# --- The table ------------------------------------------------------------------------

GO = "\n@command\nasync def go({}): SEEN.append({})\n"
NEEDS_THING = GO.format("thing: Thing", "1")

# What an author writes, with DEF for either form. Each says "called" once it was.
BOTH = {
    "a command": "@command\nDEF go(): SEEN.append('called')",
    "a command class": "@command('go')\nclass Go:\n DEF __call__(self): SEEN.append('called')",
    "a hook before": GO.format("", "1")
    + "@before('go')\nDEF f(): SEEN.append('called')",
    "a hook after": GO.format("", "1") + "@after('go')\nDEF f(): SEEN.append('called')",
    "a factory": "@provide\nDEF thing() -> Thing: SEEN.append('called'); return Thing()"
    + NEEDS_THING,
    "a wrapper": "@provide\ndef thing() -> Thing: return Thing()\n@wrap\nDEF f(thing: Thing) -> Thing:\n"
    " SEEN.append('called'); return thing" + NEEDS_THING,
    "@each": "class Its:\n name = 'a'\n@provide\ndef thing(its: Its) -> Thing: return Thing()\n"
    "@each(Thing)\nDEF all_of(): SEEN.append('called'); return {'a': Its()}"
    + GO.format("thing: Annotated[Thing, Label('a')]", "1"),
    "@client(start=)": "DEF f(thing): SEEN.append('called')\n@client(start=f)\n"
    "def thing() -> Thing: return Thing()"
    + GO.format("c: Clients", "await c.start_all()"),
    "@client(stop=)": "DEF f(thing): SEEN.append('called')\n@client(stop=f)\n"
    "def thing() -> Thing: return Thing()"
    + GO.format("c: Clients, thing: Thing", "await c.stop_all()"),
    "@client(ping=)": "DEF f(thing): SEEN.append('called')\n@client(ping=f)\n"
    "def thing() -> Thing: return Thing()"
    + GO.format("c: Clients, thing: Thing", "await c.ping_all()"),
    "@reference": "@reference('x')\nDEF f(uri): SEEN.append('called'); return uri"
    + GO.format("r: References", "await r.get('x://a')"),
    "a check": "@hook(Ready)\nDEF f(): SEEN.append('called')"
    + GO.format("c: Checks", "await c.ready()"),
    "@worker": "@worker\nDEF f(run: Run): SEEN.append('called'); run.stop()"
    + GO.format("w: Workers", "await w.run()"),
    "@worker on a method": "@service\nclass S:\n @worker(every=9)\n"
    " DEF f(self, run: Run): SEEN.append('called'); run.stop()"
    + GO.format("w: Workers", "await w.run()"),
    "@worker(every=)": "DEF f(): SEEN.append('called'); return 9\n@worker(every=f)\n"
    "async def w(run: Run): run.stop()" + GO.format("w: Workers", "await w.run()"),
    "Worker.work": "@provide\nclass W(Worker):\n DEF work(self): SEEN.append('called')"
    + GO.format("w: Workers", "await w.run()"),
}


@pytest.mark.parametrize("form", ["def", "async def"])
@pytest.mark.parametrize("what", BOTH)
def test_either_form_is_called_and_awaited(make, what, form):
    app, module = make(BOTH[what].replace("DEF", form))
    assert app.run("go") == 0
    assert "called" in module.SEEN


def _extends(base: type, name: str) -> Any:
    return lambda made: type("Mine", (base,), {name: made})


NEVER = {
    "setting(read=)": lambda made: setting("waits", str, default="", read=made),
    "setting(make=)": lambda made: setting("waits", str, make=made),
    "Parser.loads": _extends(Parser, "loads"),
    "Parser.dumps": _extends(Parser, "dumps"),
    "Worker.end": _extends(Worker, "end"),
    "Worker.wrong": _extends(Worker, "wrong"),
    "Worker.not_yet": _extends(Worker, "not_yet"),
    "container.hook(when=)": lambda made: Container().hook(App, print, when=made),
    **{
        f"ConfigService.{each}": _extends(ConfigService, each)
        for each in ("get", "set", "register", "names", "schema", "parse", "take")
    },
}


@pytest.mark.parametrize("what", NEVER)
def test_an_async_one_is_refused_where_nobody_waits(what):
    def plain(*_: Any) -> Any: ...
    async def waits(*_: Any) -> Any: ...

    NEVER[what](plain)
    with pytest.raises(TypeError, match=r"is async, and it is called without waiting"):
        NEVER[what](waits)


def test_what_is_async_is_seen_through_what_is_around_it():
    import functools

    async def waits() -> None: ...

    @functools.wraps(waits)
    def around() -> Any:
        return waits()

    class Calls:
        async def __call__(self) -> None: ...

    for each in (waits, around, functools.partial(waits), Calls(), Calls().__call__):
        assert is_async(each)
    for other in (print, Calls, None, lambda: waits()):
        assert not is_async(other)


# --- A worker in a thread -------------------------------------------------------------


def loop(function: Any, **given: Any) -> Loop:
    function.__qualname__ = function.__name__
    return Loop(Container(), function, function.__name__, **given)


async def until(so: Any) -> None:
    async with asyncio.timeout(20):
        while not so():
            await asyncio.sleep(0.001)


async def test_everything_else_goes_on_and_stopping_finishes_the_round():
    begun, may_end, seen = threading.Event(), threading.Event(), []
    who: ContextVar[str] = ContextVar("who", default="nobody")
    who.set("ann")

    def poll() -> None:
        seen.append((threading.current_thread() is threading.main_thread(), who.get()))
        begun.set()
        may_end.wait(20)
        seen.append("finished")

    worker = loop(poll, every=60)
    await worker.start()
    await until(begun.is_set)  # which a loop that is held up never comes to
    stops = asyncio.create_task(worker.stop())
    await asyncio.sleep(0.02)
    assert not stops.done() and worker.running
    may_end.set()
    await stops
    assert seen == [(False, "nobody"), "finished"]  # nothing of who started it


async def test_its_needs_are_built_on_the_loop(make):
    app, module = make("""
        IT = threading.local()
        @provide(lifetime="transient")
        def thing() -> Thing:
            asyncio.get_running_loop(); IT.made = True
            return Thing()
        @worker(every=60)
        def poll(thing: Thing, run: Run):
            SEEN.append(hasattr(IT, "made")); run.stop()
        @command
        async def go(workers: Workers): await workers.run()
    """)
    assert await app.run_async("go") == 0
    assert module.SEEN == [False]


@pytest.mark.parametrize("error", [ValueError("no"), StopIteration(), SystemExit(3)])
async def test_an_error_of_the_round(caplog, error):
    rounds = []

    def poll() -> None:
        rounds.append(1)
        if len(rounds) == 1:
            raise error

    worker = loop(poll, every=0.001)
    await worker.start()
    if isinstance(error, SystemExit):
        await until(lambda: not worker.running)
        assert isinstance(worker._error, SystemExit)
        return
    await until(lambda: len(rounds) > 2)
    await worker.stop()
    (failed,) = [each for each in caplog.records if "failed" in each.getMessage()]
    assert failed.exc_info
    assert "in poll" in caplog.text


@pytest.mark.parametrize("given", [{"every": 60, "finish": False}, {}])
async def test_a_round_that_may_be_cut_is_left_in_its_thread(caplog, given):
    begun, may_end = threading.Event(), threading.Event()

    def hangs() -> None:
        begun.set()
        may_end.wait(20)
        raise ValueError("too late")

    worker = loop(hangs, **given)
    await worker.start()
    await until(begun.is_set)
    await worker.stop()
    assert not worker.running and not may_end.is_set()
    assert "a round of the worker hangs goes on in its thread" in caplog.text
    may_end.set()
    await until(lambda: "failed, after nobody waited for it" in caplog.text)


async def test_a_class_whose_work_is_not_async_says_how_it_ends():
    class Digs(Worker):
        def __init__(self) -> None:
            self.told, self.begun = threading.Event(), threading.Event()

        def work(self) -> None:
            self.begun.set()
            self.told.wait(20)

        def end(self) -> None:
            self.told.set()

    digs = Digs()
    await digs.start()
    await until(digs.begun.is_set)
    await digs.stop()
    assert not digs.running and digs._error is None


async def test_what_it_hands_on_is_awaited_on_the_loop():
    async def waits() -> Any:
        return threading.current_thread()

    assert await beside(lambda: waits(), "it") is threading.current_thread()


PROCESS = """
import threading, time
from kubed.core import App, Workers, before, command, worker
@worker(every=60{more})
def hangs(): print("begun", flush=True); BEGUN.set(); time.sleep(600)
BEGUN = threading.Event()
@command
async def go(workers: Workers):
    import asyncio
    await workers.start("hangs")
    while not BEGUN.is_set(): await asyncio.sleep(0.001)
@command
async def stop(workers: Workers): await workers.stop_all()
app = App("acme", version="1", autoload=False)
app.run("go")
{then}
"""


@pytest.mark.parametrize(
    ("more", "then", "code", "said"),
    [
        (", finish=False", "app.run('stop')", 0, "goes on in its thread"),
        ("", "", 1, "the worker hangs still runs"),
        (
            "",
            "import os, signal\n"
            "def kill():\n"
            "    while True: os.kill(os.getpid(), signal.SIGTERM); time.sleep(0.3)\n"
            "@before('stop')\n"
            "def soon(): threading.Thread(target=kill, daemon=True).start()\n"
            "while True: app.run('stop')",
            128 + 15,
            "",
        ),
    ],
)
def test_a_process_ends_though_a_round_hangs(tmp_path, more, then, code, said):
    (tmp_path / "acme.py").write_text(PROCESS.format(more=more, then=then))
    done = subprocess.run(
        [sys.executable, "acme.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (done.returncode, done.stdout) == (code, "begun\n"), done.stderr
    assert said in done.stderr


# --- config.get -----------------------------------------------------------------------

VAULT = """
@provide
DEF vault() -> Thing: SEEN.append("vault"); return Thing()
@reference("op")
def op(uri, vault: Thing): SEEN.append(uri); return f"{uri} {len(SEEN)}"
setting("one", SecretStr)
setting("two", SecretStr, default="")
"""


@pytest.fixture
def vault(make, monkeypatch):
    monkeypatch.setenv("ONE", "op://a")

    def made(form: str = "def", more: str = "") -> tuple[App, Any]:
        source = "from kubed.core import SecretStr\n" + VAULT.replace("DEF", form)
        return make(source + more)

    return made


def test_get_waits_for_nothing_when_nothing_has_to_be(vault):
    app, module = vault()
    one = app.config.get("one")
    assert one.get_secret_value() == "op://a 2"
    assert app.config.one is one and module.SEEN == ["vault", "op://a"]
    assert app._runner is None  # no loop was made for it


async def test_it_is_asked_again_as_any_other(vault):
    from kubed.core import Setting

    app, _ = vault()
    one = app.config.get("one")
    await (await app.container.get(Setting, "one")).resolve()
    assert one.get_secret_value() == "op://a 3"


async def test_get_says_so_when_what_it_needs_is_async(vault):
    app, module = vault("async def")
    with pytest.raises(Missing, match=r"await config.resolve\('one'\) first"):
        app.config.get("one")
    assert module.SEEN == []
    assert (await app.config.resolve("one")).get_secret_value() == "op://a 2"
    assert app.config.get("one").get_secret_value() == "op://a 2"


async def test_nobody_is_asked_when_one_of_them_is_async(vault, monkeypatch):
    more = """
@reference("http")
async def http(uri): SEEN.append(uri); return "h"
@reference("hands")
def hands(uri): return http(uri)
@setting("pair")
class Pair:
    a: SecretStr = setting(default="")
    b: SecretStr = setting(default="")
"""
    monkeypatch.setenv("PAIR_A", "op://a")
    for scheme in ("http", "hands"):
        monkeypatch.setenv("PAIR_B", f"{scheme}://b")
        app, module = vault(more=more)
        with pytest.raises(Missing, match="has to be waited for"):
            app.config.get("pair")
        pair = await app.config.resolve("pair")
        assert pair.b.get_secret_value() == "h"
        assert module.SEEN.count(f"{scheme}://b") == 1
        if scheme == "http":
            assert module.SEEN.count("op://a") == 1


def test_what_is_not_there_and_a_loop_are_said(vault):
    app, _ = vault(
        more="from kubed.core import NotFound\n@reference('no')\n"
        "def no(uri): raise NotFound('no such item')\n"
        "@reference('loop')\ndef around(uri, one: Setting[SecretStr]): ...\n"
    )
    import os

    os.environ["ONE"] = "no://x"  # the fixture puts it back
    with pytest.raises(Exception, match="no such item"):
        app.config.get("one")
    os.environ["ONE"] = "loop://x"
    with pytest.raises(Exception, match="is a cycle"):
        app.config.get("one")
