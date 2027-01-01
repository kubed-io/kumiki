"""``serve`` is the server's own method, and a command as any other (SYS-19)."""

from __future__ import annotations

import itertools
import signal
import subprocess
import sys
import textwrap
import time

import pytest
from app_ends import again

from kubed.core import App, Command, KubedError

pytestmark = pytest.mark.unit

NUMBERS = itertools.count()  # a test can have more than one app

HEAD = """
from __future__ import annotations
import asyncio, sys
from abc import abstractmethod
from typing import Annotated
from kubed.core import *
from kubed.core import App, Field
SEEN = []
class Lines(Server):
    async def serve(self): SEEN.append(type(self).__name__)
    async def stop(self): ...
"""
MINE = "@provide(symbol=Server)\nclass Mine(Lines): ...\n"


@pytest.fixture
def make(written):
    def made(*sources: str, plug: str = ""):
        if plug:
            head = HEAD + "class Plug(KubedModule): ...\n"
            written.load("plug", head + textwrap.dedent(plug))
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        name = f"acme_app{next(NUMBERS)}.main"
        module = written.load(name, source)
        app = App("acme", file=name, version="1", autoload=False)
        if plug:
            app.load(sys.modules["plug"].Plug)
        return app, module

    return made


def helped(app, capsys, *words: str) -> str:
    app.run(*words, "--help")
    return capsys.readouterr().out


# -- which command there is ------------------------------------------------------------


def test_it_is_there_once_there_is_a_server(make, capsys):
    app, _ = make()
    assert app.container.names(Command) == ["schema"]
    app, module = make(MINE)
    assert "  serve   Answers until it is told to stop\n" in helped(app, capsys)
    assert "Or until it has nobody left" in helped(app, capsys, "serve")
    assert app.run("serve") == 0
    assert module.SEEN == ["Mine"]


def test_it_is_any_name_that_it_was_given(make, capsys):
    app, module = make(
        MINE,
        """
        move(Command, "serve", "breakfast")
        @after("breakfast")
        def told(): SEEN.append("after")
        """,
    )
    assert app.container.names(Command) == ["breakfast", "schema"]
    assert app.run("breakfast") == 0
    assert module.SEEN == ["Mine", "after"]


def test_a_class_can_call_it_otherwise_and_have_more(make, capsys):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            def __init__(self, size: Annotated[int, Field(arg="--size")] = 1):
                self.size = size
            @command("up")
            async def serve(self):
                "Is up."
                SEEN.append(self.size)
                await super().serve()
            @command
            def check(self): return "fine"
    """)
    assert sorted(app.container.names(Command)) == ["check", "schema", "up"]
    assert "--size NUMBER" in helped(app, capsys, "up")
    assert app.run("up", "--size", "3") == 0
    assert module.SEEN == [3, "Mine"]  # its base's is a part of its own


def test_the_apps_own_goes_before_it_wherever_the_server_is_from(make):
    own = """
    @command
    async def serve(server: Server):
        SEEN.append("before")
        await server.serve()
        SEEN.append("after")
    """
    app, module = make(MINE, own)
    assert app.run("serve") == 0
    assert module.SEEN == ["before", "Mine", "after"]
    app, module = make(own, plug=MINE)
    assert app.run("serve") == 0
    assert module.SEEN == ["before", "after"]
    assert sys.modules["plug"].SEEN == ["Mine"]


TWO = """
@provide(symbol=Annotated[Server, Label("one")])
class One(Lines): ...
@provide(symbol=Annotated[Server, Label("two")])
def two() -> Server: return Lines()
"""


@pytest.mark.parametrize("where", ["app", "module", "each"])
def test_of_several_it_is_the_default_or_an_error(make, capsys, where):
    one, two = TWO.split("@provide", 2)[1:]
    sources = {
        "app": (TWO, ""),
        "module": ("", TWO),
        "each": ("@provide" + one, "@provide" + two),
    }[where]
    app, module = make(sources[0], plug=sources[1] or "...")
    assert helped(app, capsys).count("  serve ") == 1
    with pytest.raises(KubedError, match=r"could be any of several: .*'one', 'two'"):
        app.run("serve")
    app = again(app)
    app.container.set_default(module.Server, "two")
    assert app.run("serve") == 0
    seen = [*module.SEEN, *sys.modules["plug"].SEEN]
    assert seen == ["Lines"]


def test_one_that_replaces_a_modules(make):
    app, module = make(MINE, plug=MINE)
    assert app.run("serve") == 0
    assert (module.SEEN, sys.modules["plug"].SEEN) == (["Mine"], [])


def test_with_nothing_to_serve_it_says_so_to_whoever_needs_one(make, capsys):
    app, module = make(
        """
        @command
        async def mine(server: Server): await server.serve()
        @command
        async def maybe(server: Server | None): SEEN.append(server)
        """,
        plug="@provide(symbol=Server)\ndef server() -> Server | None: return None",
    )
    assert "  serve " in helped(app, capsys)
    with pytest.raises(
        KubedError, match=r"nothing to serve: .*plug\.server.* gives none"
    ):
        app.run("serve")
    with pytest.raises(KubedError, match=r"^mine needs a Server, and there is none"):
        app.run("mine")
    assert app.run("maybe") == 0
    assert module.SEEN == [None]


# -- more than once --------------------------------------------------------------------


def test_each_time_there_is_a_new_one_and_everything_else_stays(make):
    app, module = make("""
        class Db: ...
        @provide
        def db() -> Db: SEEN.append("db"); return Db()
        @provide(symbol=Server)
        class Mine(Lines):
            def __init__(self, db: Db): SEEN.append("made")
    """)
    assert app.run("serve") == app.run("serve") == 0
    assert module.SEEN == ["db", "made", "Mine", "made", "Mine"]


def test_one_that_somebody_kept_serves_once(make):
    app, _ = make(
        MINE,
        """
        @service
        class Flow:
            def __init__(self, server: Server): self.server = server
            @command
            async def go(self): await self.server.serve()
        """,
    )
    assert app.run("go") == 0
    with pytest.raises(RuntimeError, match="Mine serves once"):
        app.run("go")


def test_two_at_once_stop_together(make):
    app, module = make("""
        class Waits(Server):
            def __init__(self): self.told = asyncio.Event()
            async def serve(self):
                await self.told.wait()
                SEEN.append(type(self).__name__)
            async def stop(self): self.told.set()
        @provide(symbol=Annotated[Server, Label("one")])
        class One(Waits): ...
        @provide(symbol=Annotated[Server, Label("two")])
        class Two(Waits): ...
        @command
        async def both(
            one: Annotated[Server, Label("one")],
            two: Annotated[Server, Label("two")],
            run: Run,
        ):
            async with asyncio.TaskGroup() as group:
                group.create_task(one.serve())
                group.create_task(two.serve())
                asyncio.get_running_loop().call_later(0.02, run.stop)
    """)
    assert app.run("both") == 0
    assert sorted(module.SEEN) == ["One", "Two"]


# -- an app is its commands ------------------------------------------------------------

MANY = """
import asyncio, sys
from kubed.core import *
from kubed.core import App
class Router:
    def __init__(self): print("made", flush=True)
@worker(every=0.05)
async def poll(router: Router): ...
@command
async def breakfast(workers: Workers, router: Router):
    await workers.start_all()
@provide(symbol=Server)
class Mine(Server):
    def __init__(self): self.told = asyncio.Event()
    async def serve(self): print("up", flush=True); await self.told.wait()
    async def stop(self): self.told.set()
move(Command, "serve", "hold")
@command
@after("fails")
async def nomore(workers: Workers, router: Router):
    await workers.stop_all()
    print("ended", flush=True)
@command
async def hangs(): await asyncio.sleep(60)
@command
def fails(): raise Unavailable("no")
app = App("acme", version="1", stop_within=2)
"""


def signalled(tmp_path, main: str, *at: str) -> tuple[list[str], int, str, float]:
    (tmp_path / "acme.py").write_text(MANY + textwrap.dedent(main))
    line = [sys.executable, "acme.py"]
    pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
    said, left, since = [], list(at), 0.0
    with subprocess.Popen(line, cwd=tmp_path, **pipes) as process:
        for text in process.stdout:
            said.append(text.strip())
            if left and said[-1] == left[0]:
                left.pop(0)
                process.send_signal(signal.SIGTERM)
                since = since or time.monotonic()
        err = process.stderr.read()
    return said, process.returncode, err, time.monotonic() - since


def test_what_one_command_made_is_there_for_the_next(tmp_path):
    main = "for each in ('breakfast', 'hold', 'nomore'): code = app.run(each)\n"
    main += "sys.exit(code)"
    said, code, err, _ = signalled(tmp_path, main, "up")
    assert (said, code) == (["made", "up", "ended"], 0)
    assert "stopping Mine: on SIGTERM" in err
    assert err.index("stopped Mine") < err.index("the worker poll has stopped")


def test_one_function_is_a_command_and_a_hook(tmp_path):
    main = """
    app.run("breakfast")
    try: app.run("fails")
    except KubedError as error: sys.exit(app.report(error))
    """
    said, code, err, _ = signalled(tmp_path, main)
    assert (said, code) == (["made", "ended"], 1)
    assert "CRITICAL" not in err


def test_after_a_signal_all_that_follows_has_what_is_left_of_the_time(tmp_path):
    """And nothing is served any more."""
    main = """
    app.run("breakfast")
    app.run("hold")
    try: app.run("hangs")
    except TimeoutError as error: print(error, flush=True)
    app.run("hold")
    sys.exit(app.run("nomore"))
    """
    said, code, _, took = signalled(tmp_path, main, "up")
    late = "acme took too long after it was told to stop"
    assert (said, code) == (["made", "up", late, "ended"], 0)
    assert 1 < took < 2


def test_a_second_signal_ends_it_at_once_whatever_runs_by_then(tmp_path):
    main = """
    app.run("hold")
    print("next", flush=True)
    app.run("hangs")
    """
    said, code, _, took = signalled(tmp_path, main, "up", "next")
    assert said == ["up", "next"]
    assert code in (128 + signal.SIGTERM, -signal.SIGTERM)
    assert took < 1


def test_it_has_a_loop_of_its_own(make):
    app, _ = make("""
        @command
        async def go(app: App): app.run("other")
        @command
        async def outside(): ...
    """)
    with pytest.raises(RuntimeError, match="acme is running already"):
        app.run("go")

    async def inside() -> None:
        app.run("outside")

    import asyncio

    with pytest.raises(RuntimeError, match="an event loop of its own"):
        asyncio.run(inside())
    assert app.run("outside") == 0
