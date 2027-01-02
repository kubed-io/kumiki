"""The commands of ``ServerModule``: which are there, and what an app makes of them
(SYS-19)."""

from __future__ import annotations

import itertools
import sys
import textwrap

import pytest
from app_ends import again

from kubed.core import App, Command, KubedError, KubedModule
from kubed.core.errors import Missing
from kubed.server import Server, ServerModule

pytestmark = pytest.mark.unit

NUMBERS = itertools.count()  # a test can have more than one app
OURS = ["schema", "serve", "start", "stop", "validate"]

HEAD = """
from __future__ import annotations
import asyncio, sys
from typing import Annotated
from kubed.core import *
from kubed.core import App, Field
from kubed.server import Server, ServerModule, server
SEEN = []
class Lines(Server):
    "Has nothing to do once it has started."
    async def start(self): SEEN.append(type(self).__name__)
    async def stop(self): SEEN.append("stop")
    async def ended(self): ...
"""
MINE = "@server\nclass Mine(Lines): ...\n"


@pytest.fixture
def make(written):
    def made(*sources: str, plug: str = "", load: bool = True):
        if plug:
            head = HEAD + "class Plug(KubedModule): ...\n"
            written.load("plug", head + textwrap.dedent(plug))
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        name = f"acme_app{next(NUMBERS)}.main"
        module = written.load(name, source)
        app = App("acme", file=name, version="1", autoload=False)
        if load:
            app.load(ServerModule)
        if plug:
            app.load(sys.modules["plug"].Plug)
        return app, module

    return made


def helped(app, capsys, *words: str) -> str:
    app.run(*words, "--help")
    return capsys.readouterr().out


# -- which there are -------------------------------------------------------------------


def test_they_are_there_once_the_module_is_loaded_and_for_no_other_reason(make, capsys):
    app, _ = make(MINE, load=False)
    assert app.container.names(Command) == ["schema", "validate"]
    assert app.load("server") is app.container.values[ServerModule]
    assert sorted(app.container.names(Command)) == OURS
    app, module = make()
    said = helped(app, capsys)
    assert "  serve     Answers until it is told to stop\n" in said
    assert "  start     Answers from then on, and returns\n" in said
    assert "Or until it has nobody left" in helped(app, capsys, "serve")
    assert module.SEEN == []


@pytest.mark.parametrize("name", ["start", "stop", "serve"])
def test_without_a_server_it_is_the_error_for_any_need(make, name):
    app, _ = make()
    with pytest.raises(KubedError, match=rf"{name} needs 'server'.* with @provide"):
        app.run(name)
    app, _ = make(plug="@server\ndef none() -> Server | None: return None")
    said = rf"{name} needs a Server, and there is none: plug\.none .* gives none here"
    with pytest.raises(KubedError, match=said):
        app.run(name)


@pytest.mark.parametrize("none", ["", "@server\ndef none() -> Server | None: ..."])
def test_a_server_that_is_only_a_service_is_told_what_to_write(make, none):
    app, _ = make(MINE.replace("@server", "@service"), plug=none)
    said = r"Mine extends it, .* write @provide\(symbol=Server\) above it, not @service"
    with pytest.raises(KubedError, match=said):
        app.run("start")


def test_each_is_replaced_renamed_removed_and_hooked_as_any_other(make, capsys):
    app, module = make(
        MINE,
        """
        move(Command, "serve", "breakfast")
        remove(Command, "start")
        @hook("command:breakfast:before")
        def first(): SEEN.append("before")
        @hook("command:breakfast:after")
        def last(): SEEN.append("after")
        @command
        async def stop(server: Server): SEEN.append("own")
        """,
    )
    there = ["breakfast", "schema", "stop", "validate"]
    assert sorted(app.container.names(Command)) == there
    assert [app.run("breakfast"), app.run("stop")] == [0, 0]
    assert module.SEEN == ["before", "Mine", "after", "own"]
    with pytest.raises(Missing, match="no command 'start'"):
        app.run("start")


@pytest.mark.parametrize("first", ["change", "load"])
@pytest.mark.parametrize("name", ["start", "stop", "serve"])
def test_a_change_for_one_app_holds_before_and_after_the_load(make, name, first):
    def change(app):
        app.container.move(Command, name, "other")

    def remove(app):
        app.container.remove(Command, name)

    for does, left in (change, ["other"]), (remove, []):
        app, _ = make(MINE, load=False)
        steps = [
            lambda app=app, does=does: does(app),
            lambda app=app: app.load("server"),
        ]
        for step in steps if first == "change" else steps[::-1]:
            step()
        rest = [each for each in OURS if each != name]
        assert sorted(app.container.names(Command)) == sorted([*rest, *left])


def test_a_module_that_comes_late_brings_its_server(make, written):
    late = HEAD + "class Late(KubedModule): ...\n" + MINE
    written.load("late", late)
    app, module = make(
        '@hook("command:serve:before")\ndef bring(modules: Modules):\n'
        "    import late; modules.load(late.Late)\n"
    )
    assert app.run("serve") == 0
    assert (module.SEEN, sys.modules["late"].SEEN) == ([], ["Mine"])


def test_a_class_of_the_apps_can_have_commands_too(make, capsys):
    app, _ = make("""
        @server
        class Mine(Lines):
            def __init__(self, size: Annotated[int, Field(arg="--size")] = 1):
                self.size = size
            @command
            def check(self): return f"fine {self.size}"
    """)
    assert app.run("check", "--size", "3") == 0
    assert capsys.readouterr().out == "fine 3\n"


# -- the app's own ---------------------------------------------------------------------


def test_an_own_serve_has_all_that_goes_around_it_by_the_module(make, caplog):
    own = """
    @command
    async def serve(server: Server, module: ServerModule):
        SEEN.append("before")
        await module.serve(server)
        SEEN.append("after")
    """
    caplog.set_level("INFO", logger="kubed.core")
    app, module = make(MINE, own)
    assert app.run("serve") == 0
    assert module.SEEN == ["before", "Mine", "after"]
    assert "acme 1 serves Mine" in caplog.messages
    app, module = make(own, plug=MINE)  # wherever the server is from
    assert app.run("serve") == 0
    assert module.SEEN == ["before", "after"]
    assert sys.modules["plug"].SEEN == ["Mine"]


def test_one_that_calls_the_server_itself_gets_just_that(make, caplog):
    caplog.set_level("INFO", logger="kubed.core")
    app, module = make(
        MINE,
        """
        @command("end-it")
        async def end_it(server: Server): await server.stop()
        @command
        async def begin(server: Server): await server.start()
        """,
    )
    assert [app.run("begin"), app.run("end-it")] == [0, 0]
    assert module.SEEN == ["Mine", "stop"]
    assert not caplog.messages


def test_a_command_or_a_hook_gets_one_and_calls_it_with_its_hooks(make):
    app, module = make("""
        @server
        class Mine(Lines):
            async def ended(self): await asyncio.Event().wait()
        @hook("command:stop:before")
        def first(): SEEN.append("before")
        @command
        async def work(start: Command):
            await start()
            SEEN.append("work")
        @hook("command:work:after")
        async def ends(stop: Command): await stop()
        @hook("server:draining")
        def draining(): SEEN.append("draining")
    """)
    assert app.run("work") == 0
    assert module.SEEN == ["Mine", "work", "before", "draining", "stop"]


# -- several ---------------------------------------------------------------------------

TWO = '@server("one")\nclass One(Lines): ...\n'
TWO += '@server("two")\ndef two() -> Server: return Lines()\n'


@pytest.mark.parametrize("where", ["app", "module", "each"])
def test_of_several_it_is_the_default_or_an_error(make, capsys, where):
    one, two = TWO.split("@server", 2)[1:]
    sources = {
        "app": (TWO, ""),
        "module": ("", TWO),
        "each": ("@server" + one, "@server" + two),
    }[where]
    app, module = make(sources[0], plug=sources[1] or "...")
    assert helped(app, capsys).count("  serve ") == 1
    with pytest.raises(KubedError, match=r"could be any of several: .*'one', 'two'"):
        app.run("serve")
    app = again(app)
    app.container.set_default(Server, "two")
    assert app.run("serve") == 0
    assert [*module.SEEN, *sys.modules["plug"].SEEN] == ["Lines"]


def test_one_that_replaces_a_modules(make):
    app, module = make(MINE, plug=MINE)
    assert app.run("serve") == 0
    assert (module.SEEN, sys.modules["plug"].SEEN) == (["Mine"], [])


def test_two_at_once_stop_together(make):
    app, module = make("""
        class Waits(Lines):
            async def ended(self): await asyncio.Event().wait()
            async def stop(self): SEEN.append(f"no {type(self).__name__}")
        @server("one")
        class One(Waits): ...
        @server("two")
        class Two(Waits): ...
        @command
        async def both(
            one: Annotated[Server, Label("one")],
            two: Annotated[Server, Label("two")],
            module: ServerModule,
            run: Run,
        ):
            async with asyncio.TaskGroup() as group:
                group.create_task(module.serve(one))
                group.create_task(module.serve(two))
                asyncio.get_running_loop().call_later(0.02, run.stop)
    """)
    assert app.run("both") == 0
    assert sorted(module.SEEN) == ["One", "Two", "no One", "no Two"]


def test_what_has_the_decorator_has_to_be_one(make):
    with pytest.raises(TypeError, match="Plain has @server, and doesn't extend Server"):
        make("@server\nclass Plain: ...")


def test_what_the_module_is():
    assert issubclass(ServerModule, KubedModule)
    assert Server.__abstractmethods__ == {"start", "stop"}
