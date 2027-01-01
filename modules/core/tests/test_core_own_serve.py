"""A command that holds itself open: an app's own lines around ``Workers.run``, and
around ``Server.serve``, which has the same around it (RULE-46, RULE-54)."""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap
import time

import pytest
from app_ends import once

from kubed.core import App, KubedError

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, sys, time
from collections.abc import AsyncIterator
from kubed.core import (
    App, Command, CommandEnded, Container, Exit, KubedError, Run, Server,
    Unavailable, Workers, after, before, command, commands, provide, worker,
)
SEEN = []

class Db: ...

@provide
async def db() -> AsyncIterator[Db]:
    SEEN.append("open")
    yield Db()
    SEEN.append("closed")
"""
# Serves until it is told to, and then has a round to finish.
ROUND = """
@worker(every=60)
async def tick(app: Run, db: Db):
    SEEN.append("tick")
    app.stop()
    await asyncio.sleep(0.02)
    SEEN.append("tock")
"""
FLOW = """
@commands("")
class Flow:
    def __init__(self, workers: Workers, db: Db):
        self.workers, self.db = workers, db
    @command
    async def serve(self):
        SEEN.append("before")
        await self.workers.run()
        await asyncio.sleep(0)
        SEEN.append("after")
"""


@pytest.fixture
def make(written):
    def made(*sources: str, **options):
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        module = written.load("acme_app.main", source)
        return App("acme", file="acme_app.main", version="1", **options), module

    return made


# -- what is written around it ---------------------------------------------------------


def test_a_method_has_its_own_before_and_after(make, caplog):
    app, module = make(ROUND, FLOW)
    caplog.set_level("INFO", logger="kubed.core")
    assert once(app, "serve") == 0
    assert module.SEEN == ["open", "before", "tick", "tock", "after", "closed"]
    serves, started, stopping, ended, stopped = caplog.messages
    assert serves == "acme 1 serves the worker tick"
    assert started == "the worker tick has started"
    assert stopping == "stopping the worker tick: it was told to"
    assert ended == "the worker tick has stopped"
    assert stopped.startswith("stopped the worker tick, after 0.0 s. It had served")


def test_it_can_have_any_name_and_be_a_phase_among_others(make):
    app, module = make(
        ROUND,
        """
        @command
        async def up(workers: Workers):
            await workers.run()
            SEEN.append("after")
        @command
        def clean(db: Db): SEEN.append("clean")
        """,
    )
    assert [once(app, each) for each in ("up", "up", "clean")] == [0, 0, 0]
    one = ["open", "tick", "tock", "after", "closed"]
    assert [*one, *one, "open", "clean", "closed"] == module.SEEN


def test_what_it_calls_afterwards_runs_too(make):
    app, module = make(
        ROUND,
        """
        @command
        def clean(): SEEN.append("clean")
        @command
        async def up(workers: Workers, box: Container):
            await workers.run()
            await (await box.get(Command, "clean"))()
            async with asyncio.TaskGroup() as group:
                group.create_task(asyncio.sleep(0.01))
            SEEN.append(asyncio.current_task().cancelling())
        """,
    )
    assert once(app, "up") == 0
    assert module.SEEN[-3:] == ["clean", 0, "closed"]


PIPE = """
@provide(symbol=Server)
class Pipe(Server):
    async def serve(self): SEEN.append("end of input")
    async def stop(self): ...
"""


def test_a_command_that_calls_the_servers_has_an_after_too(make):
    app, module = make(
        PIPE,
        """
        @command
        async def up(box: Container):
            await (await box.get(Command, "serve"))()
            SEEN.append("after")
        """,
    )
    assert once(app, "up") == 0
    assert module.SEEN == ["end of input", "after"]


def test_a_transient_lives_for_all_of_it(make):
    app, module = make(
        ROUND,
        """
        class Lease: ...
        @provide(lifetime="transient")
        async def lease() -> AsyncIterator[Lease]:
            yield Lease()
            SEEN.append("lease closed")
        @command
        async def serve(workers: Workers, lease: Lease):
            await workers.run()
            SEEN.append("after")
        """,
    )
    assert once(app, "serve") == 0
    assert module.SEEN == ["open", "tick", "tock", "after", "lease closed", "closed"]


def test_a_server_that_ends_by_itself_has_an_after(make):
    app, module = make(
        PIPE,
        """
        @command
        async def serve(server: Server, db: Db):
            SEEN.append("before")
            await server.serve()
            SEEN.append("after")
        """,
    )
    assert once(app, "serve") == 0
    assert module.SEEN == ["open", "before", "end of input", "after", "closed"]


# -- more than once, and beside something else -----------------------------------------


def test_serving_again_after_the_stop_returns_at_once(make):
    app, module = make(
        ROUND,
        PIPE,
        """
        @command
        async def twice(workers: Workers, box: Container):
            await workers.run()
            await workers.run()
            await (await box.get(Server)).serve()
            SEEN.append("after")
        """,
    )
    assert once(app, "twice") == 0
    assert module.SEEN == ["open", "tick", "tock", "after", "closed"]


def test_a_server_does_not_serve_twice_at_once(make):
    app, _ = make("""
        @provide(symbol=Server)
        class Waits(Server):
            async def serve(self): await asyncio.Event().wait()
            async def stop(self): ...
        @command
        async def twice(server: Server):
            async with asyncio.TaskGroup() as group:
                group.create_task(server.serve())
                group.create_task(server.serve())
    """)
    with pytest.raises(ExceptionGroup) as raised:
        once(app, "twice")
    (error,) = raised.value.exceptions
    assert "serves once" in str(error)


def test_what_runs_beside_it_ends_with_it(make):
    app, module = make(
        ROUND,
        """
        @command
        async def both(workers: Workers):
            async with asyncio.TaskGroup() as group:
                group.create_task(asyncio.sleep(60))
                group.create_task(workers.run())
        """,
    )
    assert once(app, "both") == 0
    assert module.SEEN == ["open", "tick", "tock", "closed"]


def test_a_timeout_around_it_cuts_it_off_before_it_goes_on(make):
    app, module = make("""
        @worker
        async def waits(db: Db):
            try: await asyncio.Event().wait()
            finally: SEEN.append("cut")
        @command
        async def brief(workers: Workers):
            try:
                async with asyncio.timeout(0.05): await workers.run()
            except TimeoutError: SEEN.append("on")
    """)
    assert once(app, "brief") == 0
    assert module.SEEN == ["open", "cut", "on", "closed"]


# -- errors ----------------------------------------------------------------------------


def test_an_error_before_serves_nothing(make):
    app, module = make(
        ROUND,
        """
        @command
        async def serve(workers: Workers, db: Db):
            raise Unavailable("no answer")
        """,
    )
    with pytest.raises(KubedError, match="no answer"):
        once(app, "serve")
    assert module.SEEN == ["open", "closed"]


def test_an_error_within_comes_out_of_it_and_finally_still_runs(make):
    app, module = make("""
        @worker(every=60)
        def bad(port: int): ...
        @after("serve")
        def ended(at: CommandEnded): SEEN.append(type(at.error).__name__)
        @command
        async def serve(workers: Workers):
            try:
                await workers.run()
                SEEN.append("never")
            finally: SEEN.append("finally")
    """)
    with pytest.raises(TypeError, match="'port'"):
        once(app, "serve")
    assert module.SEEN == ["finally", "Miswired"]


def test_an_error_within_is_the_apps_though_it_is_caught(make):
    app, _ = make("""
        @worker(every=60)
        def bad(port: int): ...
        @command
        async def serve(workers: Workers):
            try: await workers.run()
            except TypeError: return Exit.OK
    """)
    with pytest.raises(TypeError, match="'port'"):
        once(app, "serve")


def test_an_error_after_is_the_one_that_comes_out(make):
    app, module = make(
        ROUND,
        """
        @command
        async def serve(workers: Workers):
            await workers.run()
            raise Unavailable("no answer")
        """,
    )
    with pytest.raises(KubedError, match="no answer"):
        once(app, "serve")
    assert module.SEEN == ["open", "tick", "tock", "closed"]


def test_with_nothing_to_go_on_with_it_says_so(make):
    app, module = make(FLOW)
    with pytest.raises(LookupError, match="there is no worker to run"):
        once(app, "serve")
    assert module.SEEN == ["open", "before", "closed"]


@pytest.mark.parametrize("deaf", [False, True])
def test_what_comes_after_has_the_time_that_is_left(make, deaf):
    again = "except asyncio.CancelledError: await asyncio.sleep(60)" if deaf else ""
    app, module = make(
        ROUND,
        f"""
        @command
        async def serve(workers: Workers, run: Run):
            await workers.run()
            SEEN.append(0 < run.left() < 0.6)
            try: await asyncio.sleep(60)
            {again or "finally: SEEN.append('cut')"}
        """,
        stop_within=0.6,
    )
    began = time.monotonic()
    with pytest.raises(TimeoutError, match="acme took too long to stop"):
        once(app, "serve")
    assert time.monotonic() - began < 0.8
    cut = [] if deaf else ["cut"]
    assert module.SEEN[:5] == ["open", "tick", "tock", True, *cut, "closed"][:5]
    assert "closed" in module.SEEN


# -- a whole process, and its signals --------------------------------------------------

PROCESS = """
@command
async def nomore(workers: Workers, box: Container):
    await workers.stop_all()
    await box.aclose()
SEEN = type("Said", (), {"append": staticmethod(lambda what: print(what, flush=True))})
def main():
    app = App("acme", version="1", stop_within=2)
    for phase in [*sys.argv[1:], "nomore"]:
        if code := app.run(phase): return code
    return 0
if __name__ == "__main__":
    sys.exit(main())
"""


@pytest.fixture
def signalled(tmp_path):
    """Runs the phases, sends a SIGTERM after each line that is in ``at``, and gives
    what was said and the exit code."""

    def run(source: str, *phases: str, at: tuple[str, ...]) -> tuple[list[str], int]:
        (tmp_path / "acme.py").write_text(HEAD + textwrap.dedent(source) + PROCESS)
        process = subprocess.Popen(
            [sys.executable, "acme.py", *phases],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        said, left = [], list(at)
        with process:
            for line in process.stdout:
                said.append(line.strip())
                if left and said[-1] == left[0]:
                    left.pop(0)
                    process.send_signal(signal.SIGTERM)
        return said, process.returncode

    return run


WAITS = """
@worker
async def waits():
    SEEN.append("up")
    await asyncio.Event().wait()
@command
def clean(): SEEN.append("clean")
"""


def test_a_signal_ends_the_serving_and_the_next_phase_runs(signalled):
    said, code = signalled(WAITS + FLOW, "serve", "clean", at=("up",))
    assert said == ["open", "before", "up", "after", "clean", "closed"]
    assert code == 0


def test_a_second_signal_ends_it_at_once_in_what_comes_after(signalled):
    source = """
    @command
    async def serve(workers: Workers):
        await workers.run()
        SEEN.append("after")
        await asyncio.sleep(60)
    """
    at = ("up", "after")
    said, code = signalled(WAITS + textwrap.dedent(source), "serve", at=at)
    assert said == ["up", "after"]
    assert code == 128 + signal.SIGTERM


@pytest.mark.parametrize(
    ("waits", "said", "code"),
    [
        # As for any command: it is cancelled where it waits.
        ("await asyncio.sleep(60)", ["before"], 128 + signal.SIGTERM),
        # It comes to the serving, and nothing is served.
        ("time.sleep(0.3)", ["before", "after", "clean"], 0),
    ],
)
def test_a_signal_before_the_serving_began(signalled, waits, said, code):
    source = f"""
    @command
    async def serve(workers: Workers):
        SEEN.append("before")
        {waits}
        await workers.run()
        await asyncio.sleep(0)
        SEEN.append("after")
    """
    source = WAITS + textwrap.dedent(source)
    assert signalled(source, "serve", "clean", at=("before",)) == (said, code)


def test_a_signal_to_another_thread_is_heard(signalled):
    source = """
    import signal, threading
    def hit():
        time.sleep(0.3)
        signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
    @worker
    async def quiet():
        threading.Thread(target=hit).start()
        await asyncio.sleep(60)
    """
    began = time.monotonic()
    said, code = signalled(textwrap.dedent(source) + FLOW, "serve", at=())
    assert (said, code) == (["open", "before", "after", "closed"], 0)
    assert time.monotonic() - began < 10
