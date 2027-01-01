"""``Clients`` starts, stops and asks what an app talks to, when the app says so."""

from __future__ import annotations

import asyncio
import textwrap
from contextvars import ContextVar
from typing import Annotated, Any

import pytest

from kubed.core import (
    SINGLETON,
    TRANSIENT,
    App,
    Checks,
    Client,
    Clients,
    Container,
    Label,
    Recipe,
    client,
)
from kubed.core.errors import Missing, Miswired, Unavailable

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio
from typing import Annotated
from kubed.core import *
from kubed.core import App
SEEN = []
class Http:
    def __init__(self): SEEN.append("made http")
    async def aclose(self): SEEN.append("closed http")
class Router:
    def __init__(self, http=None): SEEN.append("made router")
    async def log_in(self): SEEN.append("in")
    async def log_out(self): SEEN.append("out")
class Weather:
    def __init__(self, key="key"): SEEN.append("made weather")
"""
# The router is listed before what it needs.
ROUTER = """
@client(start="log_in", stop="log_out")
def router(http: Http) -> Router: return Router(http)
@client(start=lambda it: SEEN.append("started http"), stop="aclose")
def session() -> Http: return Http()
@client
def weather() -> Weather: return Weather()
"""


class Steps:
    """A client that says where it is, and goes on when it is let."""

    def __init__(self, *fails: str) -> None:
        self.seen: list[str] = []
        self.fails = fails
        self.may = asyncio.Event()

    async def start(self) -> None:
        await self._do("start")

    async def stop(self) -> None:
        await self._do("stop")

    async def _do(self, what: str) -> None:
        self.seen.append(what)
        try:
            await self.may.wait()
        except asyncio.CancelledError:
            self.seen.append(f"no {what}")
            raise
        if what in self.fails:
            raise Unavailable(f"can't {what}")
        self.seen.append(f"{what}ed")


@pytest.fixture
def make(written):
    def made(*sources: str) -> tuple[App, Any]:
        source = HEAD + "".join(map(textwrap.dedent, sources))
        module = written.load("acme.main", source)
        return App("acme", file="acme.main", autoload=False, version="1"), module

    return made


def a_box() -> Container:
    box = Container()
    box.provide(Container, box)  # as an app does
    return box


async def of(**things: Any) -> Clients:
    """A service over ``things``, each a client by its name."""
    box = a_box()
    for name, thing in things.items():
        box.provide(Annotated[Client, Label(name)], thing)
    return await box.get(Clients)


# -- all of them -----------------------------------------------------------------------


def test_each_starts_after_what_it_was_made_with_and_stops_before(make):
    app, module = make(
        ROUTER,
        """
        @command
        async def go(clients: Clients):
            SEEN.append(clients.list())
            await clients.start_all()
            SEEN.append(clients.list())
            await clients.start_all()
            await clients.stop_all()
            SEEN.append(clients.list())
            await clients.stop_all()
        """,
    )
    assert app.run("go") == 0
    names = ["router", "session", "weather"]
    assert [
        dict.fromkeys(names, "not made"),
        "made http",
        "made router",
        "started http",
        "in",
        "made weather",
        {"router": "started", "session": "started", "weather": "made"},
        "out",
        "closed http",
        {"router": "stopped", "session": "stopped", "weather": "made"},
    ] == module.SEEN


def test_nothing_calls_it_by_itself(make):
    app, module = make(ROUTER, "@command\ndef go(router: Router): ...")
    assert app.run("go") == 0
    assert module.SEEN == ["made http", "made router"]


async def test_to_stop_all_makes_none_and_stops_what_the_app_started(make):
    app, module = make(ROUTER)
    clients = await app.container.get(Clients)
    await clients.stop_all()
    await clients.stop("router")
    assert module.SEEN == []
    await (await app.container.get(module.Router)).log_in()
    await clients.stop_all()
    assert module.SEEN[-3:] == ["in", "out", "closed http"]


async def test_one_that_fails_keeps_no_other_from_it_and_all_errors_come(make):
    app, module = make(
        """
        def fails(_): raise Unavailable("the line is dead")
        @client
        def first() -> Router: raise Unavailable("it is away")
        @client(start=fails, stop=fails)
        def second() -> Http: return Http()
        @client(start=lambda it: SEEN.append("third"), stop=lambda it: SEEN.append("end"))
        def third() -> Weather: return Weather()
        """
    )
    clients = await app.container.get(Clients)
    with pytest.raises(ExceptionGroup, match="not all clients have started") as raised:
        await clients.start_all()
    first, second = raised.value.exceptions
    assert (str(first), str(second)) == ("it is away", "the line is dead")
    assert second.__notes__ == ["In the client second"]
    states = {"first": "not made", "second": "made", "third": "started"}
    assert clients.list() == states
    module.SEEN.clear()
    with pytest.raises(ExceptionGroup, match="not all clients have stopped"):
        await clients.stop_all()
    assert module.SEEN == ["end"]
    assert clients.list() == {**states, "third": "stopped"}


def test_what_was_foreseen_is_a_line_for_whoever_runs_the_app(make, capsys):
    app, _ = make(
        """
        @client(start=lambda it: (_ for _ in ()).throw(Unavailable("it is down")))
        def http() -> Http: return Http()
        @command
        async def go(clients: Clients): await clients.start_all()
        """
    )
    with pytest.raises(Unavailable, match="it is down") as raised:
        app.run("go")
    assert app.report(raised.value) == 1
    assert "it is down" in capsys.readouterr().err


async def test_an_app_that_has_none():
    clients = await a_box().get(Clients)
    await clients.start_all()
    await clients.stop_all()
    assert clients.list() == await clients.ping_all() == {}
    for does in (clients.start, clients.stop):
        with pytest.raises(Missing):
            await does("broker")


# -- by name ---------------------------------------------------------------------------


async def test_one_by_its_name(make):
    app, module = make(ROUTER)
    clients = await app.container.get(Clients)
    await clients.start("router")
    assert module.SEEN == ["made http", "made router", "in"]
    assert clients.list()["session"] == "made"  # which the app starts first
    await clients.stop("router")
    await clients.stop("router")
    await clients.start("weather")
    assert module.SEEN[3:] == ["out", "made weather"]
    await clients.start("router")
    assert module.SEEN[-1] == "in"
    for does in (clients.start, clients.stop):
        with pytest.raises(Missing, match="the labels are 'router', 'session'"):
            await does("ruter")


async def test_one_that_was_moved_has_both_names(make):
    app, _ = make(ROUTER)
    app.container.move(Client, "router", "gateway")
    clients = await app.container.get(Clients)
    await clients.start("router")
    assert clients.list()["gateway"] == "started"
    await clients.stop("router")
    assert clients.list() == {
        "gateway": "stopped",
        "session": "made",
        "weather": "not made",
    }


async def test_those_of_an_each(make):
    app, module = make(
        """
        class Broker:
            def __init__(self, url): self.url = url
            def start(self): SEEN.append(f"start {self.url}")
            def stop(self): SEEN.append(f"stop {self.url}")
        setting("url", str, default="one")
        @client
        def broker(url: Setting[str]) -> Broker: return Broker(url)
        @each(Broker)
        def brokers(): return {"a": "url-a", "b": "url-b"}
        """
    )
    clients = await app.container.get(Clients)
    await clients.start("broker.b")
    assert clients.list() == {"broker": "not made", "broker.b": "started"}
    await clients.start_all()
    await clients.stop("broker.b")
    await clients.stop_all()
    assert [
        *("start url-b", "start one", "start url-a"),
        *("stop url-b", "stop url-a", "stop one"),
    ] == module.SEEN


# -- what it calls ---------------------------------------------------------------------


async def test_it_calls_what_the_decorator_says_or_the_method_of_that_name(make):
    app, module = make(
        """
        class Own:
            def start(self): SEEN.append("its own")
            def begin(self): SEEN.append("begun")
            stop = "no method"
            def __getattr__(self, name): return lambda: SEEN.append(f"any {name}")
        @client
        def one() -> Annotated[Own, Label("one")]: return Own()
        @client(start="begin", stop="halt")
        def two() -> Annotated[Own, Label("two")]: return Own()
        """
    )
    clients = await app.container.get(Clients)
    await clients.start_all()
    await clients.stop_all()
    assert (await clients.ping_all()) == {"one": (None, None, 0.0)}
    assert module.SEEN == ["its own", "begun", "any halt"]


async def test_one_with_nothing_to_start_is_there_again_after_it_was_stopped():
    class Redis:
        def stop(self) -> None: ...
        def ping(self) -> None: ...

    clients = await of(redis=Redis())
    await clients.stop("redis")
    assert clients.list() == {"redis": "stopped"} and not await clients.ping_all()
    await clients.start("redis")
    assert clients.list() == {"redis": "made"}
    assert (await clients.ping_all())["redis"].well


@pytest.mark.parametrize("way", ["start", "stop", "ping"])
def test_what_the_decorator_takes(way):
    with pytest.raises(TypeError, match=f"{way}= is a function or the name of a meth"):
        client(**{way: 3})


async def test_one_that_is_made_for_each_call_is_for_who_uses_it(make):
    app, module = make(ROUTER)
    app.container.register(module.Router, Recipe(module.Router, TRANSIENT))
    clients = await app.container.get(Clients)
    with pytest.raises(Miswired, match="router is made for one call or session"):
        await clients.start("router")
    await clients.start_all()
    assert clients.list()["router"] == "not made"
    assert "in" not in module.SEEN and "started http" in module.SEEN


async def test_one_that_there_is_not(make):
    app, _ = make("@client\ndef http() -> Http: return None")
    clients = await app.container.get(Clients)
    await clients.start_all()
    with pytest.raises(Missing, match="what makes it gives none"):
        await clients.start("http")
    await clients.stop("http")
    assert clients.list() == {"http": "not made"}


async def test_one_that_was_forgotten_is_made_and_started_anew(make):
    app, module = make(ROUTER)
    clients = await app.container.get(Clients)
    await clients.start("session")
    app.container.forget(await app.container.get(module.Http))
    assert clients.list()["session"] == "not made"
    await clients.start("session")
    assert module.SEEN == ["made http", "started http"] * 2


# -- more than one who asks ------------------------------------------------------------


async def test_who_starts_what_is_starting_waits_for_it():
    clients = await of(one=(steps := Steps()))
    starts = [asyncio.create_task(clients.start("one")) for _ in range(3)]
    await asyncio.sleep(0)
    starts[0].cancel()
    await asyncio.sleep(0.01)
    stops = asyncio.create_task(clients.stop_all())
    await asyncio.sleep(0.01)
    assert steps.seen == ["start"] and not any(each.done() for each in starts[1:])
    steps.may.set()
    await asyncio.gather(*starts[1:], stops)
    assert steps.seen == ["start", "started", "stop", "stoped"]
    assert clients.list() == {"one": "stopped"}


async def test_all_who_wait_get_its_error_and_it_can_be_tried_again():
    clients = await of(one=(steps := Steps("start")))
    starts = [asyncio.create_task(clients.start("one")) for _ in range(2)]
    await asyncio.sleep(0.01)
    steps.may.set()
    for each in starts:
        with pytest.raises(Unavailable, match="can't start"):
            await each
    assert steps.seen == ["start"] and clients.list() == {"one": "made"}
    steps.fails = ()
    await clients.start("one")
    assert clients.list() == {"one": "started"}


async def test_when_nobody_waits_any_more_it_is_ended():
    clients = await of(one=(steps := Steps()))
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await clients.start("one")
    again = asyncio.create_task(clients.start("one"))  # while that one is ending
    await asyncio.sleep(0.01)
    steps.may.set()
    await again
    assert steps.seen == ["start", "no start", "start", "started"]


async def test_one_that_is_cancelled_from_inside_does_not_cancel_who_asked():
    def start(_: Any) -> None:
        raise asyncio.CancelledError

    clients = await of(one=(odd := type("Odd", (), {"start": start}))())
    assert odd
    with pytest.raises(RuntimeError, match="the client one was cancelled"):
        await clients.start("one")


async def test_a_way_out_of_the_process_comes_out_of_whoever_asked():
    def start(_: Any) -> None:
        raise SystemExit(3)

    clients = await of(one=type("Odd", (), {"start": start})())
    with pytest.raises(SystemExit):
        await clients.start("one")
    assert clients.list() == {"one": "made"}


async def test_it_has_nothing_of_who_started_it():
    who: ContextVar[str] = ContextVar("who", default="nobody")
    seen = []

    class Reads:
        async def start(self) -> None:
            seen.append(who.get())

    clients = await of(one=Reads())
    who.set("bob")
    await clients.start("one")
    assert seen == ["nobody"]


# -- whether they are well -------------------------------------------------------------


async def test_one_that_was_stopped_has_no_say_in_whether_the_app_is_ready():
    class Broker:
        up = False

        def ping(self) -> bool:
            return self.up

        def stop(self) -> None: ...

    box = a_box()
    box.provide(Annotated[Client, Label("broker")], Broker())
    checks, clients = await box.get(Checks), await box.get(Clients)
    assert await checks.ready() == {"client broker": False}
    await clients.stop_all()
    assert await checks.ready() == {}


async def test_an_apps_own_service_is_what_the_probes_ask():
    class Ours(Clients):
        async def ping_all(self, *, within: float = 5.0) -> dict[str, Any]:
            return {}

    box = a_box()
    box.register(Clients, Recipe(Ours, SINGLETON))
    box.provide(Annotated[Client, Label("broker")], type("B", (), {"ping": None})())
    assert await (await box.get(Checks)).ready() == {}
