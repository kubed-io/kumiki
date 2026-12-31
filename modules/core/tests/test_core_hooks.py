"""A moment is told, and its hooks are called (RULE-40 to RULE-42, RULE-44)."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from itertools import permutations

import pytest

from kubed.core import SESSION, TRANSIENT, Container, Recipe, Stopping, hook
from kubed.core.errors import Miswired

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from acme_sdk import SEEN, Listening, Registry
from kubed.core import Stopping, hook, provide
"""
SDK = """
from dataclasses import dataclass

SEEN = []

@dataclass(frozen=True)
class Listening:
    port: int

class Registry: ...
"""


@dataclass(frozen=True)
class Told:
    number: int = 0


class Needed: ...


class Feed:
    def __init__(self) -> None:
        self.seen: list[object] = []

    @hook(Told)
    async def release(self, at: Told) -> None:
        self.seen.append(at)


@pytest.fixture
def sdk(written):
    return written.load("acme_sdk", SDK)


def says(what: str, moment: str = "Listening", name: str = "said") -> str:
    return f"@hook({moment})\ndef {name}(): SEEN.append({what!r})\n"


def holding(*classes: type) -> Container:
    container = Container()
    for each in classes:
        container.register(each, Recipe(each, "singleton"))
    return container


# -- what a hook is given --------------------------------------------------------------


async def test_a_hook_gets_the_moment_and_its_needs():
    container, seen = holding(Needed), []

    async def heard(needed: Needed, at: Told) -> None:
        seen.append((needed, at))

    container.hook(Told, heard)
    await container.tell(Told(7))
    assert seen == [(await container.resolve(Needed), Told(7))]


async def test_two_tellings_at_once_each_have_their_own_moment():
    container, seen, both = Container(), [], asyncio.Barrier(2)

    async def heard(at: Told) -> None:
        await both.wait()
        seen.append(at.number)

    container.hook(Told, heard)
    await asyncio.gather(container.tell(Told(1)), container.tell(Told(2)))
    assert sorted(seen) == [1, 2]


async def test_the_moment_is_only_for_the_hook_itself():
    container = Container()
    container.register(Needed, Recipe(lambda: Needed(), "singleton"))

    def factory(at: Told) -> Needed: ...

    container.register(Needed, Recipe(factory, "singleton"))
    container.hook(Told, lambda: None)

    def heard(needed: Needed) -> None: ...

    container.hook(Told, heard)
    with pytest.raises(ExceptionGroup) as raised:
        await container.tell(Told())
    assert "'at'" in str(raised.value.exceptions[0])


async def test_a_transient_of_a_hook_ends_with_it():
    container, seen = Container(), []

    class Lease:
        async def __aenter__(self):
            seen.append("open")
            return self

        async def __aexit__(self, *error):
            seen.append("closed")

    async def one(lease: Lease) -> None:
        seen.append("one")

    async def two() -> None:
        seen.append("two")

    one.__annotations__["lease"] = Lease
    container.register(Lease, Recipe(Lease, TRANSIENT))
    container.hook(Told, one)
    container.hook(Told, two)
    await container.tell(Told())
    assert seen == ["open", "one", "closed", "two"]


async def test_a_hook_in_a_call_shares_its_transients():
    container, seen = Container(), []
    container.register(Needed, Recipe(Needed, TRANSIENT))

    def heard(needed: Needed) -> None:
        seen.append(needed)

    container.hook(Told, heard)
    async with container.in_call():
        mine = await container.resolve(Needed)
        await container.tell(Told())
    assert seen == [mine]


async def test_a_session_is_refused_outside_a_call():
    container = Container()
    container.provide(str, "someone")
    container.register(Needed, Recipe(Needed, SESSION, by=str))

    def heard(needed: Needed) -> None: ...

    container.hook(Told, heard)
    with pytest.raises(ExceptionGroup) as raised:
        await container.tell(Told())
    assert "only inside a call" in str(raised.value.exceptions[0])
    async with container.in_call():
        await container.tell(Told())


# -- every one is called (RULE-40) -----------------------------------------------------


async def test_one_that_fails_keeps_no_other_from_being_called():
    container, seen = Container(), []

    def broken() -> None:
        raise ValueError("broken")

    async def cancelled() -> None:
        raise asyncio.CancelledError

    def unfilled(port: int) -> None: ...

    for each in (broken, cancelled, unfilled, lambda: seen.append("last")):
        container.hook(Told, each)
    with pytest.raises(ExceptionGroup) as raised:
        await container.tell(Told())
    assert seen == ["last"]
    assert [type(e) for e in raised.value.exceptions] == [
        ValueError,
        RuntimeError,
        Miswired,
    ]
    assert "broken" in raised.value.exceptions[0].__notes__[0]


async def test_cancelling_the_teller_ends_the_telling():
    container, seen, waits = Container(), [], asyncio.Event()

    async def hangs() -> None:
        waits.set()
        await asyncio.Event().wait()

    container.hook(Told, hangs)
    container.hook(Told, lambda: seen.append("next"))
    telling = asyncio.create_task(container.tell(Told()))
    await waits.wait()
    telling.cancel()
    with pytest.raises(asyncio.CancelledError):
        await telling
    assert seen == []


async def test_a_moment_with_no_hook_is_told_to_nobody():
    await Container().tell(Told())


# -- the order (RULE-41) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "order", list(permutations(["acme_app.a", "plug_a", "plug_b"]))
)
@pytest.mark.parametrize("moment", ["Listening", "Stopping"])
async def test_the_layer_gives_the_order_and_not_the_loading(
    written, sdk, order, moment
):
    for module in order:
        written.load(module, HEAD + says(module, moment) + says("then", moment, "b"))
    container = Container(app="acme_app")
    first = Stopping if moment == "Stopping" else sdk.Listening
    container.hook(first, lambda: sdk.SEEN.append("run"))
    await container.tell(Stopping() if moment == "Stopping" else sdk.Listening(1))
    expected = ["run", "plug_a", "then", "plug_b", "then", "acme_app.a", "then"]
    assert (expected[::-1] if moment == "Stopping" else expected) == sdk.SEEN


async def test_a_plugin_that_a_hook_loads_still_comes_before_the_app(written, sdk):
    written.write("plug", HEAD + says("plug"))
    written.load("acme_app.main", HEAD + says("app"))
    container = Container(app="acme_app")

    def load_it() -> None:
        __import__("plug")

    container.hook(sdk.Listening, load_it)
    await container.tell(sdk.Listening(1))
    assert sdk.SEEN == ["plug", "app"]


async def test_two_plugins_that_name_a_moment_are_both_loaded(written, sdk):
    for name in ("one", "two"):
        written.write(f"plug_{name}", HEAD + says(name))
        written.install(f"plug-{name}", acme_sdk__Listening=f"plug_{name}")
    await Container().tell(sdk.Listening(1))
    assert sdk.SEEN == ["one", "two"]


async def test_a_plugin_that_cannot_be_loaded_keeps_no_hook_from_being_called(
    written, sdk
):
    written.write("plug_bad", "raise RuntimeError('no')")
    written.install("plug-bad", acme_sdk__Listening="plug_bad")
    written.load("acme_app.main", HEAD + says("app"))
    with pytest.raises(ExceptionGroup, match="Listening") as raised:
        await Container(app="acme_app").tell(sdk.Listening(1))
    assert sdk.SEEN == ["app"]
    assert "plug-bad" in str(raised.value.exceptions[0])


async def test_a_module_that_is_loaded_again_hooks_once(written, sdk):
    importlib.reload(written.load("plug", HEAD + says("plug")))
    await Container().tell(sdk.Listening(1))
    assert sdk.SEEN == ["plug"]


async def test_a_hook_of_one_container_is_not_the_next_ones():
    one, other, seen = Container(), Container(), []
    one.hook(Told, lambda: seen.append("one"))
    await other.tell(Told())
    assert seen == []


async def test_only_the_moments_own_hooks_are_called():
    class Other(Told): ...

    container, seen = Container(), []
    container.hook(Told, lambda: seen.append("told"))
    await container.tell(Other())
    assert seen == []


# -- a method (RULE-42) ----------------------------------------------------------------


async def test_a_method_is_called_only_on_what_is_built():
    container = holding(Feed)
    await container.tell(Told(1))
    assert not container.built
    feed = await container.resolve(Feed)
    await container.tell(Told(2))
    assert feed.seen == [Told(2)]


async def test_a_method_is_called_on_whatever_is_kept():
    container = Container()
    container.provide(str, "someone")
    given = Feed()
    container.provide(object, given)
    container.provide(bytes, given)  # one object, and one call
    container.register(Feed, Recipe(Feed, SESSION, by=str))
    async with container.in_call():
        kept = await container.resolve(Feed)
    await container.tell(Told())
    assert (len(given.seen), len(kept.seen)) == (1, 1)


async def test_a_method_is_called_on_the_tellers_own_transients():
    container = Container()
    container.register(Feed, Recipe(Feed, TRANSIENT))
    async with container.in_call():
        feed = await container.resolve(Feed)
        await container.tell(Told())
    assert len(feed.seen) == 1


async def test_what_a_hook_has_built_is_told_too():
    container, seen = holding(Feed), []

    def heard(feed: Feed) -> None:
        seen.append(feed)

    container.hook(Told, heard)
    await container.tell(Told())
    assert seen[0].seen == [Told()]


async def test_what_overrides_a_hook_is_the_hook():
    class Mine(Feed):
        async def release(self, needed: Needed) -> None:
            self.seen.append(needed)

    container = holding(Mine, Needed)
    mine = await container.resolve(Mine)
    await container.tell(Told())
    assert mine.seen == [await container.resolve(Needed)]


async def test_a_static_and_a_class_method_can_be_hooks():
    seen = []

    class Thing:
        @hook(Told)
        @staticmethod
        def one() -> None:
            seen.append("one")

        @staticmethod
        @hook(Told)
        def two() -> None:
            seen.append("two")

        @hook(Told)
        @classmethod
        def three(cls) -> None:
            seen.append("three")

        @classmethod
        @hook(Told)
        def four(cls) -> None:
            seen.append("four")

    container = holding(Thing)
    await container.resolve(Thing)
    await container.tell(Told())
    assert seen == ["one", "two", "three", "four"]


async def test_one_method_can_hook_two_moments():
    seen = []

    class Two:
        @hook(Told)
        @hook(Stopping)
        def both(self) -> None:
            seen.append("both")

    container = holding(Two)
    await container.resolve(Two)
    await container.tell(Told())
    await container.aclose()
    assert seen == ["both", "both"]


async def test_an_object_that_answers_for_any_name_has_no_hooks():
    class Anything:
        def __getattr__(self, name: str) -> object:
            return self

    container = Container()

    class Holder:
        thing = Anything()

    container.provide(Holder, Holder())
    await container.tell(Told())


# -- stopping (RULE-44) ----------------------------------------------------------------


async def test_stopping_is_told_before_anything_closes():
    seen = []

    class Waits:
        @hook(Stopping)
        async def release(self) -> None:
            seen.append(("release", container.closing))

    async def waits():
        yield Waits()
        seen.append(("closed", container.closing))

    container = Container()
    container.register(Waits, Recipe(asynccontextmanager(waits), "singleton"))
    await container.resolve(Waits)
    await container.aclose()
    assert seen == [("release", False), ("closed", True)]


@pytest.mark.parametrize("how", ["fails", "cancelled"])
async def test_everything_closes_when_stopping_goes_wrong(how):
    seen, waits = [], asyncio.Event()

    @asynccontextmanager
    async def needed():
        yield Needed()
        seen.append("closed")

    async def wrong() -> None:
        waits.set()
        if how == "fails":
            raise ValueError
        await asyncio.Event().wait()

    container = Container()
    container.register(Needed, Recipe(needed, "singleton"))
    await container.resolve(Needed)
    container.hook(Stopping, wrong)
    closing = asyncio.create_task(container.aclose())
    await waits.wait()
    if how == "cancelled":
        closing.cancel()
    with pytest.raises((ExceptionGroup, asyncio.CancelledError)):
        await closing
    assert seen == ["closed"]
    assert not container.stopping


async def test_a_hook_that_closes_the_container_does_not_wait_for_itself():
    container = Container()
    container.hook(Stopping, container.aclose)
    async with asyncio.timeout(5):
        await container.aclose()


# -- what is refused where it is written -----------------------------------------------


def test_what_would_never_be_called_is_refused():
    def inner() -> None: ...

    def opens() -> Iterator[None]:
        yield

    with pytest.raises(TypeError, match=r"container\.hook"):
        hook(Told)(inner)
    with pytest.raises(TypeError, match="needs a moment"):
        hook(inner)
    with pytest.raises(TypeError, match="takes a function"):
        hook(Told)(Needed)
    with pytest.raises(TypeError, match="yields"):
        hook(Told)(opens)
    with pytest.raises(TypeError, match="yields"):
        Container().hook(Told, opens)
    with pytest.raises(TypeError, match="needs a moment"):
        Container().hook(Told(), inner)
