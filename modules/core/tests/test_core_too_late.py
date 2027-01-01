"""What a container has built can't stand for something else (RULE-35)."""

from __future__ import annotations

import asyncio
from typing import Annotated

import pytest

from kubed.core import SINGLETON, Container, Label, Recipe

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("how", ["register", "provide"])
@pytest.mark.parametrize("ask", ["resolve", "build_now"])
async def test_the_container_refuses_to_replace_what_it_built(how, ask):
    class Thing: ...

    def needs(it) -> None: ...

    needs.__annotations__["it"] = Thing
    c = Container()
    c.register(Thing, Recipe(Thing, SINGLETON))
    c.build_now(needs) if ask == "build_now" else await c.resolve(Thing)
    built = c.built[Thing]
    with pytest.raises(RuntimeError, match=r"Thing is built already"):
        if how == "register":
            c.register(Thing, Recipe(lambda: Thing(), SINGLETON))
        else:
            c.provide(Thing, Thing())
    assert await c.resolve(Thing) is built


async def test_what_is_not_built_can_be_replaced_and_what_is_built_can_not():
    class Thing: ...

    c = Container()

    def broken() -> Thing:
        raise ValueError

    c.register(Thing, Recipe(broken, SINGLETON))
    with pytest.raises(ValueError):
        await c.resolve(Thing)
    c.register(Thing, Recipe(Thing, SINGLETON))
    await c.resolve(Thing)
    with pytest.raises(RuntimeError, match="Thing is built already"):
        c.provide(Thing, "another")


async def test_it_is_refused_while_it_is_built():
    class Thing: ...

    go = asyncio.Event()

    async def slow() -> Thing:
        await go.wait()
        return Thing()

    c = Container()
    c.register(Thing, Recipe(slow, SINGLETON))
    asking = asyncio.create_task(c.resolve(Thing))
    await asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="Thing is being built"):
        c.register(Thing, Recipe(Thing, SINGLETON))
    go.set()
    assert isinstance(await asking, Thing)


async def test_a_label_that_makes_the_default_unclear_is_refused():
    class Thing: ...

    c = Container()
    c.register(Annotated[Thing, Label("a")], Recipe(Thing, SINGLETON))
    await c.resolve(Thing)
    for late in (Thing, Annotated[Thing, Label("b")]):
        with pytest.raises(RuntimeError, match="Thing is built already"):
            c.register(late, Recipe(Thing, SINGLETON))
    with pytest.raises(RuntimeError, match="Thing is built already"):
        c.set_default(Thing, "b")
    c.set_default(Thing, "a")
    c.register(Annotated[Thing, Label("b")], Recipe(Thing, SINGLETON))
    assert await c.resolve(Thing) is await c.resolve(Annotated[Thing, Label("a")])
