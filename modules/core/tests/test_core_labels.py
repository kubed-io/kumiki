"""A symbol is a type and a label, and a type alone is the default (RULE-25 to RULE-27)."""

from __future__ import annotations

from typing import Annotated

import pytest

from kubed.core import SINGLETON, TRANSIENT, Container, Label, Recipe, name_of

pytestmark = pytest.mark.unit


class Redis:
    def __init__(self, of: str = "") -> None:
        self.of = of


Cache = Annotated[Redis, Label("cache")]
Queue = Annotated[Redis, Label("queue")]


def having(**labels: str) -> Container:
    """Each under its label, and ``default`` under none."""
    c = Container()
    for label in labels:
        key = Redis if label == "default" else Annotated[Redis, Label(label)]
        c.register(key, Recipe(lambda of=label: Redis(of), SINGLETON))
    return c


async def test_a_label_makes_a_symbol_of_its_own():
    c = having(default="", cache="")
    assert (await c.resolve(Cache)).of == "cache"
    assert (await c.resolve(Redis)).of == "default"
    assert await c.resolve(Cache) is await c.resolve(Annotated[Redis, Label("cache")])


async def test_a_need_can_have_a_label():
    got = []

    def factory(cache: Cache, redis: Redis, other: Annotated[Queue, "words"]) -> None:
        got.extend([cache.of, redis.of, other.of])

    await having(default="", cache="", queue="").call(factory)
    assert got == ["cache", "default", "queue"]


async def test_build_now_reads_labels_too():
    got = having(default="", cache="").build_now(needs_cache)
    assert got.of == "cache"


def needs_cache(cache: Cache) -> Redis:
    return cache


async def test_other_metadata_is_ignored():
    c = having(default="", cache="")
    assert (await c.resolve(Annotated[Redis, "cache"])).of == "default"
    assert (await c.resolve(Annotated[Redis, "words", Label("cache"), 3])).of == "cache"


async def test_a_value_can_have_a_label():
    c, cache = having(default=""), Redis("cache")
    c.provide(Cache, cache)
    assert await c.resolve(Cache) is cache


@pytest.mark.parametrize("ask", ["resolve", "call", "build_now"])
async def test_a_label_that_nothing_has_is_an_error(ask):
    def factory(redis: Cache = Redis("the parameter's default")) -> None: ...  # noqa: B008

    c = having(default="", queue="", prod="")
    with pytest.raises(LookupError) as failed:
        if ask == "resolve":
            await c.resolve(Cache)
        elif ask == "call":
            await c.call(factory)
        else:
            c.build_now(factory)
    said = str(failed.value)
    assert "Redis labelled 'cache'" in said
    assert "'prod', 'queue'" in said and "one with no label" in said


async def test_a_label_of_a_type_that_nothing_provides_is_an_error():
    def factory(redis: Cache = Redis()) -> None: ...  # noqa: B008

    with pytest.raises(LookupError, match="Redis labelled 'cache' is not registered"):
        await Container().call(factory)


async def test_the_only_labelled_one_is_the_default():
    c = having(cache="")
    assert (await c.resolve(Redis)).of == "cache"
    assert await c.resolve(Redis) is await c.resolve(Cache)  # RULE-5


async def test_several_labels_and_no_default_is_an_error():
    c = having(cache="", queue="")
    with pytest.raises(LookupError, match="'cache', 'queue'"):
        await c.resolve(Redis)
    with pytest.raises(LookupError, match="'cache', 'queue'"):
        c.build_now(needs_redis)


def needs_redis(redis: Redis) -> Redis:
    return redis


async def test_the_container_is_told_the_default():
    c = having(cache="", queue="")
    c.set_default(Redis, "queue")
    assert (await c.resolve(Redis)).of == "queue"


async def test_one_with_no_label_comes_before_the_default_that_was_told():
    c = having(default="", cache="", queue="")
    c.set_default(Redis, "queue")
    assert (await c.resolve(Redis)).of == "default"


async def test_a_default_that_nothing_has_is_an_error():
    c = having(cache="", queue="")
    c.set_default(Redis, "prod")
    with pytest.raises(LookupError, match=r"'prod'.*'cache', 'queue'"):
        await c.resolve(Redis)


async def test_an_override_of_a_label_holds_for_the_type_it_is_the_default_of():
    c, fake = having(cache=""), Redis("fake")
    c.overrides[Cache] = fake
    assert await c.resolve(Cache) is fake
    assert await c.resolve(Redis) is fake


async def test_the_lifetime_check_sees_through_labels():
    c = Container()
    c.register(Cache, Recipe(Redis, TRANSIENT))

    class Kept:
        def __init__(self, redis: Redis) -> None: ...

    c.register(Kept, Recipe(Kept, SINGLETON))
    assert c.lifetime_of(Cache) == c.lifetime_of(Redis) == TRANSIENT
    with pytest.raises(TypeError, match="cannot depend on"):
        await c.resolve(Kept)


async def test_a_loop_is_found_under_both_names():
    c = Container()

    def first(redis: Redis) -> Redis: ...

    c.register(Cache, Recipe(first, SINGLETON))
    with pytest.raises(TypeError, match="is a cycle"):
        await c.resolve(Redis)


def test_a_labelled_name():
    assert name_of(Cache) == "Redis labelled 'cache'"
