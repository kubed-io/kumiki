"""Whether an app is alive, has started and is ready (``Checks``)."""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from typing import Annotated

import pytest

from kubed.core import (
    Checks,
    Client,
    Clients,
    Container,
    Label,
    Live,
    Ready,
    Run,
    Started,
    Unavailable,
)
from kubed.core.registry import hooks
from kubed.core.serving import rounds as rounds_file
from kubed.core.serving.rounds import Late, NotYet, RoundFailed, Rounds

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hooks, "HOOKS", list(hooks.HOOKS))


@pytest.fixture
def box() -> Container:
    made = Container()
    made.provide(Container, made)  # as an app does
    return made


@pytest.fixture
def said(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, "kubed.core")
    return lambda: [(r.levelname, r.getMessage()) for r in caplog.records]


# --- A worker -------------------------------------------------------------------------


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch):
    class Clock:
        now = 1000.0

    monkeypatch.setattr(rounds_file, "monotonic", lambda: Clock.now)
    return Clock


def _rounds(every: float | None) -> Rounds:
    rounds = Rounds(by_itself=every is None)
    rounds.every = every or 0.0
    return rounds


def _round(rounds: Rounds, *, failed: bool = False) -> None:
    rounds.begin()
    rounds.needs_met()
    rounds.end(failed=failed)


def test_a_worker_is_well_while_its_last_round_was():
    rounds = _rounds(30)
    assert isinstance(rounds.wrong(), NotYet)
    rounds.begin()
    assert isinstance(rounds.wrong(), NotYet)
    rounds.end()
    assert rounds.wrong() is None
    _round(rounds, failed=True)
    assert isinstance(rounds.wrong(), RoundFailed)
    rounds.begin()  # and the next one has to be finished first
    assert isinstance(rounds.wrong(), RoundFailed)
    rounds.end()
    assert rounds.wrong() is None


@pytest.mark.parametrize(
    ("every", "took", "late"), [(1, 0, 30), (60, 0, 180), (1, 50, 150)]
)
def test_a_round_that_hangs(clock, every, took, late):
    rounds = _rounds(every)
    rounds.begin()
    clock.now += took
    rounds.end()
    rounds.begin()
    clock.now += late
    assert rounds.wrong() is None
    clock.now += 1
    assert isinstance(rounds.wrong(), Late)
    rounds.end()
    assert rounds.wrong() is None


def test_one_that_waits_by_itself_is_well_once_it_waits(clock):
    rounds = _rounds(None)
    rounds.begin()
    assert isinstance(rounds.wrong(), NotYet)  # what it needs isn't there
    rounds.needs_met()
    assert rounds.wrong() is None
    clock.now += 1_000_000
    assert rounds.wrong() is None
    rounds.end()
    assert rounds.wrong() is None


def test_one_that_waits_by_itself_is_believed_later_after_a_failure(clock):
    rounds = _rounds(None)
    _round(rounds, failed=True)
    rounds.begin()
    clock.now += 60
    assert isinstance(rounds.wrong(), RoundFailed)
    rounds.needs_met()
    assert isinstance(rounds.wrong(), RoundFailed)
    clock.now += 11
    assert rounds.wrong() is None


# --- An app that serves ---------------------------------------------------------------


@pytest.fixture
def run(written):
    """Runs the workers of an app, or its server with them, and gives its module."""

    def made(source: str):
        head = (
            "from __future__ import annotations\n"
            "import asyncio\n"
            "from kubed.core import *\n"
            "from kubed.core import App\n"
            "SEEN = []\n"
            "@command\n"
            "async def work(workers: Workers): await workers.run()\n"
            "@before('serve')\n"
            "async def begin(workers: Workers): await workers.start_all()\n"
            "@after('serve')\n"
            "async def ends(workers: Workers): await workers.stop_all()\n"
        )
        module = written.load("acme_checks.main", head + source)
        app = module.App("acme", file="acme_checks.main", version="1")
        assert app.run("serve" if "Server" in source else "work") == 0
        return module.SEEN

    return made


def test_while_it_serves_and_while_it_stops(run):
    seen = run("""
@worker(every=0.01)
async def poll():
    SEEN.append("round")
    if len(SEEN) < 3: raise Unavailable("down")

@worker
async def watch(checks: Checks, app: Run):
    was = None
    while was != {"worker poll": True, "worker watch": True}:
        was = await checks.ready()
        await asyncio.sleep(0.001)
    SEEN.append(was)
    app.stop()
    await asyncio.sleep(10)

@hook(Draining)
async def drain(checks: Checks):
    SEEN[:] = [await checks.ready(), await checks.live(), await checks.started()]
""")
    assert seen[0] == {"stopping": False}
    assert seen[1] == {}
    assert set(seen[2].values()) <= {True}


def test_a_server_that_is_asked_before_the_workers_went_round(run):
    """They are known before the server answers anybody."""
    seen = run("""
@provide(symbol=Server)
class Mine(Server):
    def __init__(self, checks: Checks, app: Run): self.checks, self.app = checks, app
    async def serve(self):
        SEEN.append(await self.checks.ready())
        self.app.stop()
    async def stop(self): ...

@worker(every=5)
async def poll(): await asyncio.sleep(0.05)
""")
    assert seen == [{"worker poll": False}]


async def test_no_worker_is_waited_for_when_none_runs(box):
    assert await box.call(_ready) == {}


async def _ready(checks: Checks) -> dict[str, bool]:
    return await checks.ready()


# --- Clients --------------------------------------------------------------------------


CLIENTS = """
import asyncio
from typing import Annotated
from kubed.core import Label, client

ASKED, END = [], asyncio.Event()

class Broker:
    up = True
    async def ping(self):
        if not self.up:
            raise ConnectionRefusedError("10.0.0.7 refused")

@client(ping="ping")
def broker() -> Broker:
    return Broker()

@client
def mute() -> Annotated[str, Label("mute")]:
    return "nobody can ask it"

async def stubborn(_):
    ASKED.append(1)
    while not END.is_set():
        try:
            await END.wait()
        except asyncio.CancelledError:
            continue

@client(ping=stubborn)
def hangs() -> Annotated[str, Label("hangs")]:
    return "it goes on when it is told to end"
"""


async def test_a_client_is_asked_once_it_is_connected(box, written, said, caplog):
    written.load("its_clients", CLIENTS)
    checks = await box.get(Checks)
    assert await checks.ready() == {}
    found = await box.get(Client, "broker")
    await box.get(Client, "mute")
    assert await checks.ready() == {"client broker": True}
    found.up = False
    for _ in range(3):
        assert await checks.ready() == {"client broker": False}
        assert await checks.live() == {}
    found.up = True
    assert await checks.ready() == {"client broker": True}
    assert said() == [
        ("WARNING", "not ready: client broker"),
        ("INFO", "client broker is well now"),
    ]
    error = caplog.records[0].exc_info[1]
    assert isinstance(error, Unavailable)
    assert "10.0.0.7 refused" in error.log_fields()["cause"]


async def test_a_client_that_can_not_be_ended_is_asked_once_until_it_has(box, written):
    module = written.load("its_clients", CLIENTS)
    await box.get(Client, "hangs")
    clients = await box.get(Clients)
    for _ in range(3):
        found = await clients.ping_all(within=0.01)
        assert isinstance(found["hangs"].error, TimeoutError)
    assert module.ASKED == [1]
    module.END.set()
    await asyncio.sleep(0.01)
    assert (await clients.ping_all())["hangs"].well


# --- The app's own --------------------------------------------------------------------


async def test_a_check_has_its_needs_and_raises_or_returns_false(box, said):
    box.provide(list, room := [1])
    asked = []

    async def has_room(room: list, moment: Ready):
        asked.append(moment)
        if not room:
            raise Unavailable("the disk is full")

    box.hook(Ready, has_room)
    box.hook(Ready, lambda: len(room) < 5)
    checks = await box.get(Checks)
    assert await checks.ready() == {"has_room": True, "<lambda>": True}
    assert asked == [Ready()]
    room.clear()
    assert await checks.ready() == {"has_room": False, "<lambda>": True}
    room.extend(range(9))
    assert await checks.ready() == {"has_room": True, "<lambda>": False}
    assert [line for _, line in said()] == [
        "not ready: has_room",
        "has_room is well now",
        "not ready: <lambda>",
    ]


@pytest.mark.parametrize("error", [ZeroDivisionError("oops"), SystemExit(3)])
async def test_a_wrong_check_fails_alone_and_is_said_once(box, said, error):
    def wrong():
        raise error

    def missing(nothing: bytes): ...

    def cancelled():
        raise asyncio.CancelledError

    for each in (wrong, missing, cancelled, lambda: None):
        box.hook(Live, each)
    checks = await box.get(Checks)
    for _ in range(3):
        assert list((await checks.live()).values()) == [False, False, False, True]
    assert [level for level, _ in said()].count("ERROR") >= 2
    assert len(said()) == 3


async def test_why_is_said_again_when_it_is_something_else(box, said):
    errors = [Unavailable("1"), Unavailable("2"), KeyError(), Unavailable("3"), None]

    def flaky():
        if (error := errors.pop(0)) is not None:
            raise error

    box.hook(Ready, flaky)
    checks = await box.get(Checks)
    while errors:
        await checks.ready()
    levels = ["WARNING", "ERROR", "INFO"]
    assert [level for level, _ in said()] == levels


async def test_one_that_hangs_costs_the_others_nothing(box):
    async def hangs():
        await asyncio.Event().wait()

    box.hook(Ready, hangs)
    box.hook(Ready, _fine)
    checks = await box.get(Checks)
    async with asyncio.timeout(1):
        found = await checks.ready(within=0.02)
        assert found == {"hangs": False, "_fine": True}


def _fine() -> None: ...


async def test_one_that_can_not_be_ended_is_asked_once_until_it_has(box):
    begun, end = [], asyncio.Event()

    async def stubborn():
        begun.append(1)
        while not end.is_set():
            try:
                await end.wait()
            except asyncio.CancelledError:
                continue

    box.hook(Ready, stubborn)
    box.hook(Live, type("", (), {"stubborn": staticmethod(_fine)}).stubborn)
    checks = await box.get(Checks)
    for _ in range(4):
        assert await checks.ready(within=0.01) == {"stubborn": False}
    assert begun == [1]
    end.set()
    await asyncio.sleep(0.01)
    assert await checks.ready(within=0.01) == {"stubborn": True}


async def test_a_check_of_another_moment_by_the_same_name_is_another(box):
    """Else one that hangs for /ready would have the app killed."""

    def named(made):
        made.__qualname__ = "disk"
        return made

    @named
    async def one():
        while True:
            try:
                await asyncio.sleep(0.2)
                return
            except asyncio.CancelledError:
                continue

    box.hook(Ready, one)
    box.hook(Live, named(lambda: None))
    checks = await box.get(Checks)
    assert await checks.ready(within=0.01) == {"disk": False}
    assert await checks.live() == {"disk": True}


async def test_two_who_ask_at_once_share_it_and_one_may_give_up(box):
    asked, who = [], ContextVar("who", default="nobody")

    async def slow():
        asked.append(who.get())
        await asyncio.sleep(0.03)

    box.hook(Ready, slow)
    checks = await box.get(Checks)
    who.set("the first")
    first = asyncio.create_task(checks.ready())
    others = [asyncio.create_task(checks.ready()) for _ in range(3)]
    await asyncio.sleep(0.01)
    first.cancel()
    assert await asyncio.gather(*others) == [{"slow": True}] * 3
    assert asked == ["nobody"]
    await checks.ready()
    assert len(asked) == 2


async def test_started_asks_its_own_hooks_until_they_were_well_once(box):
    there, asked = {"warm": False}, []

    def warm():
        asked.append("warm")
        return there["warm"]

    def down():
        raise Unavailable("the router is away")

    box.hook(Ready, down)  # which is no reason to start the app again
    box.hook(Started, warm)
    checks = await box.get(Checks)
    assert await checks.started() == {"warm": False}
    there["warm"] = True
    assert await checks.started() == {"warm": True}
    there["warm"] = False
    asked.clear()
    assert await checks.started() == {}
    assert asked == []


def test_a_round_that_failed_has_started_and_one_under_way_has_not(run):
    seen = run("""
@worker(every=5)
async def poll(): raise Unavailable("the router is away")

@worker(every=5)
async def slow(checks: Checks, app: Run):
    while "worker poll" not in SEEN[-1:]:
        found = await checks.started()
        if found.get("worker poll"): SEEN.extend([found, "worker poll"])
        await asyncio.sleep(0.001)
    SEEN.append(await checks.ready())
    app.stop()
""")
    assert seen[0] == {"worker poll": True, "worker slow": False}
    assert seen[2] == {"worker poll": False, "worker slow": False}


async def test_one_that_is_told_to_stop_while_it_is_asked_is_not_ready(box):
    box.provide(Run, run := Run("acme", 5))
    box.hook(Ready, run.stop)
    checks = await box.get(Checks)
    assert await checks.ready() == {"stopping": False}


async def test_a_method_is_asked_once_its_object_is_there(box):
    class Disk:
        def check(self):
            return False

    Disk.check.__qualname__ = "Disk.check"
    Disk.__qualname__ = "Disk"
    hooks.hook(Ready)(Disk.check)
    checks = await box.get(Checks)
    assert await checks.ready() == {}
    box.provide(Annotated[Disk, Label("a")], Disk())
    box.provide(Annotated[Disk, Label("b")], Disk())
    assert await checks.ready() == {"Disk.check": False, "Disk.check 2": False}
