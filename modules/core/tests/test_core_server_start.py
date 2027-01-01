"""A server's ``start`` and ``stop``, beside ``serve``, which is the two with a wait
between them (SYS-19)."""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap

import pytest

from kubed.core import App, Command, KubedError, Unavailable

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, contextvars, sys, time
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
class Lines(Server):
    "Writes the two, and nothing else."
    def __init__(self): self.told = asyncio.Event(); SEEN.append("made")
    async def serve(self):
        SEEN.append("up"); await self.told.wait(); SEEN.append("down")
    async def stop(self): self.told.set()
@command
async def work(): await asyncio.sleep(0.02); SEEN.append("work")
"""
MINE = "@provide(symbol=Server)\nclass Mine(Lines): ...\n"
DIES = """
@provide(symbol=Server)
class Mine(Lines):
    async def serve(self):
        SEEN.append("up")
        await asyncio.sleep(0.01)
        raise Unavailable("it is gone")
"""


@pytest.fixture
def make(written):
    def made(*sources: str):
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        module = written.load("acme_app.main", source)
        app = App("acme", file="acme_app.main", version="1", autoload=False)
        return app, module

    return made


# -- as commands -----------------------------------------------------------------------


def test_one_server_from_start_to_stop_whatever_runs_between(make, caplog):
    app, module = make(MINE)
    caplog.set_level("INFO", logger="kubed.core")
    for each in ("start", "start", "work", "work", "stop", "stop"):
        assert app.run(each) == 0
    # The second stop finds none, and the one that is made for it takes nothing.
    assert module.SEEN == ["made", "up", "work", "work", "down", "made"]
    serves, stopping, stopped = caplog.messages
    assert serves == "acme 1 serves Mine"
    assert stopping == "stopping Mine: it was told to"
    assert stopped.startswith("stopped Mine, after")
    module.SEEN.clear()
    assert [app.run(each) for each in ("start", "stop", "start", "stop")] == [0] * 4
    assert module.SEEN == ["up", "down", "made", "up", "down"]


def test_an_app_without_a_server_has_none_of_them(make):
    app, _ = make()
    assert sorted(app.container.names(Command)) == ["schema", "validate", "work"]


def test_each_is_replaced_renamed_removed_and_hooked_as_any_other(make, capsys):
    app, module = make(
        MINE,
        """
        move(Command, "start", "open")
        remove(Command, "serve")
        @before("open")
        def first(): SEEN.append("before")
        @after("stop")
        def last(): SEEN.append("after")
        @command
        async def stop(server: Server):
            SEEN.append("own")
            await server.stop()
        """,
    )
    app.run("--help")
    said = capsys.readouterr().out
    assert "  open      Answers from then on, and returns\n" in said
    assert "  serve " not in said
    assert [app.run("open"), app.run("stop")] == [0, 0]
    assert module.SEEN == ["before", "made", "up", "own", "down", "after"]


def test_serve_holds_one_that_was_started(make, caplog):
    app, module = make(
        MINE,
        """
        @before("serve")
        async def soon(run: Run): asyncio.get_running_loop().call_later(0.03, run.stop)
        """,
    )
    caplog.set_level("INFO", logger="kubed.core")
    assert [app.run("start"), app.run("serve"), app.run("work")] == [0, 0, 0]
    assert module.SEEN == ["made", "up", "down", "work"]
    assert caplog.text.count("serves Mine") == 1


def test_all_three_can_be_called_in_a_command(make):
    app, module = make(
        MINE,
        """
        @command
        async def go(server: Server, run: Run):
            await server.stop()  # it isn't started
            await server.start()
            await server.start()
            await server.stop()
            await server.stop()
            await server.start()
        """,
    )
    with pytest.raises(RuntimeError, match="Mine serves once"):
        app.run("go")
    assert module.SEEN == ["made", "up", "down"]


def test_it_has_nothing_of_whoever_started_it(make):
    app, module = make(
        """
        WHO = contextvars.ContextVar("who", default="nobody")
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self): SEEN.append(WHO.get()); await super().serve()
        @command
        async def go(server: Server): WHO.set("ann"); await server.start()
        """,
    )
    assert [app.run("go"), app.run("stop")] == [0, 0]
    assert module.SEEN == ["made", "nobody", "up", "down"]


def test_a_class_can_say_when_it_answers(make):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self):
                self.port = asyncio.Event()
                await asyncio.sleep(0.02)
                SEEN.append("port")
                self.port.set()
                await super().serve()
            async def answering(self):
                while not hasattr(self, "port"): await asyncio.sleep(0)
                await self.port.wait()
        @after("start")
        def then(): SEEN.append("started")
    """)
    assert [app.run("start"), app.run("stop")] == [0, 0]
    assert module.SEEN == ["made", "port", "up", "started", "down"]


# -- from within, and at the same time -------------------------------------------------


def test_what_it_answers_can_stop_it_and_is_finished(make, caplog):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self):
                asked = asyncio.create_task(self.ask())
                await super().serve()
                await asked
            async def ask(self):
                await self.stop()
                SEEN.append("told")
                await asyncio.sleep(0.03)
                SEEN.append("answered")
        @hook(Draining)
        async def drain(server: Server): SEEN.append("drain"); await server.stop()
    """)
    assert [app.run("start"), app.run("work"), app.run("stop")] == [0, 0, 0]
    told, ended = ["told", "drain", "down"], ["work", "answered"]
    assert ["made", "up", *told, *ended] == module.SEEN
    assert "ERROR" not in caplog.text


def test_all_who_stop_it_wait_for_the_same_end(make):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def stop(self): SEEN.append("told"); await asyncio.sleep(0.02); await super().stop()
        @command
        async def both(server: Server):
            await asyncio.gather(server.stop(), server.stop())
            SEEN.append("both")
    """)
    assert [app.run("start"), app.run("both")] == [0, 0]
    assert module.SEEN == ["made", "up", "told", "down", "both"]


def test_who_waits_no_longer_for_its_stop_cuts_it_off(make):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self):
                try: await asyncio.sleep(60)
                finally: SEEN.append("cut")
        @command
        async def brief(server: Server):
            try:
                async with asyncio.timeout(0.02): await server.stop()
            except TimeoutError: SEEN.append("on")
    """)
    assert [app.run("start"), app.run("brief"), app.run("work")] == [0, 0, 0]
    assert module.SEEN == ["made", "cut", "on", "work"]


def test_two_who_start_it_both_hear_that_one_gave_up(make):
    app, module = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def answering(self): await asyncio.sleep(60)
        @command
        async def both(server: Server):
            async def brief():
                async with asyncio.timeout(0.02): await server.start()
            for each in await asyncio.gather(brief(), server.start(), return_exceptions=True):
                SEEN.append(type(each).__name__)
    """)
    assert app.run("both") == 0
    assert module.SEEN == ["made", "up", "TimeoutError", "RuntimeError"]


# -- errors ----------------------------------------------------------------------------


def test_one_that_dies_comes_out_of_the_command_that_goes_on(make, caplog):
    app, module = make(DIES)
    assert app.run("start") == 0
    with pytest.raises(Unavailable, match="it is gone"):
        app.run("work")
    assert module.SEEN == ["made", "up", "work"]
    (said,) = [each for each in caplog.records if each.exc_info]
    assert "Mine has ended with an error. It was started in" in said.getMessage()
    assert __file__ in said.getMessage()
    assert [app.run("work"), app.run("stop")] == [0, 0]  # and once


def test_one_that_dies_while_serve_holds_it_ends_that(make):
    app, _ = make(DIES)
    assert app.run("start") == 0
    with pytest.raises(Unavailable, match="it is gone"):
        app.run("serve")
    assert app.run("work") == 0


def test_an_error_before_it_answers_comes_out_of_start(make, caplog):
    app, _ = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self): raise Unavailable("no port")
            async def answering(self): await asyncio.sleep(60)
    """)
    with pytest.raises(Unavailable, match="no port"):
        app.run("start")
    assert [app.run("work"), app.run("stop")] == [0, 0]
    assert "serves" not in caplog.text and "ERROR" not in caplog.text


def test_an_error_of_its_stop_comes_out_of_that(make):
    app, _ = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def stop(self): raise Unavailable("it won't")
    """)
    assert app.run("start") == 0
    with pytest.raises(Unavailable, match="it won't"):
        app.run("stop")
    assert app.run("work") == 0


def test_one_that_ends_by_itself_is_no_error(make, caplog):
    app, _ = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self): await asyncio.sleep(0.01)
    """)
    caplog.set_level("INFO", logger="kubed.core")
    assert [app.run(each) for each in ("start", "work", "stop")] == [0, 0, 0]
    assert "Mine has ended by itself" in caplog.text


def test_an_exit_within_it_ends_the_command_that_goes_on(make):
    app, _ = make("""
        @provide(symbol=Server)
        class Mine(Lines):
            async def serve(self): await asyncio.sleep(0.01); sys.exit(7)
    """)
    assert app.run("start") == 0
    assert app.run("work") == 7


async def test_nothing_starts_it_where_no_app_runs(make):
    _, module = make(MINE)
    server = module.Mine()
    with pytest.raises(RuntimeError, match="none runs here"):
        await server.start()
    await server.stop()  # its own, for who calls its serve by hand
    await server.serve()
    assert module.SEEN == ["made", "up", "down"]


# -- a whole process -------------------------------------------------------------------

PROCESS = """
SEEN = type("Said", (), {"append": staticmethod(lambda what: print(what, flush=True))})
@command
async def hold(): print("hold", flush=True); await asyncio.sleep(60)
app = App("acme", version="1")
"""


@pytest.fixture
def process(tmp_path):
    """Runs ``main``, sends a SIGTERM after each line of ``at``, and gives what was
    said, the exit code and the log."""

    def run(source: str, main: str, *at: str) -> tuple[list[str], int, str]:
        source = HEAD + textwrap.dedent(source) + PROCESS + textwrap.dedent(main)
        (tmp_path / "acme.py").write_text(source)
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
        said, left = [], list(at)
        line = [sys.executable, "acme.py"]
        with subprocess.Popen(line, cwd=tmp_path, **pipes) as process:
            for each in process.stdout:
                said.append(each.strip())
                if left and said[-1] == left[0]:
                    left.pop(0)
                    process.send_signal(signal.SIGTERM)
            err = process.stderr.read()
        return said, process.returncode, err

    return run


def test_one_that_nobody_stopped_is_an_error(process):
    main = """
    app.run("start")
    sys.exit(app.run("work"))
    """
    said, code, err = process(MINE, main)
    assert (said, code) == (["made", "up", "work"], 1)
    assert "acme has ended, and the server Mine still runs" in err
    assert 'app.run("start")' in err.partition("was started here:")[2]
    assert "stopping" not in err


def test_it_is_named_beside_a_worker(process):
    source = MINE + "@worker\nasync def poll(): await asyncio.sleep(60)\n"
    main = """
    @before("start")
    async def begin(workers: Workers): await workers.start_all()
    app.run("start")
    """
    _, code, err = process(source, main)
    assert code == 1
    assert "the worker poll and the server Mine still run." in err
    assert err.count("was started here:") == 2


def test_a_signal_ends_the_command_and_not_the_server(process):
    main = """
    app.run("start")
    print(int(app.run("hold")), flush=True)
    sys.exit(app.run("stop"))
    """
    said, code, _ = process(MINE, main, "hold")
    assert (said, code) == (["made", "up", "hold", "143", "down"], 0)


STARTS = """
@provide(symbol=Server)
class Mine(Lines):
    async def serve(self):
        self.up = asyncio.Event()
        SEEN.append("starting")
        await asyncio.sleep(0.3)
        self.up.set()
        await super().serve()
    async def answering(self):
        await asyncio.sleep(0)
        await self.up.wait()
"""


def test_a_signal_during_the_start_leaves_nothing_running(process):
    main = """
    print(int(app.run("start")), flush=True)
    sys.exit(app.run("work"))
    """
    said, code, err = process(STARTS, main, "starting")
    assert said == ["made", "starting", "up", "down", "143", "work"]
    assert code == 0
    assert "CRITICAL" not in err


STOPS = """
@provide(symbol=Server)
class Mine(Lines):
    async def stop(self):
        SEEN.append("stopping")
        await asyncio.sleep(0.3)
        SEEN.append("hangs")
        await asyncio.sleep(0.3)
        await super().stop()
"""


@pytest.mark.parametrize(
    ("at", "ends", "code"),
    [
        (["stopping"], ["down", "0"], 0),  # that is what it does already
        (["stopping", "hangs"], [], 143),
    ],
)
def test_signals_during_the_stop(process, at, ends, code):
    main = """
    app.run("start")
    print(int(app.run("stop")), flush=True)
    """
    said, was, _ = process(STOPS, main, *at)
    assert said == ["made", "up", "stopping", "hangs", *ends]
    assert was == code


def test_an_error_that_is_reported_leaves_the_stop_to_the_main_function(process):
    main = """
    try: app.run("start"); app.run("work")
    except KubedError as error: code = app.report(error)
    app.run("stop")
    sys.exit(code)
    """
    said, code, err = process(DIES, main)
    assert code == 1
    assert said[:3] == ["made", "up", "work"]
    assert "acme: it is gone" in err and "CRITICAL" not in err


def test_what_is_wrong_with_it_is_foreseen(make):
    app, _ = make("""
        @provide(symbol=Server)
        def server() -> Server | None: return None
    """)
    for each in ("start", "stop"):
        with pytest.raises(KubedError, match=f"there is nothing to {each}"):
            app.run(each)
