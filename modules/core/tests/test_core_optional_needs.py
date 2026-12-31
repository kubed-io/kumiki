"""A need that may be ``None`` is filled when anything fills it (RULE-37, RULE-24)."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Optional, Union

import pytest

from kubed.core import SINGLETON, TRANSIENT, Container, Label, Recipe

pytestmark = pytest.mark.unit

UNSET: Any = "the parameter's default"


class Redis:
    def __init__(self, of: str = "") -> None:
        self.of = of


class Tracer: ...


Cache = Annotated[Redis, Label("cache")]


def having(*keys: Any) -> Container:
    c = Container()
    for key in keys:
        c.register(key, Recipe(lambda: Redis("filled"), SINGLETON))
    return c


def asking(annotation: Any, *default: Any) -> Any:
    """A factory whose one need is written as ``annotation``. It gives what it got."""

    def factory(it) -> Any:
        return [it]

    factory.__annotations__["it"] = annotation
    factory.__defaults__ = default or None
    return factory


async def given(c: Container, factory: Any) -> Any:
    """What ``factory`` gets with an event loop, which is what it gets without one."""
    (now,) = c.build_now(factory)
    (it,) = await c.call(factory)
    assert it is now
    return it


SPELLINGS = [
    Redis | None,
    None | Redis,
    Optional[Redis],  # noqa: UP045 - one of the ways to write it
    Union[Redis, None],  # noqa: UP007
    "Redis | None",
    Optional["Redis"],
    Annotated[Redis | None, "words"],
]


@pytest.mark.parametrize("annotation", SPELLINGS, ids=str)
@pytest.mark.parametrize("default", [(), (None,), (UNSET,)], ids=str)
async def test_it_is_filled_when_something_fills_it(annotation, default):
    c = having(Redis)
    assert await given(c, asking(annotation, *default)) is await c.resolve(Redis)


@pytest.mark.parametrize("annotation", SPELLINGS, ids=str)
async def test_nothing_fills_it_so_it_is_left(annotation):
    assert await given(Container(), asking(annotation)) is None
    assert await given(Container(), asking(annotation, UNSET)) is UNSET


@pytest.mark.parametrize(
    "annotation",
    [Cache | None, Annotated[Redis | None, Label("cache")]],
    ids=["inside", "outside"],
)
async def test_a_label_is_asked_for_and_never_the_default_one(annotation):
    c = having(Redis, Cache)
    assert await given(c, asking(annotation)) is await c.resolve(Cache)
    for without in (having(Redis), having(Annotated[Redis, Label("queue")])):
        assert await given(without, asking(annotation)) is None
        assert await given(without, asking(annotation, UNSET)) is UNSET


async def test_an_override_fills_it():
    c = Container()
    c.overrides[Redis] = "fake"
    assert await given(c, asking(Redis | None)) == "fake"


async def test_an_error_in_building_it_is_still_an_error():
    def broken() -> Redis:
        raise LookupError("no host")

    c = Container()
    c.register(Redis, Recipe(broken, SINGLETON))
    with pytest.raises(LookupError, match="no host"):
        await c.call(asking(Redis | None, None))
    with pytest.raises(LookupError, match="no host"):
        c.build_now(asking(Redis | None, None))


async def test_two_plugins_that_clash_over_it_are_still_an_error(written):
    sdk = written.load("acme_sdk", "class Client: ...")
    for name in ("acme_one", "acme_two"):
        written.load(
            name,
            """
            from acme_sdk import Client
            from kubed.core import provide

            @provide
            def client() -> Client: return Client()
            """,
        )
    with pytest.raises(LookupError, match=r"more than one plugin.*acme_one.*acme_two"):
        await Container().call(asking(sdk.Client | None, None))


async def test_a_plugin_that_is_only_installed_fills_it(written):
    sdk = written.load("acme_sdk", "class Client: ...")
    written.write(
        "acme_plug",
        """
        from acme_sdk import Client
        from kubed.core import provide

        @provide
        def client() -> Client: return Client()
        """,
    )
    written.install("acme-plug", acme_sdk__Client="acme_plug")
    assert isinstance(await given(Container(), asking(sdk.Client | None)), sdk.Client)


async def test_a_longer_lifetime_still_needs_no_shorter_one():
    c = Container()
    c.register(Redis, Recipe(Redis, TRANSIENT))
    c.register(Tracer, Recipe(asking(Redis | None), SINGLETON))
    with pytest.raises(TypeError, match="cannot depend on Redis, a transient"):
        await c.resolve(Tracer)


@pytest.mark.parametrize("annotation", [Redis | Tracer, Redis | Tracer | None], ids=str)
async def test_a_union_of_two_types_is_no_need(annotation):
    c = having(Redis, Tracer)
    assert await given(c, asking(annotation, UNSET)) is UNSET
    with pytest.raises(TypeError, match="needs 'it', which has no registered type"):
        await c.call(asking(annotation))


async def test_it_can_be_asked_for_directly():
    c = having(Redis)
    assert await c.resolve(Redis | None) is await c.resolve(Redis)
    assert await c.resolve(Tracer | None) is None


async def test_asking_for_it_directly_is_no_way_around_a_lifetime():
    c = Container()
    c.register(Redis, Recipe(Redis, TRANSIENT))
    assert c.lifetime_of(Redis | None) == TRANSIENT
    with pytest.raises(LookupError, match="transient"):
        await c.resolve_outside_call(Redis | None)


def test_the_needs_of_a_function_have_it_when_something_fills_it():
    def show(name: str | None, redis: Redis | None, tracer: Tracer | None): ...

    assert having(Redis).needs_of(show) == {"redis": Redis}


async def test_whoever_asks_for_it_and_whoever_needs_it_get_one():
    c = having(Redis)
    asked = asyncio.gather(c.call(asking(Redis | None)), c.call(asking(Redis)))
    (one,), (other,) = await asked
    assert one is other
