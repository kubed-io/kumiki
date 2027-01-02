"""What runs commands looks for hooks before and after each, and an app for its own."""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap
import traceback

import pytest

from kubed.core import App, Command

pytestmark = pytest.mark.unit

HEAD = """
import asyncio
from contextvars import ContextVar
from time import monotonic
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
"""


@pytest.fixture
def make(written):
    def made(source: str, plug: str = ""):
        load = written.load("plug", HEAD + textwrap.dedent(plug))
        module = written.load("shop.main", HEAD + textwrap.dedent(source))
        app = App("shop", file="shop.main", version="1", autoload=False, args=[])
        if plug:
            load.SEEN = module.SEEN
            app.load(load.Plug)
        return app, module

    return made


# -- what goes in and what comes out ---------------------------------------------------


def test_a_hook_changes_what_goes_in_and_what_comes_out(make, capsys):
    app, _ = make("""
        @command
        def say(word: Annotated[str, Field(arg="word")], end="!"): return word + end
        @hook("command:say:before")
        def louder(call): call.given["word"] = call.given["word"].upper()
        @hook("command:say:before")
        def another(call: Call): return Call(call.command, {**call.given, "end": "?"})
        @hook("command", "say", "after")
        def twice(result): return result * 2
        @hook("command:*:after")
        def nothing(result: str): ...
    """)
    assert app.run("say", "hey") == 0  # from the line
    assert app.run("say", word="you") == 0  # and given
    assert capsys.readouterr().out == "HEY?HEY?\nYOU?YOU?\n"


def test_a_hook_can_give_a_need_in_the_place_of_the_containers(make):
    app, module = make("""
        class Db: name = "real"
        class Fake(Db): name = "fake"
        @command
        def ask(db: Db): SEEN.append(db.name)
        @hook("command:ask:before")
        def faked(call): call.given["db"] = Fake()
    """)
    app.run("ask")
    assert module.SEEN == ["fake"]


def test_what_a_hook_before_gives_has_to_be_a_call(make):
    app, _ = make("""
        @command
        def go(): SEEN.append("go")
        @hook("command:go:before")
        def wrong(call): return "go on"
    """)
    with pytest.raises(TypeError, match="a hook before go gave 'go on', and no Call"):
        app.run("go")


def test_two_functions_time_every_command(make):
    app, module = make("""
        AT = ContextVar("at")
        @hook("command:*:before")
        def begin(call): AT.set((call.command, monotonic()))
        @hook("command:*:after")
        def end():
            name, at = AT.get()
            SEEN.append((name, round(monotonic() - at, 1)))
        @command
        async def short(): await asyncio.sleep(0.1)
        @command
        async def long(): await asyncio.sleep(0.3)
        @command
        async def both(short: Command, long: Command):
            await asyncio.gather(short(), long())
    """)
    app.run("both")
    assert module.SEEN == [("short", 0.1), ("long", 0.3), ("both", 0.3)]


# -- one that fails --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad", "called"),
    [
        ("first", ["first"]),
        ("go", ["first", "second", "go"]),
        ("last", ["first", "second", "go", "last"]),
        ("", ["first", "second", "go", "last", "end"]),
    ],
)
async def test_the_first_error_ends_it_and_is_the_same_wherever_it_is_caught(
    make, bad, called
):
    app, module = make(f"""
        class RabbitDown(Unavailable): ...
        def does(name):
            SEEN.append(name)
            if name == {bad!r}: raise RabbitDown(name)
        @command
        def go(): does("go")
        @hook("command:go:before")
        def first(): does("first")
        @hook("command:go:before")
        async def second(): does("second")
        @hook("command:go:after")
        async def last(): does("last")
        @hook("command:go:after")
        def end(): does("end")
        @command
        async def doitall(go: Command):
            try: await go()
            except RabbitDown as error: return SEEN.append(error)
    """)
    await app.run_async("doitall")
    if not bad:
        assert called == module.SEEN
        return
    *seen, error = module.SEEN
    assert seen == called
    module.SEEN.clear()
    with pytest.raises(module.RabbitDown) as raised:
        await app.run_async("go")
    for each in (error, raised.value):
        assert type(each) is module.RabbitDown  # and no group of it
        names = [frame.name for frame in traceback.extract_tb(each.__traceback__)]
        assert names[-2:] == [bad, "does"]


# -- which, and in what order ----------------------------------------------------------


def test_the_modules_go_before_the_apps_as_they_are_written(make):
    plug = """
        class Plug(KubedModule):
            @hook("command:*:before")
            def method(self): SEEN.append("method")
        @hook("command:go:before")
        def same(): SEEN.append("the module's")
    """
    app, module = make(
        """
        @hook("command:go:before")
        def same(): SEEN.append("the app's")
        @hook("command:*:before")
        def always(): SEEN.append("always")
        @command
        def go(): SEEN.append("go")
        """,
        plug,
    )
    app.run("go")
    assert module.SEEN == ["method", "the module's", "the app's", "always", "go"]


def test_one_that_loads_a_module_brings_more_for_the_same_command(make):
    app, module = make("""
        class Late(KubedModule):
            @hook("command:go:before")
            def brought(self): SEEN.append("brought")
            @hook("command:go:after")
            def ended(self): SEEN.append("ended")
        @hook("command:go:before")
        def bring(modules: Modules): SEEN.append("bring"); modules.load(Late)
        @command
        def go(): SEEN.append("go")
    """)
    for _ in range(2):
        app.run("go")
        assert sorted(module.SEEN[:-2]) == ["bring", "brought"]
        assert module.SEEN[-2:] == ["go", "ended"]
        module.SEEN.clear()


def test_a_command_of_a_module_can_be_moved_to_two_words(make):
    app, module = make(
        """
        move(Command, "serve", "shop open_it")
        @hook("command:shop open_it:before")
        def new(): SEEN.append("new")
        """,
        """
        class Plug(KubedModule):
            @command
            def serve(self): SEEN.append("serves")
        @hook("command:serve:before")
        def old(): SEEN.append("old")
        """,
    )
    app.run("shop", "open_it")
    assert module.SEEN == ["old", "new", "serves"]


async def test_something_that_is_registered_later_is_called(make):
    app, module = make("@command\ndef go(): SEEN.append('go')")
    go = await app.container.get(Command, "go")
    await go()
    exec("@hook('command:go:before')\ndef late(): SEEN.append('late')", vars(module))
    await go()
    assert module.SEEN == ["go", "late", "go"]


# -- an app's own ----------------------------------------------------------------------


@pytest.mark.parametrize("how", ["run", "all"])
def test_an_app_tells_something_of_its_own(make, how):
    app, module = make(f"""
        class Order:
            def __init__(self, number=0): self.number = number
        class Post:
            def send(self, what): SEEN.append(what)
        @hook("order:placed")
        async def mail(order: Order, post: Post):
            await asyncio.sleep(0.1)
            post.send(("mail", order.number))
        @hook("order:placed")
        async def stock(order): await asyncio.sleep(0.05); SEEN.append("stock")
        @command
        async def buy(hooks: Hooks): await hooks.{how}("order:placed", Order(42))
    """)
    app.run("buy")
    expected = [("mail", 42), "stock"]
    assert (expected if how == "run" else expected[::-1]) == module.SEEN


# -- one app in three ways -------------------------------------------------------------

SHOP = """
import asyncio, os, sys
from kubed.core import *
from kubed.core import App
def say(what): print(what, flush=True)
class RabbitDown(Unavailable): ...
@hook("command:start:before")
async def check_rabbit():
    if sys.argv[1] == "down": raise RabbitDown("rabbit doesn't answer")
@worker(every=0.05)
async def tick(): ...
@command
async def setup(workers: Workers): await workers.start("tick"); say("setup")
@command
async def start(run: Run):
    async def work():
        say("up")
        if sys.argv[1] == "bug": raise KeyError("a bug")
        await asyncio.Event().wait()
    await run.hold(work)
    say("finished")
@hook("command:start:after")
def told(): say("after")
@command
def offline(): say("offline")
@command
async def close(workers: Workers): await workers.stop_all(); say("closed")
PHASES = setting("phases", default=["setup", "start"])
"""
WAYS = {
    "main": """
        app = App("shop", version="1", args=[])
        try: app.run("setup"); app.run("start")
        except RabbitDown: app.run("offline")
        finally: app.run("close")
    """,
    "phases": """
        app = App("shop", version="1", args=[])
        try:
            for phase in app.config.phases: app.run(phase)
        except RabbitDown: app.run("offline")
        finally: app.run("close")
    """,
    "a command": """
        @command
        async def doitall(setup: Command, start: Command, offline: Command, close: Command):
            try: await setup(); await start()
            except RabbitDown: await offline()
            finally: await close()
        App("shop", version="1", args=[]).run("doitall")
    """,
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize(
    ("what", "says", "code"),
    [
        ("down", ["setup", "offline", "closed"], 0),
        ("bug", ["setup", "up", "closed"], 1),
        ("stop", ["setup", "up", "finished", "after", "closed"], 0),
    ],
)
def test_one_app_in_three_ways_ends_the_same(tmp_path, way, what, says, code):
    (tmp_path / "shop.py").write_text(SHOP + textwrap.dedent(WAYS[way]))
    with subprocess.Popen(
        [sys.executable, "shop.py", what], cwd=tmp_path, stdout=-1, stderr=-1, text=True
    ) as process:
        said = []
        for line in process.stdout:
            said.append(line.strip())
            if said[-1] == "up" and what == "stop":
                process.send_signal(signal.SIGTERM)
        error = process.stderr.read()
    assert (said, process.returncode) == (says, code)
    assert ("KeyError: 'a bug'" in error) is (what == "bug")
    assert "ExceptionGroup" not in error
