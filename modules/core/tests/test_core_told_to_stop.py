"""A command that is told to stop, and how long that takes: for as long as it needs, or
until a second signal (RULE-47, RULE-54)."""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap
import time

import pytest

pytestmark = pytest.mark.unit

HEAD = """
import asyncio, os, signal, sys, threading, time
from kubed.core import *
from kubed.core import App
def say(what): print(what, flush=True)
"""
MAIN = """
app = App("acme", version="1")
for each in sys.argv[1:]: code = app.run(each)
say(code)
"""


@pytest.fixture
def told(tmp_path):
    """Runs the commands, sends the signals of ``at`` after each line that is in it, and
    gives what was said but for the log, and the exit code. What goes on for ``after`` seconds after the
    last one is ended, and that is the code -9."""

    def run(source: str, *commands: str, after: float = 5, main: str = MAIN, **at):
        file = tmp_path / "acme.py"
        file.write_text(HEAD + textwrap.dedent(source) + textwrap.dedent(main))
        process = subprocess.Popen(
            [sys.executable, str(file), *commands],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        said = []
        while at and (line := process.stdout.readline()):
            said.append(line.strip())
            if said[-1] in at:
                time.sleep(0.05)  # until it waits for what comes next
                process.send_signal(at.pop(said[-1]))
        try:
            rest, _ = process.communicate(timeout=after)
        except subprocess.TimeoutExpired:
            process.kill()
            rest, _ = process.communicate()
        said += rest.splitlines()
        return [each for each in said if " INFO " not in each], process.returncode

    return run


HOLDS = """
@command
async def hold(run: Run):
    async def up(): say("up"); await asyncio.sleep(60)
    await run.hold(up)
"""
HANGS = {
    "a hook before": """
        @hook("command:go:before")
        async def first():
            say("up")
            try: await asyncio.sleep(60)
            finally: say("hangs"); await asyncio.sleep(60)
        @command
        def go(): ...
    """,
    "the command": """
        @command
        async def go():
            say("up")
            try: await asyncio.sleep(60)
            finally: say("hangs"); await asyncio.sleep(60)
    """,
    "one that isn't async": """
        @command
        def go():
            say("up")
            try: time.sleep(60)
            finally: say("hangs"); time.sleep(60)
    """,
    "a hook after": """
        @command
        async def go(run: Run): say("up"); await run.hold(asyncio.Event().wait)
        @hook("command:go:after")
        async def last(): say("hangs"); await asyncio.sleep(60)
    """,
    "a hook after that isn't async": """
        @command
        async def go(run: Run): say("up"); await run.hold(asyncio.Event().wait)
        @hook("command:go:after")
        def last(): say("hangs"); time.sleep(60)
    """,
    "what it finishes": """
        async def last(): say("hangs"); await asyncio.sleep(60)
        @command
        async def go(run: Run):
            say("up")
            await run.hold(asyncio.Event().wait)
            await run.finish(last())
    """,
}
NEXT = """
@command
async def go(): say("up"); await asyncio.sleep(60)
"""
MAINS = {
    "between two runs": """
        app.run("go")
        say("hangs")
        time.sleep(60)
    """,
    "the finally of a main function": """
        try:
            app.run("go")
            say("hangs")
            time.sleep(60)
        finally:
            app.run("go")
    """,
    "a thread that Python waits for": """
        app.run("go")
        threading.Thread(target=time.sleep, args=(60,)).start()
        threading.Thread(target=lambda: (time.sleep(0.2), say("hangs"))).start()
    """,
}


@pytest.mark.parametrize("where", [*HANGS, *MAINS])
@pytest.mark.parametrize("second", [None, signal.SIGINT, signal.SIGTERM])
def test_what_never_ends_goes_on_until_a_second_signal(told, where, second):
    at = {"up": signal.SIGTERM} | ({"hangs": second} if second else {})
    made = 'app = App("acme", version="1")\n' + textwrap.dedent(MAINS.get(where, ""))
    given = {"main": made} if where in MAINS else {}
    said, code = told(HANGS.get(where, NEXT), "go", after=1, **given, **at)
    assert said == ["up", "hangs"]
    assert code == (128 + second if second else -signal.SIGKILL)


def test_the_hooks_after_it_run_and_then_the_next_command(told):
    source = HOLDS + textwrap.dedent("""
    @hook("command:hold:after")
    async def one():
        async with asyncio.TaskGroup() as group:  # it isn't cancelled itself
            group.create_task(asyncio.sleep(0.1))
        say("one")
    @hook("command:hold:after")
    def two(): say("two")
    @command
    async def other(): await asyncio.sleep(0.05); say("other")
    """)
    said, code = told(source, "hold", up=signal.SIGTERM)
    assert said == ["up", "one", "two", "0"]
    assert code == 0
    said, _ = told(source, "hold", "other", up=signal.SIGINT)
    assert said == ["up", "one", "two", "other", "0"]


def test_one_that_holds_nothing_is_cut_off_and_no_hook_after_it_runs(told):
    source = NEXT + '@hook("command:go:after")\ndef last(): say("last")\n'
    assert told(source, "go", up=signal.SIGTERM) == (["up", "143"], 0)


def test_a_signal_in_a_hook_before_lets_the_command_not_begin(told):
    source = """
    @hook("command:go:before")
    async def first(): say("first"); await asyncio.sleep(60)
    @hook("command:go:before")
    def second(): say("second")
    @command
    def go(): say("go")
    @hook("command:go:after")
    def last(): say("last")
    """
    said, _ = told(source, "go", first=signal.SIGTERM)
    assert said == ["first", "143"]


def test_a_signal_in_a_hook_after_cuts_nothing_off(told):
    source = """
    @command
    def go(): ...
    @command
    def bad(): raise Unavailable("no")
    @hook("command:*:after")
    async def one():
        say("one")
        await asyncio.sleep(0.3)
        say("whole")
    @hook("command:*:after")
    async def two(): await asyncio.sleep(0.05); say("two")
    """
    said, _ = told(source, "go", one=signal.SIGTERM)
    assert said == ["one", "whole", "two", "0"]
    main = """
    try: App("acme", version="1").run("bad")
    except Unavailable as error: say(error)
    """
    assert told(source, main=main)[0] == ["no"]  # since it failed


def test_what_a_hook_after_it_begins_can_be_told(told):
    source = """
    @command
    def go(): ...
    @command
    async def hold(): say("up"); await asyncio.sleep(60)
    @hook("command:go:after")
    async def one(hold: Command):
        try: await hold()
        except asyncio.CancelledError: say("told")
    @hook("command:waits:after")
    async def two(run: Run):
        await run.hold(up)
        say("held")
    async def up(): say("up"); await asyncio.sleep(60)
    @command
    def waits(): ...
    """
    assert told(source, "go", up=signal.SIGTERM)[0] == ["up", "told", "0"]
    assert told(source, "waits", up=signal.SIGTERM)[0][:2] == ["up", "held"]
    source += """
    @hook("command:short:after")
    async def three(): say("three"); await asyncio.sleep(0.3); say("whole")
    @command
    def short(): ...
    @command
    async def long(short: Command):
        await short()
        await asyncio.sleep(60)
    """
    said, _ = told(source, "long", three=signal.SIGTERM)
    assert said == ["three", "whole", "143"]


def test_a_stop_waits_for_no_hook_of_another_task(told):
    source = """
    @command
    def asked(): ...
    @hook("command:asked:after")
    async def slow():
        say("slow")
        try: await asyncio.sleep(60)
        finally: say("cut")
    @command
    async def serves(asked: Command):
        async with asyncio.TaskGroup() as group: group.create_task(asked())
    """
    assert told(source, "serves", slow=signal.SIGTERM)[0] == ["slow", "cut", "143"]


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ("def go(): say('up'); time.sleep(0.5)", ["143"]),
        # It ends by itself before it can hear of it.
        ("async def go(): say('up'); time.sleep(0.5)", ["last", "0"]),
        ("async def go(): say('up'); time.sleep(0.5); raise OSError", []),
    ],
)
def test_a_signal_while_the_command_holds_the_loop_up_cuts_no_hook(told, command, says):
    source = f"""
    @command
    {command}
    @hook("command:go:after")
    async def last():
        await asyncio.sleep(0.1)
        say("last")
    """
    said, _ = told(source, "go", up=signal.SIGTERM)
    assert said[: 1 + len(says)] == ["up", *says]
    assert ("last" in said) is ("last" in says)


@pytest.mark.parametrize("runs", ["await asyncio.sleep(0)", "time.sleep(0)"])
def test_two_signals_at_the_same_moment_are_two(told, runs):
    source = f"""
    @command
    async def go():
        both = (signal.SIGINT, signal.SIGTERM)
        signal.pthread_sigmask(signal.SIG_BLOCK, both)
        for each in both: os.kill(os.getpid(), each)
        say("sent")
        signal.pthread_sigmask(signal.SIG_UNBLOCK, both)
        {runs}
    """
    said, code = told(source, "go")
    assert said == ["sent"]
    assert code in (128 + signal.SIGINT, 128 + signal.SIGTERM)


def test_in_another_thread_code_tells_it_and_a_signal_is_somebody_elses(told):
    source = HOLDS + textwrap.dedent("""
    @hook("command:hold:after")
    async def last(): await asyncio.sleep(0.05); say("last")
    @command
    async def tells(run: Run):
        threading.Timer(0.1, run.stop).start()
        await run.hold(asyncio.Event().wait)
    @hook("command:tells:after")
    async def told(): await asyncio.sleep(0.05); say("told")
    """)
    main = """
    app = App("acme", version="1")
    signal.signal(signal.SIGTERM, lambda *_: say("mine"))
    thread = threading.Thread(target=lambda: [app.run("tells"), app.run("hold")])
    thread.start()
    time.sleep(0.5)
    os.kill(os.getpid(), signal.SIGTERM)
    os.kill(os.getpid(), signal.SIGTERM)
    app._run.stop()
    app._run.stop()
    thread.join()
    """
    said, code = told(source, main=main)
    assert (said, code) == (["told", "up", "mine", "mine", "last"], 0)


def test_a_round_that_is_cut_off_calls_no_hook_after_it(told):
    source = """
    @worker
    async def waits(): say("up"); await asyncio.sleep(60)
    @hook("worker:*:after")
    def ended(): say("ended")
    @command
    async def go(workers: Workers): await workers.run()
    """
    said, code = told(source, "go", up=signal.SIGTERM)
    assert said == ["up", "0"]
    assert code == 0


def test_who_is_told_finishes_and_a_timeout_cuts_that_off(told):
    source = """
    async def last():
        say("last")
        try: await asyncio.sleep(0.3)
        except asyncio.CancelledError: await asyncio.sleep(0.1); say("cut"); raise
        say("finished")
    @command
    async def go(run: Run):
        say("up")
        await run.finish(last())
        say(run.told)
        await run.hold(asyncio.Event().wait)  # which it was told already
        try:
            async with asyncio.timeout(0.1): await run.finish(last())
        except TimeoutError: say("no longer")
    """
    said, _ = told(source, "go", last=signal.SIGTERM)
    assert said == ["up", "last", "finished", "True", "last", "cut", "no longer", "0"]


def test_what_it_holds_ends_by_itself_and_an_error_of_it_is_the_apps(told):
    source = """
    @command
    async def go(run: Run):
        await run.hold(lambda: asyncio.sleep(0))
        say(run.reason)
    @command
    async def bad(run: Run):
        async def fails(): raise Unavailable("no")
        try: await run.hold(fails)
        except Unavailable: say("caught")
    """
    assert told(source, "go") == (["what it served has ended", "0"], 0)
    main = """
    try: App("acme", version="1").run("bad")
    except Unavailable as error: say(error)
    """
    assert told(source, main=main) == (["caught", "no"], 0)
