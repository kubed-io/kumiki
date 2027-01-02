"""All of a type: ``container.get_all``, and ``dict[str, Redis]`` as a need."""

from __future__ import annotations

import abc
import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Annotated, Any, Protocol

import pytest
from pydantic import BaseModel

from kubed.core import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    App,
    Client,
    Container,
    Label,
    Recipe,
    Setting,
)
from kubed.core.errors import Missing, Miswired, Unavailable

pytestmark = pytest.mark.unit


class Redis:
    def __init__(self, name: str = "") -> None:
        self.name = name


class Exporter(abc.ABC):
    @abc.abstractmethod
    def export(self) -> str: ...


class Shape(Protocol): ...


class Card(BaseModel):
    title: str


def labelled(label: str, kind: Any = Redis) -> Any:
    return Annotated[kind, Label(label)]


def box(*labels: str, lifetime: str = SINGLETON) -> Container:
    """One with a Redis of each label, and ``""`` for the one without."""
    made = Container(app=__name__)
    for label in labels:
        key = labelled(label) if label else Redis
        made.register(key, Recipe(lambda label=label: Redis(label), lifetime))
    return made


def asking(kind: Any, *default: Any) -> Any:
    def ask(wanted):
        return wanted

    ask.__annotations__ = {"wanted": kind}
    ask.__defaults__ = default or None
    return ask


def names(found: dict[str, Redis]) -> dict[str, str]:
    return {label: each.name for label, each in found.items()}


# -- get_all ---------------------------------------------------------------------------


async def test_each_is_what_get_gives_and_the_one_without_a_label_has_no_name():
    c = box("cache", "", "jobs")
    c.provide(labelled("made"), Redis("made"))
    found = await c.get_all(Redis)
    assert names(found) == {"": "", "cache": "cache", "jobs": "jobs", "made": "made"}
    for label, each in found.items():
        assert each is await c.get(Redis, label or None)
    again = await c.get_all(Redis)
    assert again == found and again is not found  # nobody changes another one's


async def test_none_is_an_empty_one():
    assert await Container().get_all(Redis) == {}
    assert await Container().get_all(Client) == {}


async def test_an_interface_has_those_that_are_registered_as_it():
    class Csv(Exporter):
        def export(self) -> str:
            return "csv"

    c = Container()
    c.register(Csv, Recipe(Csv, SINGLETON))
    assert await c.get_all(Exporter) == {}
    c.register(labelled("csv", Exporter), Recipe(Csv, SINGLETON))
    assert [each.export() for each in (await c.get_all(Exporter)).values()] == ["csv"]


async def test_a_label_is_an_error():
    with pytest.raises(TypeError, match="all of a type have no one label"):
        await box("a").get_all(labelled("a"))


async def test_the_first_that_fails_ends_it_and_names_itself():
    c = box("a", "z")

    def fails() -> Redis:
        raise Unavailable("it is down")

    c.register(labelled("b"), Recipe(fails, SINGLETON))
    c.register(labelled("c"), Recipe(lambda: pytest.fail("not made"), SINGLETON))
    for ask in (c.get_all(Redis), c.call(asking(dict[str, Redis]))):
        with pytest.raises(Unavailable, match="it is down") as raised:
            await ask
        assert raised.value.building == "Redis labelled 'b'"
    assert (await c.get(Redis, "a")).name == "a"


async def test_one_that_gives_none_is_not_there():
    c = box("a")
    c.register(labelled("b"), Recipe(lambda: None, SINGLETON))
    assert list(await c.get_all(Redis)) == ["a"]


async def test_removed_and_moved():
    c = box("a", "b", "")
    c.remove(Redis, "a")
    c.move(Redis, "b", "c")
    c.move(Redis, None, "d")
    assert names(await c.get_all(Redis)) == {"c": "b", "d": ""}


async def test_two_that_fill_one_label_are_an_error(written):
    source = (
        "from kubed.core import KubedModule, Label, provide\n"
        "from typing import Annotated\n"
        f"from {__name__} import Redis\n"
        "class Plug(KubedModule): ...\n"
        "@provide\ndef one() -> Annotated[Redis, Label('a')]: return Redis('x')\n"
    )
    app = App("acme", file=None, autoload=False)
    for name in ("one_plug", "two_plug"):
        app.load(written.load(name, source).Plug)
    with pytest.raises(Missing, match="more than one module fills Redis labelled 'a'"):
        await app.container.get_all(Redis)


async def test_an_override_is_in_its_place_and_one_more_is_there():
    c = box("a", "")
    c.overrides[labelled("a")] = Redis("fake")
    c.overrides[labelled("new")] = Redis("new")
    assert names(await c.get_all(Redis)) == {"": "", "a": "fake", "new": "new"}
    c.overrides[dict[str, Redis]] = {"all": Redis("mine")}
    assert list(await c.call(asking(dict[str, Redis]))) == ["all"]


# -- as a need -------------------------------------------------------------------------


async def test_who_needs_all_of_them():
    c = box("a", "b")

    class Flow:
        def __init__(self, redis: dict[str, Redis]) -> None:
            self.redis = redis

    Flow.__init__.__annotations__ = {"redis": dict[str, Redis]}
    c.register(Flow, Recipe(Flow, SINGLETON))
    flow = await c.get(Flow)
    assert names(flow.redis) == {"a": "a", "b": "b"}
    assert flow.redis["a"] is await c.get(Redis, "a")
    assert list(c.build_now(Flow).redis) == ["a", "b"]
    assert await c.get(dict[str, Redis]) == flow.redis


@pytest.mark.parametrize(
    "kind", [dict[str, "Redis"], dict[str, Redis], dict[str, Redis] | None]
)
async def test_the_ways_to_write_it(kind):
    c = box("a")
    assert list(await c.call(asking(kind))) == ["a"]
    assert list(await c.call(asking(kind, {"mine": 1}))) == ["a"]
    assert list(c.needs_of(asking(kind))) == ["wanted"]


async def test_when_there_is_none():
    c = Container(app=__name__)
    assert await c.call(asking(dict[str, Redis])) == {}
    assert c.build_now(asking(dict[str, Redis])) == {}
    assert await c.call(asking(dict[str, Redis] | None)) is None
    assert await c.call(asking(dict[str, Redis], {"mine": 1})) == {"mine": 1}


@pytest.mark.parametrize("kind", [dict[str, int], dict[int, Redis], dict[str, Card]])
async def test_what_is_an_argument(kind):
    """Also when an ``int`` is registered: nothing says that it is meant."""
    c = box("a")
    c.provide(labelled("port", int), 1)
    assert not c.needs_of(asking(kind))
    with pytest.raises(Miswired, match="'wanted', which has no registered type"):
        await c.call(asking(kind))


@pytest.mark.parametrize("kind", [Exporter, Shape])
async def test_only_the_container_has_what_fills_an_interface(kind):
    c = Container()
    needs = c.needs_of(asking(dict[str, kind]))
    assert list(needs) == ["wanted"] and await needs.fill() == {"wanted": {}}


async def test_it_is_a_need_of_a_request_once_there_is_one():
    c = Container()
    assert not c.needs_of(asking(dict[str, Redis]))
    c.provide(labelled("a"), one := Redis())
    needs = c.needs_of(asking(dict[str, Redis]))
    assert await needs.fill() == {"wanted": {"a": one}}


@pytest.mark.parametrize("kind", [list[Redis], Mapping[str, Redis]])
async def test_there_is_one_way_and_the_error_says_it(kind):
    with pytest.raises(Miswired, match=r"come as dict\[str, .*Redis\]$"):
        await box("a").call(asking(kind))


async def test_the_error_says_why_there_is_none():
    with pytest.raises(Miswired, match=r"There is no Card\. .* is a pydantic model"):
        await Container(app=__name__).call(asking(dict[str, Card]))


async def test_no_key_of_the_config_is_meant():
    for kind in (Setting, Setting[int]):
        assert not Container().needs_of(asking(dict[str, kind]))


async def test_a_class_that_nothing_registers_is_built_when_there_is_one(written):
    module = written.load(
        "acme.main",
        """
        from dataclasses import dataclass
        from typing import Annotated
        from kubed.core import Label, provide
        class Redis: ...
        class Flow:
            def __init__(self, redis: dict[str, Redis]): self.redis = redis
        @dataclass
        class Card: title: str
        @dataclass
        class Deck: cards: dict[str, Card]
        def play(flow: Flow, deck: Deck): ...
        """,
    )
    assert not Container(app="acme").needs_of(module.play)
    c = Container(app="acme")
    c.provide(labelled("a", module.Redis), module.Redis())
    needs = c.needs_of(module.play)
    assert list(needs) == ["flow"]  # and the deck is of the request
    assert list((await needs.fill())["flow"].redis) == ["a"]


# -- how long they live ----------------------------------------------------------------


async def test_what_is_for_one_call():
    c = box("a", "b", lifetime=TRANSIENT)
    ask = asking(dict[str, Redis])
    async with c.in_call():
        found = await c.call(ask)
        assert found == await c.get_all(Redis)
        assert found["a"] is await c.get(Redis, "a")
    assert found["a"] is not (await c.get_all(Redis))["a"]


async def test_what_has_to_be_closed_needs_a_call():
    c, seen = box("a"), []

    class Session(Redis):
        async def __aenter__(self) -> Session:
            return self

        async def __aexit__(self, *_: object) -> None:
            seen.append("closed")

    c.register(labelled("s"), Recipe(Session, TRANSIENT))
    with pytest.raises(Miswired, match="labelled 's' is opened for one call"):
        await c.get_all(Redis)
    async with c.in_call():
        assert list(await c.get_all(Redis)) == ["a", "s"]
        assert seen == []
    assert seen == ["closed"]


@pytest.mark.parametrize("lifetime", [TRANSIENT, SESSION])
async def test_what_is_shared_can_not_need_one_that_lives_shorter(lifetime):
    c = box("a", "c")
    c.provide(int, 1)
    by = int if lifetime == SESSION else None
    c.register(labelled("b"), Recipe(Redis, lifetime, by))
    c.register(list, Recipe(asking(dict[str, Redis]), SINGLETON))
    with pytest.raises(Miswired, match=f"on Redis labelled 'b', a {lifetime}: a long"):
        await c.get(list)
    assert c.lifetime_of(dict[str, Redis]) == lifetime
    with pytest.raises(Missing, match=f"is a {lifetime}: resolve"):
        await c.resolve_outside_call(dict[str, Redis])
    if lifetime == SESSION:
        with pytest.raises(Missing, match="Redis labelled 'b' is a session"):
            await c.call(asking(dict[str, Redis]))


# -- a loop ----------------------------------------------------------------------------


@pytest.mark.parametrize("now", [True, False])
async def test_one_of_them_that_needs_them_all_is_a_loop(now):
    c = box("a")
    c.register(labelled("b"), Recipe(asking(dict[str, Redis]), SINGLETON))
    said = r"labelled 'b' -> dict\[str, .*Redis\] -> Redis labelled 'b' is a cycle"
    with pytest.raises(Miswired, match=said):
        if now:
            c.build_now(asking(labelled("b")))
        async with asyncio.timeout(1):
            await c.get(Redis, "b")


async def test_a_loop_by_hand():
    c = box("a")

    async def by_hand(container) -> Redis:
        return (await c.get_all(Redis))["a"]

    by_hand.__annotations__ = {"container": Container}
    c.provide(Container, c)
    c.register(labelled("b"), Recipe(by_hand, SINGLETON))
    with pytest.raises(Miswired, match=r"'b' -> dict.* -> Redis labelled 'b' is a"):
        async with asyncio.timeout(1):
            await c.get_all(Redis)


# -- with an @each ---------------------------------------------------------------------

HEAD = "from typing import Annotated\nfrom kubed.core import *\n"
PLUG = """
SEEN = []
class Redis:
    def __init__(self, url): self.url = url
class Plug(KubedModule): ...
setting("url", str, default="url")
@client(ping=lambda it: None)
def redis(url: Setting[str]) -> Redis: return Redis(url)
"""
ALL = "@each(Redis)\ndef several(): SEEN.append(1); return {'a': 'url-a', 'b': 'url-b'}"


@pytest.fixture
def app(written):
    def make(source: str) -> tuple[App, Any]:
        plug = written.load("redis_plug", HEAD + PLUG)
        written.load("acme.main", f"{HEAD}from redis_plug import *\n{source}")
        app = App("acme", file="acme.main", autoload=False)
        app.load(plug.Plug)
        return app, plug

    return make


async def test_those_of_an_each(app):
    app, module = app(ALL)
    c = app.container
    found = await c.get_all(module.Redis)
    assert {k: v.url for k, v in found.items()} == {
        "": "url",
        "a": "url-a",
        "b": "url-b",
    }
    assert found["a"] is await c.get(module.Redis, "a")
    clients = await c.get_all(Client)
    assert clients == {"redis": found[""], "redis.a": found["a"], "redis.b": found["b"]}
    assert module.SEEN == [1]
    with pytest.raises(Missing, match="needs the event loop"):
        c.build_now(asking(dict[str, module.Redis]))
    with pytest.raises(Missing, match="needs the event loop"):
        c.build_now(asking(dict[str, Client]))


@pytest.mark.parametrize("default", ["", ", default='a'"])
async def test_the_one_that_says_how_is_none_of_them(app, default):
    app, module = app(
        "remove(Setting, 'url')\n" + ALL.replace("Redis)", f"Redis{default})")
    )
    assert list(await app.container.get_all(module.Redis)) == ["a", "b"]


async def test_one_of_an_each_that_was_moved_and_one_removed(app):
    app, module = app(ALL)
    app.container.move(module.Redis, "a", "z")
    app.container.remove(module.Redis, "b")
    found = await app.container.get_all(module.Redis)
    assert {k: v.url for k, v in found.items()} == {"": "url", "z": "url-a"}


@pytest.mark.parametrize("kind", ["Redis", "Client"])
async def test_an_each_that_needs_all_of_what_it_lists_is_a_loop(app, kind):
    app, module = app(f"@each(Redis)\ndef several(all: dict[str, {kind}]): return {{}}")
    with pytest.raises(Miswired, match="@each several is a cycle"):
        async with asyncio.timeout(1):
            await app.container.get_all(getattr(module, kind))


async def test_settings_are_read_for_no_lifetime(app):
    app, module = app(ALL)
    app.container.register(list, Recipe(asking(dict[str, module.Redis]), SINGLETON))
    assert app.container.lifetime_of(dict[str, module.Redis]) == SINGLETON
    assert module.SEEN == []
    assert len(await app.container.get(list)) == 3


# -- in an app -------------------------------------------------------------------------


def test_a_command_a_hook_and_a_worker_have_them(app, capsys):
    app, module = app(
        """
class Shape: ...
@provide
def round() -> Annotated[Shape, Label("round")]: return Shape()
@hook("command:go:before")
def begin(shapes: dict[str, Shape]): SEEN.append(["hook", *shapes])
@command
async def go(shapes: dict[str, Shape], poll: Annotated[Worker, Label("poll")]):
    SEEN.append(["command", *shapes])
    await poll.start()
    await poll.stop()
@worker(every=60)
async def poll(shapes: dict[str, Shape]): SEEN.append(["worker", *shapes])
"""
    )
    module.SEEN.clear()
    assert app.run("go") == 0
    assert app.run("go", "--help") == 0
    assert "shapes" not in capsys.readouterr().out
    assert module.SEEN[:2] == [["hook", "round"], ["command", "round"]]


async def test_an_iterator_gives_them_too():
    """A factory that yields is for one call, as is who needs all of those."""
    c = Container()

    async def opened() -> AsyncIterator[Redis]:
        yield Redis("open")

    from contextlib import asynccontextmanager

    c.register(labelled("a"), Recipe(asynccontextmanager(opened), TRANSIENT))
    c.register(list, Recipe(asking(dict[str, Redis]), TRANSIENT))
    async with c.in_call():
        assert names(await c.get(list)) == {"a": "open"}
