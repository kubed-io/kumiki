"""``container.needs_of``: the needs of a function that somebody else calls."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Annotated

import pytest

from kubed.core import (
    SINGLETON,
    TRANSIENT,
    App,
    Container,
    KubedError,
    Label,
    Recipe,
    Run,
)

pytestmark = pytest.mark.unit


class Redis: ...


class Work:
    """Lives for one call."""

    open = True


@pytest.fixture
def container() -> Container:
    @asynccontextmanager
    async def work():
        made = Work()
        yield made
        made.open = False

    c = Container()
    c.register(Redis, Recipe(Redis, SINGLETON))
    c.register(Work, Recipe(work, TRANSIENT))
    return c


async def test_it_says_what_is_filled_and_what_is_left_and_fills_it(container):
    def show(name: str, redis: Redis, *, work: Work, loud: bool = False) -> str:
        return f"{name} {type(redis).__name__} {work.open} {loud}"

    needs = container.needs_of(show)
    assert needs == {"redis": Redis, "work": Work}
    assert [str(each) for each in needs.left] == ["name: str", "loud: bool = False"]
    assert needs.signature.return_annotation is str
    assert not container.built

    async with container.in_call():
        filled = await needs.fill()
        again = await needs.fill()
        assert show("bob", **filled) == "bob Redis True False"
    assert filled == again
    assert not filled["work"].open


async def test_what_is_taken_out_is_left(container):
    def show(redis: Redis, work: Work): ...

    needs = container.needs_of(show)
    del needs["work"]
    assert [each.name for each in needs.left] == ["work"]
    assert list(await needs.fill()) == ["redis"]


async def test_a_label_that_nothing_has_is_an_error_and_never_the_callers(container):
    def show(motto: Annotated[bytes, Label("motto")] = b"none"): ...

    needs = container.needs_of(show)
    assert needs.left == []
    with pytest.raises(KubedError, match="bytes labelled 'motto' is not registered"):
        await needs.fill()


SHOP = """
from kubed.core import Config, Label, Property, each, key, provide
from typing import Annotated
key("size", int, 3)
class Conn:
    def __init__(self, url): self.url = url
class Settings(Config):
    url: str = "none"
from kubed.core import config
@config("conn")
class ConnSettings(Settings): ...
@provide
def conn(conn: Property[ConnSettings]) -> Conn: return Conn(conn.url)
@each(Conn)
def conns(): return {"orders": ConnSettings(url="orders")}
def one(conn: Annotated[Conn | None, Label("orders")]): ...
def none(conn: Annotated[Conn | None, Label("lost")]): ...
def size(size: Property[int]): ...
def wrong(size: Property[str]): ...
"""


async def test_they_are_filled_as_those_of_a_factory_are(written):
    shop = written.load("acme.main", SHOP)
    container = App("acme", file="acme.main", autoload=False).container

    async def filled(function):
        needs = container.needs_of(function)
        (value,) = (await needs.fill()).values()
        assert (await needs.fill()) == {**needs, next(iter(needs)): value}
        return value

    assert (await filled(shop.one)).url == "orders"
    assert await filled(shop.none) is None
    assert await filled(shop.size) == 3
    needs = container.needs_of(shop.wrong)
    for _ in range(2):
        with pytest.raises(KubedError, match="is int, and wrong asks for str"):
            await needs.fill()


async def test_a_call_can_be_a_part_of_the_one_that_is_open(container):
    async def work(**how) -> Work:
        async with container.in_call(**how):
            return await container.get(Work)

    async with container.in_call():
        outer = await container.get(Work)
        assert await work(join=True) is outer
        assert outer.open  # the part has ended, and the call hasn't
        assert await work() is not outer
        assert await container.get(Work) is outer
        ended = asyncio.Event()

        async def after():
            await ended.wait()
            return await work(join=True)

        left = asyncio.create_task(after())
        async with Container().in_call(join=True):  # another one's is no part of it
            pass
    ended.set()
    assert await left is not outer
    alone = await work(join=True)
    assert not alone.open


async def test_a_run_says_how_long_is_left_to_stop_in():
    run = Run("a", 10)
    assert 9 < run.left() <= 10
    run._since = monotonic() - 4
    assert 5 < run.left() <= 6
    run._since = monotonic() - 20
    assert run.left() == 0


@dataclass
class Card:
    """What a request sends."""

    name: str


class Banner:
    def __init__(self, motto: Annotated[str, Label("motto")]) -> None: ...


@pytest.mark.parametrize("given", [str, Annotated[str, Label("motto")]])
def test_a_text_that_is_registered_makes_no_need_of_what_is_sent(given):
    def show(card: Card): ...

    container = Container()
    container.register(given, Recipe(lambda: "x", SINGLETON))
    assert [each.name for each in container.needs_of(show).left] == ["card"]


def test_one_that_is_asked_for_by_its_label_still_does():
    def show(banner: Banner): ...

    container = Container()
    container.register(Annotated[str, Label("motto")], Recipe(lambda: "x", SINGLETON))
    assert container.needs_of(show) == {"banner": Banner}
