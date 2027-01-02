"""What goes on around a server, from its start to its stop (SYS-19)."""

from __future__ import annotations

import re
import signal
import subprocess
import sys
import textwrap

import pytest

from kubed.core import App, KubedError, Unavailable
from kubed.server import ServerModule

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, contextvars, logging, sys, time
from typing import Annotated
from kubed.core import *
from kubed.core import App
from kubed.server import Server, ServerModule, server
SEEN = []
class Lines(Server):
    "Goes on in a task until it is told to stop."
    def __init__(self): self.told = asyncio.Event(); SEEN.append("made")
    async def start(self): self.task = asyncio.create_task(self.go()); SEEN.append("up")
    async def go(self): await self.told.wait()
    async def stop(self): self.told.set(); await self.task; SEEN.append("down")
    async def ended(self): await asyncio.wait([self.task]); self.task.result()
@command
async def work(): await asyncio.sleep(0.03); SEEN.append("work")
"""
MINE = "@server\nclass Mine(Lines): ...\n"
DIES = """
@server
class Mine(Lines):
    async def go(self): await asyncio.sleep(0.01); raise Unavailable("it is gone")
"""
SOON = """
@hook("command:serve:before")
async def soon(run: Run): asyncio.get_running_loop().call_later(0.03, run.stop)
"""


@pytest.fixture
def make(written):
    def made(*sources: str):
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        module = written.load("acme_app.main", source)
        app = App("acme", file="acme_app.main", version="1", autoload=False)
        app.load(ServerModule)
        return app, module

    return made


# -- from start to stop ----------------------------------------------------------------


def test_one_server_from_start_to_stop_whatever_runs_between(make, caplog):
    app, module = make(MINE)
    caplog.set_level("INFO", logger="kubed.core")
    for each in ("start", "start", "work", "work", "stop", "stop"):
        assert app.run(each) == 0
    # The second stop finds none, and the one that is made for it is left alone.
    assert module.SEEN == ["made", "up", "work", "work", "down", "made"]
    serves, stopping, stopped = caplog.messages
    assert serves == "acme 1 serves Mine"
    assert stopping == "stopping Mine: it was told to"
    assert stopped.startswith("stopped Mine, after")
    module.SEEN.clear()
    assert [app.run(each) for each in ("start", "stop", "start", "stop")] == [0] * 4
    assert module.SEEN == ["up", "down", "made", "up", "down"]


def test_serve_says_when_it_begins_and_ends(make, capsys):
    app, _ = make(MINE, SOON, "@worker\ndef poll(): ...\n@worker\ndef other(): ...")
    assert app.run("serve") == 0
    lines = [line[25:] for line in capsys.readouterr().err.splitlines()]
    assert lines[:3] == [
        "INFO kubed.core: acme 1 serves Mine",
        "INFO kubed.core: nothing has started the workers poll and other",
        "INFO kubed.core: stopping Mine: it was told to",
    ]
    last = r"INFO kubed.core: stopped Mine, after \d\.\d s. It had served for 0:00:0\d"
    assert re.fullmatch(last, lines[3])


def test_serve_holds_one_that_was_started(make, caplog):
    app, module = make(MINE, SOON)
    caplog.set_level("INFO", logger="kubed.core")
    assert [app.run("start"), app.run("serve"), app.run("work")] == [0, 0, 0]
    assert module.SEEN == ["made", "up", "down", "work"]
    assert caplog.text.count("serves Mine") == 1


@pytest.mark.parametrize(
    ("does", "why"),
    [
        ("...", "what it served has ended"),
        ("raise Unavailable('no answer', detail='a host')", "an error ended it"),
    ],
)
def test_it_says_why_it_stops(make, capsys, does, why):
    app, module = make(f"@server\nclass Mine(Lines):\n    async def go(self): {does}")
    try:
        app.run("serve")
    except KubedError as error:
        app.report(error)
        err = capsys.readouterr().err
        assert "ERROR kubed.core: acme ended: no answer (detail='a host')" in (
            err.replace('"', "'")
        )
        assert err.count("no answer") == 1
    else:
        err = capsys.readouterr().err
    assert f"stopping Mine: {why}\n" in err
    assert module.SEEN == ["made", "up"]  # what has ended isn't stopped


def test_it_is_drained_before_it_is_stopped_and_the_hooks_after_run_last(make):
    app, module = make(
        MINE,
        SOON,
        """
        @hook("server:draining")
        async def drain(checks: Checks): SEEN.append(await checks.ready())
        @hook("command:serve:after")
        def last(): SEEN.append("after")
        """,
    )
    assert app.run("serve") == 0
    assert module.SEEN == ["made", "up", {"stopping": False}, "down", "after"]


def test_it_has_nothing_of_whoever_started_it(make):
    app, module = make(
        """
        WHO = contextvars.ContextVar("who", default="nobody")
        class Work: ...
        @provide(lifetime="transient")
        def one() -> Work: return Work()
        @server
        class Mine(Lines):
            def __init__(self, box: Container): super().__init__(); self.box = box
            async def go(self):
                SEEN.append(WHO.get())
                both = await asyncio.gather(self.box.get(Work), self.box.get(Work))
                SEEN.append(both[0] is both[1])  # not one for the command's own call
                await super().go()
        @command
        async def go(server: Server, module: ServerModule):
            WHO.set("ann")
            await module.start(server)
        """,
    )
    assert [app.run("go"), app.run("stop")] == [0, 0]
    assert module.SEEN == ["made", "up", "nobody", False, "down"]


def test_all_who_stop_it_wait_for_the_same_end(make):
    app, module = make("""
        @server
        class Mine(Lines):
            async def stop(self): await asyncio.sleep(0.02); await super().stop()
        @command
        async def both(server: Server, module: ServerModule):
            await asyncio.gather(module.stop(server), module.stop(server))
            SEEN.append("both")
    """)
    assert [app.run("start"), app.run("both")] == [0, 0]
    assert module.SEEN == ["made", "up", "down", "both"]


def test_who_waits_no_longer_for_its_stop_cuts_that_off(make):
    app, module = make("""
        @server
        class Mine(Lines):
            async def stop(self):
                try: await asyncio.sleep(60)
                finally: self.task.cancel(); SEEN.append("cut")
        @command
        async def brief(server: Server, module: ServerModule):
            try:
                async with asyncio.timeout(0.02): await module.stop(server)
            except TimeoutError: SEEN.append("on")
    """)
    assert [app.run("start"), app.run("brief"), app.run("work")] == [0, 0, 0]
    assert module.SEEN == ["made", "up", "cut", "on", "work"]


@pytest.mark.parametrize("name", ["start", "serve"])
def test_who_waits_no_longer_has_none_left(make, caplog, name):
    app, module = make(f"""
        @server
        class Mine(Lines):
            async def start(self):
                await asyncio.sleep({0 if name == "serve" else 60}); await super().start()
        @command
        async def brief(server: Server, module: ServerModule):
            try:
                async with asyncio.timeout(0.02): await module.{name}(server)
            except TimeoutError: SEEN.append("on")
    """)
    assert [app.run("brief"), app.run("work")] == [0, 0]
    served = ["up", "down"] if name == "serve" else []
    assert ["made", *served, "on", "work"] == module.SEEN
    assert not app._run.beside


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


@pytest.mark.parametrize("name", ["start", "serve"])
def test_an_error_before_it_answers_comes_out_of_that(make, caplog, name):
    app, _ = make("""
        @server
        class Mine(Lines):
            async def start(self): raise Unavailable("no port")
    """)
    with pytest.raises(Unavailable, match="no port"):
        app.run(name)
    assert [app.run("work"), app.run("stop")] == [0, 0]
    assert "serves" not in caplog.text and "ERROR" not in caplog.text


@pytest.mark.parametrize("name", ["stop", "serve"])
def test_an_error_of_its_stop_comes_out_of_that(make, name):
    app, _ = make(
        SOON,
        """
        @server
        class Mine(Lines):
            async def stop(self): raise Unavailable("it won't")
        """,
    )
    assert app.run("start") == 0
    with pytest.raises(Unavailable, match="it won't"):
        app.run(name)
    assert app.run("work") == 0


def test_a_hook_that_fails_while_it_drains_keeps_it_from_nothing(make):
    app, module = make(
        MINE, '@hook("server:draining")\ndef bad(): raise Unavailable("no more")\n'
    )
    assert app.run("start") == 0
    with pytest.raises(Unavailable, match="no more"):
        app.run("stop")
    assert module.SEEN == ["made", "up", "down"]


def test_one_that_ends_by_itself_is_no_error_and_the_next_is_new(make, caplog):
    app, module = make("@server\nclass Mine(Lines):\n    async def go(self): ...")
    caplog.set_level("INFO")
    assert [app.run(each) for each in ("start", "work", "start")] == [0, 0, 0]
    assert module.SEEN == ["made", "up", "work", "made", "up"]
    assert "Mine has ended by itself" in caplog.text


def test_one_that_cannot_tell_goes_on_until_it_is_stopped(make):
    app, module = make("""
        @server
        class Mine(Server):
            async def start(self): SEEN.append("up")
            async def stop(self): SEEN.append("down")
    """)
    assert [app.run(each) for each in ("start", "work", "stop")] == [0, 0, 0]
    assert module.SEEN == ["up", "work", "down"]


@pytest.mark.parametrize("where", ["start", "ended", "stop"])
def test_an_exit_within_it_is_the_apps(make, where):
    app, _ = make(f"""
        @server
        class Mine(Lines):
            async def {where}(self): await asyncio.sleep(0.01); sys.exit(7)
    """)
    codes = [app.run("start")]
    if where != "start":
        codes.append(app.run("work" if where == "ended" else "stop"))
    assert 7 in codes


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


def test_the_line_is_that_of_a_command_of_the_apps_own(process):
    own = """
    @command
    async def begin(server: Server, module: ServerModule):
        await module.start(server)
    """
    _, code, err = process(MINE + textwrap.dedent(own), 'app.run("begin")')
    assert code == 1
    assert "await module.start(server)" in err.partition("was started here:")[2]


def test_it_is_named_beside_a_worker(process):
    source = MINE + "@worker\nasync def poll(): await asyncio.sleep(60)\n"
    main = """
    @hook("command:start:before")
    async def begin(workers: Workers): await workers.start_all()
    app.run("start")
    """
    _, code, err = process(source, main)
    assert code == 1
    assert "the worker poll and the server Mine still run." in err
    assert "`await workers.stop_all()`" in err and '`app.run("stop")`' in err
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
@server
class Mine(Lines):
    async def start(self):
        SEEN.append("starting")
        try: await asyncio.sleep(0.3)
        except asyncio.CancelledError: SEEN.append("left"); raise
        await super().start()
"""


@pytest.mark.parametrize(("name", "gives"), [("start", "143"), ("serve", "0")])
def test_a_signal_during_the_start_leaves_nothing_running(process, name, gives):
    main = f"""
    print(int(app.run("{name}")), flush=True)
    sys.exit(app.run("work"))
    """
    said, code, err = process(STARTS, main, "starting")
    assert said == ["made", "starting", "left", gives, "work"]
    assert code == 0
    assert "Mine ended before it answered: on SIGTERM" in err
    assert "CRITICAL" not in err and "serves" not in err


STOPS = """
@server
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
