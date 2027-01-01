"""A worker is started and stopped by the app's own code (SYS-20)."""

from __future__ import annotations

import asyncio
import itertools
import subprocess
import sys
import textwrap
from contextvars import ContextVar
from typing import Annotated

import pytest

from kubed.core import (
    App,
    Checks,
    Container,
    KubedError,
    Label,
    Unavailable,
    Worker,
    Workers,
)
from kubed.core.serving.loop import Loop

pytestmark = pytest.mark.unit

NUMBERS = itertools.count()  # a test can have more than one app

HEAD = """
from __future__ import annotations
import asyncio, sys
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
Poll = Annotated[Worker, Label("poll")]
class Router:
    async def poll(self): SEEN.append("polled")
"""
POLL = """
@worker(every=60)
async def poll(router: Router):
    await router.poll()
    await asyncio.sleep(0.02)
    SEEN.append("done")
"""


@pytest.fixture
def make(written):
    def made(*sources: str, **options):
        source = HEAD + "\n".join(textwrap.dedent(each) for each in sources)
        name = f"acme_app{next(NUMBERS)}.main"
        module = written.load(name, source)
        options = {"version": "1", "autoload": False, **options}
        return App("acme", file=name, **options), module

    return made


@pytest.fixture
def said(caplog):
    caplog.set_level("INFO", "kubed.core")
    return lambda: [each.getMessage() for each in caplog.records]


class Steps(Worker):
    """Says where it is, and ends when it is let."""

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.may_end = asyncio.Event()

    async def work(self) -> None:
        self.seen.append("begun")
        await self.may_end.wait()
        self.seen.append("ended")

    def end(self) -> None:
        self.seen.append("told")


# -- asking for one --------------------------------------------------------------------


def test_it_is_a_thing_in_the_container_by_the_functions_name(make):
    app, module = make(
        POLL,
        """
        @command
        async def go(poll: Poll, container: Container):
            SEEN.append((type(poll).__name__, poll.name, poll.running))
            await poll.start()
            await asyncio.sleep(0.01)
            SEEN.append(poll.running)
            await poll.stop()
            SEEN.append((poll.running, await container.get(Worker, "poll") is poll))
        """,
    )
    assert app.run("go") == 0
    assert module.SEEN == [
        ("Loop", "poll", False),
        "polled",
        True,
        "done",
        (False, True),
    ]


def test_two_of_one_name_go_by_layers_or_are_an_error(make, written):
    written.load(
        "plug",
        "from kubed.core import KubedModule, worker\nclass Plug(KubedModule): ...\n"
        "@worker(every=9)\ndef poll(): print('theirs')",
    )
    app, module = make(
        "import plug\n" + POLL,
        "@command\nasync def go(poll: Poll):\n"
        "    await poll.start(); await asyncio.sleep(0.01); await poll.stop()",
    )
    app.load(sys.modules["plug"].Plug)
    assert app.run("go") == 0
    assert module.SEEN == ["polled", "done"]
    app, _ = make(
        POLL,
        """
        @service
        class Other:
            @worker(every=5)
            async def poll(self): ...
        @command
        def names(workers: Workers): return workers.list()
        @command
        async def go(workers: Workers): await workers.start("poll")
        """,
    )
    assert app.run("names") == 0
    with pytest.raises(KubedError, match=r"'poll' twice: .*main\.poll.*Other\.poll"):
        app.run("go")


def test_one_that_was_moved_has_its_new_name(make, said, written):
    written.load(
        "plug",
        "from kubed.core import KubedModule, worker\nclass Plug(KubedModule): ...\n"
        "@worker(every=9)\ndef poll(): ...",
    )
    app, module = make(
        "move(Worker, 'poll', 'ask')\n@command\n"
        "async def go(poll: Poll, workers: Workers):\n"
        "    await poll.start(); SEEN.append(workers.list()); await poll.stop()",
    )
    app.load(sys.modules["plug"].Plug)
    assert app.run("go") == 0
    assert module.SEEN == [{"ask": True}]
    assert said() == ["the worker ask has started", "the worker ask has stopped"]


# -- the service -----------------------------------------------------------------------

CLASSES = """
@provide(symbol=Annotated[Worker, Label("follow")])
class Follow(Worker):
    def __init__(self): SEEN.append("made")
    async def work(self): await asyncio.Event().wait()
@provide
class Plain(Worker):
    async def work(self): await asyncio.Event().wait()
"""


def test_the_service_lists_all_and_makes_none_until_it_starts_it(make):
    app, module = make(
        POLL + CLASSES,
        """
        @command
        async def go(workers: Workers):
            SEEN.append(workers.list())
            await workers.stop("follow")
            await workers.stop_all()
            assert "made" not in SEEN
            await workers.start("follow")
            SEEN.append(workers.list())
            await workers.start_all()
            SEEN.append(all(workers.list().values()))
            await workers.stop("poll")
            SEEN.append(workers.list()["poll"])
            await workers.stop_all()
            SEEN.append(any(workers.list().values()))
        """,
    )
    assert app.run("go") == 0
    none = dict.fromkeys(["poll", "follow", "Plain"], False)
    first, *seen = [each for each in module.SEEN if each not in ("polled", "done")]
    assert first == none
    assert seen == ["made", {**none, "follow": True}, True, False, False]


@pytest.mark.parametrize("does", ["start", "stop", "run"])
def test_a_name_that_there_is_not(make, does):
    app, _ = make(
        POLL,
        f"@command\nasync def go(workers: Workers): await workers.{does}('pol')",
    )
    with pytest.raises(KubedError, match="no worker 'pol': there is poll"):
        app.run("go")


def test_an_app_that_serves_says_which_nobody_started(make, said, written):
    written.load(
        "plug",
        "from kubed.core import KubedModule, worker\nclass Plug(KubedModule): ...\n"
        "@worker(every=9)\ndef theirs(): ...",
    )
    app, _ = make(
        POLL + CLASSES,
        """
        @provide(symbol=Server)
        class Lines(Server):
            async def serve(self): ...
            async def stop(self): ...
        @before("serve")
        async def begin(poll: Poll): await poll.start()
        @after("serve")
        async def ends(poll: Poll): await poll.stop()
        """,
    )
    app.load(sys.modules["plug"].Plug)
    assert app.run("serve") == 0
    never = [each for each in said() if "nothing has started" in each]
    assert never == ["nothing has started the workers follow and Plain"]


# -- its life --------------------------------------------------------------------------


async def test_each_thing_that_can_be_said_to_it_has_one_answer():
    steps = Steps()
    await steps.stop()  # which doesn't run
    await steps.start()
    await steps.start()  # which runs
    await asyncio.sleep(0)
    assert steps.seen == ["begun"]
    stops = [asyncio.create_task(steps.stop()) for _ in range(2)]
    again = asyncio.create_task(steps.start())
    await asyncio.sleep(0.01)
    assert steps.seen == ["begun", "told"]
    assert steps.running and not any(each.done() for each in (*stops, again))
    steps.may_end.set()
    await asyncio.gather(*stops, again)
    await asyncio.sleep(0)
    assert steps.seen == ["begun", "told", "ended", "begun", "ended"]
    assert not steps.running


async def test_whoever_gives_up_waiting_does_not_keep_it_from_ending():
    steps = Steps()
    await steps.start()
    await asyncio.sleep(0)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await steps.stop()
    steps.may_end.set()
    await steps.stop()
    assert steps.seen == ["begun", "told", "ended"]


async def test_one_that_stops_itself_does_not_wait_for_itself():
    """Nor does it through something else that waits for it."""
    box, seen = Container(), []

    async def poll() -> None:
        await asyncio.gather(loop.stop(), loop.stop())
        with pytest.raises(RuntimeError, match="can't start again from within"):
            await loop.start()
        seen.append("the round is finished")

    poll.__qualname__ = "poll"
    loop = Loop(box, poll, "poll", 60)
    async with asyncio.timeout(1):
        await loop.start()
        await loop._ended()
    assert seen == ["the round is finished"]


async def test_two_that_stop_each_other_both_end():
    box, workers = Container(), {}

    def one_that_stops(other: str):
        async def round_of() -> None:
            await asyncio.sleep(0.01)
            await workers[other].stop()

        return round_of

    for name, other in (("a", "b"), ("b", "a")):
        workers[name] = Loop(box, one_that_stops(other), name, 60)
    for each in workers.values():
        await each.start()
    async with asyncio.timeout(1):
        for each in workers.values():
            await each._ended()


async def test_stopped_while_it_starts_it_never_goes_round():
    box, seen, build = Container(), [], asyncio.Event()

    async def slow() -> str:
        seen.append("building")
        await build.wait()
        return "there"

    slow.__annotations__["return"] = str
    from kubed.core import Recipe

    box.register(str, Recipe(slow, "singleton"))

    def poll(what: str) -> None:
        seen.append(what)

    poll.__annotations__["what"] = str
    loop = Loop(box, poll, "poll", 60)
    await loop.start()
    await loop.stop()  # before it did anything
    await loop.start()
    await asyncio.sleep(0.01)
    async with asyncio.timeout(0.5):
        await loop.stop()  # and while it waits for what it needs
    assert seen == ["building"]
    await loop.start()  # which goes on with what is being built
    build.set()
    await asyncio.sleep(0.01)
    await loop.stop()
    assert seen == ["building", "there"]


async def test_it_has_nothing_of_who_started_it():
    who: ContextVar[str] = ContextVar("who", default="nobody")
    box, seen = Container(), []

    class Lease: ...

    from kubed.core import Recipe

    box.register(Lease, Recipe(Lease, "transient"))

    def poll(lease: Lease) -> None:
        seen.append((who.get(), lease))

    poll.__annotations__["lease"] = Lease
    loop = Loop(box, poll, "poll", 0.01)
    async with box.in_call():  # a request
        who.set("the admin")
        theirs = await box.get(Lease)
        await loop.start()
    await asyncio.sleep(0.03)
    await loop.stop()
    assert len(seen) > 1
    assert {name for name, _ in seen} == {"nobody"}
    assert len({id(each) for _, each in seen} | {id(theirs)}) == len(seen) + 1


# -- errors ----------------------------------------------------------------------------


def test_what_it_ends_with_is_logged_at_once_and_comes_out_of_the_run(make, caplog):
    app, module = make(
        """
        @provide(symbol=Annotated[Worker, Label("bad")])
        class Bad(Worker):
            async def work(self): raise OSError("the disk is gone")
        @command
        async def go(bad: Annotated[Worker, Label("bad")], checks: Checks):
            await bad.start()
            await asyncio.sleep(0.01)
            SEEN.append((bad.running, await checks.ready(), await checks.started()))
        @command
        async def again(bad: Annotated[Worker, Label("bad")]): ...
        """
    )
    with pytest.raises(OSError, match="the disk is gone"):
        app.run("go")
    assert module.SEEN == [(False, {"worker bad": False}, {"worker bad": True})]
    (said,) = [each for each in caplog.messages if "ended with an error" in each]
    assert said.startswith("the worker bad has ended with an error. It was started in")
    assert "go (" in said and "main.py:" in said
    assert app.run("again") == 0  # it came out once


def test_one_that_cannot_ever_go_round_ends_and_is_an_error(make, caplog):
    app, _ = make(
        """
        class Broken:
            def __init__(self): raise ValueError("a bug")
        @worker(every=0.001)
        def poll(broken: Broken): ...
        @command
        async def go(poll: Poll):
            await poll.start()
            await asyncio.sleep(0.05)
        """
    )
    with pytest.raises(ValueError, match="a bug"):
        app.run("go")
    assert len([each for each in caplog.messages if "poll has ended" in each]) == 1


def test_running_them_ends_with_the_first_that_does_and_the_others_finish(make, caplog):
    app, module = make(
        POLL,
        """
        @provide
        class Bad(Worker):
            async def work(self):
                await asyncio.sleep(0.01)
                raise Unavailable("no answer")
        @command
        async def work(workers: Workers): await workers.run()
        """,
    )
    with pytest.raises(Unavailable, match="no answer"):
        app.run("work")
    assert module.SEEN == ["polled", "done"]
    assert not [each for each in caplog.messages if "ended with an error" in each]


def test_running_them_ends_when_each_has_done_what_it_was_for(make):
    app, module = make("""
        @provide
        class Once(Worker):
            async def work(self): SEEN.append("once")
        @command
        async def work(workers: Workers): await workers.run(); SEEN.append("after")
    """)
    assert app.run("work") == 0
    assert module.SEEN == ["once", "after"]


# -- a process that ends ---------------------------------------------------------------

PROCESS = """
import asyncio, sys
from typing import Annotated
from kubed.core import *
from kubed.core import App
@worker(every=60)
async def poll(): print("round", flush=True)
@command
async def begin(workers: Workers):
    await workers.start("poll")
    await asyncio.sleep(0.05)
@command
async def nomore(workers: Workers): await workers.stop_all()
@command
async def blocks(workers: Workers):
    import time
    asyncio.get_running_loop().run_in_executor(None, time.sleep, 30)
    await workers.start_all()
@command
def fails(): raise SystemExit(4)
"""


def process(tmp_path, main: str) -> subprocess.CompletedProcess:
    (tmp_path / "acme.py").write_text(PROCESS + textwrap.dedent(main))
    line = [sys.executable, "acme.py"]
    return subprocess.run(line, cwd=tmp_path, capture_output=True, text=True, timeout=9)


@pytest.mark.parametrize(
    "main",
    [
        "sys.exit(App('acme', version='1').run('begin'))",
        "app = App('acme', version='1')\napp.run('begin')\nsys.exit(app.run('fails'))",
        "App('acme', version='1').run('blocks')",
        "import threading\napp = App('acme', version='1')\n"
        "threading.Thread(target=lambda: app.run('begin')).start()",
    ],
    ids=["one run", "another code", "a thread that is busy", "in a thread"],
)
def test_a_worker_that_was_forgotten_is_an_error(tmp_path, main):
    done = process(tmp_path, main)
    assert done.returncode == 1
    assert "acme has ended, and the worker poll still runs" in done.stderr
    assert "`await workers.stop_all()`" in done.stderr
    assert "await workers.start" in done.stderr  # the line that started it
    assert ", in begin" in done.stderr or ", in blocks" in done.stderr


def test_one_that_was_stopped_is_none(tmp_path):
    done = process(
        tmp_path,
        """
        import atexit
        atexit.register(print, "at exit")
        app = App("acme", version="1", autoload=False)
        for each in ("begin", "nomore"): app.run(each)
        """,
    )
    assert (done.returncode, done.stdout) == (0, "round\nat exit\n")
    assert "CRITICAL" not in done.stderr and "Traceback" not in done.stderr


def test_what_others_do_at_the_end_is_still_done(tmp_path):
    done = process(
        tmp_path,
        """
        import atexit
        atexit.register(print, "at exit")
        App("acme", version="1").run("begin")
        """,
    )
    assert (done.returncode, done.stdout) == (1, "round\nat exit\n")


async def test_a_worker_of_a_bare_container_needs_no_app():
    box = Container()
    box.provide(Annotated[Worker, Label("steps")], steps := Steps())
    box.provide(Container, box)
    workers, checks = await box.get(Workers), await box.get(Checks)
    await workers.start_all()
    assert (workers.list(), await checks.ready()) == (
        {"steps": True},
        {"worker steps": True},
    )
    steps.may_end.set()
    await workers.stop_all()
    assert await checks.ready() == {}
