"""A hook is a thing with a name, and means what whoever looks for it makes of it."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Iterator
from itertools import permutations
from typing import Annotated, Any

import pytest

from kubed.core import (
    SESSION,
    TRANSIENT,
    Container,
    Hook,
    Hooks,
    Label,
    Recipe,
    Run,
    hook,
)
from kubed.core.errors import KubedError, Miswired

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from acme_sdk import SEEN
from kubed.core import hook, provide
"""


class Told:
    def __init__(self, number: int = 0) -> None:
        self.number = number


class Needed: ...


class Feed:
    def __init__(self) -> None:
        self.seen: list[object] = []

    @hook("told")
    async def release(self, at: Told) -> None:
        self.seen.append(at)


def put(container: Container, at: str, *functions: Any) -> None:
    for number, each in enumerate(functions):
        label = Label(f"{at}:{number} {each.__name__}")
        container.provide(Annotated[Hook, label], Hook(each))


def holding(*classes: type) -> Container:
    container = Container(app=__name__)
    for each in classes:
        container.register(each, Recipe(each, "singleton"))
    return container


async def run(container: Container, at: str, value: Any = None) -> Any:
    return await (await container.get(Hooks)).run(at, value)


@pytest.fixture
def sdk(written):
    return written.load("acme_sdk", "SEEN = []")


def says(what: str, name: str = "said", at: str = "order:placed") -> str:
    return f"@hook({at!r})\ndef {name}(): SEEN.append({what!r})\n"


# -- what a hook is given --------------------------------------------------------------


async def test_what_is_passed_goes_to_the_one_that_nothing_else_fills():
    container, seen = holding(Needed), []
    put(container, "told", lambda needed, more=None: seen.append((needed, more)))

    async def both(needed: Needed, at) -> None:
        seen.append((needed, at))

    async def by_type(needed: Needed, more: int = 3, *, at: Told) -> None:
        seen.append((needed, more, at))

    def nothing(needed: Needed) -> None:
        seen.append(needed)

    def anything(at: Any) -> None:
        seen.append(at)

    put(container, "other", both, by_type, nothing, anything)
    needed, told = await container.resolve(Needed), Told(7)
    await run(container, "told", told)
    await run(container, "other", told)
    assert seen == [(told, None), (needed, told), (needed, 3, told), needed, told]


async def test_what_is_passed_goes_before_one_that_would_be_built():
    """``Told`` can be built by itself, and nobody means a new one."""
    container, seen = holding(), []

    def heard(at: Told) -> None:
        seen.append(at)

    put(container, "told", heard)
    await run(container, "told", told := Told(1))
    assert seen == [told]


async def test_one_that_asks_for_something_else_is_told_what_is_missing():
    """Else it would have what was passed in its place, and fail at who knows what."""
    container = Container()

    def heard(port: bytes) -> None: ...

    put(container, "told", heard)
    for value in (Told(), None):
        with pytest.raises(Miswired, match="needs 'port', which has no registered"):
            await run(container, "told", value)


async def test_what_one_gives_is_what_the_next_gets():
    container = Container()
    put(
        container, "sum", lambda n: n + 1, lambda n: None, lambda: None, lambda n: n * 2
    )
    assert await run(container, "sum", 3) == 8
    assert await run(container, "nobody", 3) == 3


async def test_a_method_gets_what_is_passed_and_not_its_own_object():
    container = Container()

    seen = []

    class Order:
        @hook("placed")
        def told(self, order) -> None:
            seen.append((self, order))

    container.provide(Order, one := Order())
    await run(container, "placed", two := Order())
    assert seen == [(one, two)]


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

    one.__annotations__["lease"] = Lease
    container.register(Lease, Recipe(Lease, TRANSIENT))
    put(container, "told", one, lambda: seen.append("two"))
    await run(container, "told")
    assert seen == ["open", "one", "closed", "two"]


async def test_a_hook_in_a_call_shares_its_transients():
    container, seen = Container(), []
    container.register(Needed, Recipe(Needed, TRANSIENT))

    def heard(needed: Needed) -> None:
        seen.append(needed)

    put(container, "told", heard)
    async with container.in_call():
        mine = await container.resolve(Needed)
        await run(container, "told")
        assert seen == [mine]
        await (await container.get(Hooks)).all("told")  # which has one of its own
    assert seen[1] is not mine


async def test_a_session_is_refused_outside_a_call():
    container = Container()
    container.provide(str, "someone")
    container.register(Needed, Recipe(Needed, SESSION, by=str))

    def heard(needed: Needed) -> None: ...

    put(container, "told", heard)
    with pytest.raises(KubedError, match="only inside a call"):
        await run(container, "told")
    async with container.in_call():
        await run(container, "told")


# -- an error --------------------------------------------------------------------------


async def test_the_first_error_ends_a_row_and_comes_out_as_it_was_raised():
    container, seen, error = Container(), [], ValueError("broken")

    def broken() -> None:
        raise error

    put(container, "told", broken, lambda: seen.append("next"))
    with pytest.raises(ValueError, match="broken") as raised:
        await run(container, "told")
    assert raised.value is error
    assert raised.traceback[-1].name == "broken"
    assert seen == []


async def test_all_run_side_by_side_and_each_ends_before_an_error_comes_out():
    container, seen, error = Container(), [], ValueError("broken")
    both = asyncio.Barrier(3)

    async def waits() -> str:
        await both.wait()
        seen.append("waits")
        return "waited"

    async def broken() -> None:
        await both.wait()
        raise error

    hooks = await container.get(Hooks)
    put(container, "told", waits, broken, waits)
    with pytest.raises(ValueError, match="broken") as raised:
        await hooks.all("told")
    assert raised.value is error  # alone, it is that one
    assert seen == ["waits", "waits"]

    def leaves() -> None:
        raise SystemExit(3)

    put(container, "more", broken, broken, broken)
    with pytest.raises(ExceptionGroup, match="hooks at more failed") as several:
        await hooks.all("more")
    assert several.value.exceptions == (error,) * 3
    put(container, "left", leaves)
    with pytest.raises(SystemExit):
        await hooks.all("left")
    put(container, "well", lambda n: n + 1, lambda n: None)
    assert await hooks.all("well", 1) == [2, None]
    assert await hooks.all("nobody") == []


async def test_cancelling_who_runs_them_ends_the_row():
    container, seen, waits = Container(), [], asyncio.Event()

    async def hangs() -> None:
        waits.set()
        await asyncio.Event().wait()

    put(container, "told", hangs, lambda: seen.append("next"))
    running = asyncio.create_task(run(container, "told"))
    await waits.wait()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert seen == []


# -- the order (RULE-41) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "order", list(permutations(["acme_app.a", "plug_a", "plug_b"]))
)
async def test_the_layer_gives_the_order_and_not_the_loading(written, sdk, order):
    method = "    @hook('order:placed')\n    def {0}(self): SEEN.append({0!r})\n"
    for module in order:
        source = HEAD + says(module) + "@provide\nclass Thing:\n" + method.format("of")
        written.load(module, source + says("then", "b"))
    container = Container(app="acme_app")
    put(container, "order:placed", lambda: sdk.SEEN.append("own"))
    await run(container, "order:placed")
    each = ["of", "then"]
    expected = ["own", "plug_a", *each, "plug_b", *each, "acme_app.a", *each]
    assert expected == sdk.SEEN


async def test_a_module_that_a_hook_loads_brings_more_of_them(written, sdk):
    """They are called too, before the app's, and none is called again."""
    written.write("plug", HEAD + says("plug"))
    written.load("acme_app.main", HEAD + says("app"))
    container = Container(app="acme_app")

    def load_it() -> None:
        sdk.SEEN.append("load")
        __import__("plug")

    put(container, "order:placed", load_it, lambda: sdk.SEEN.append("own"))
    await run(container, "order:placed")
    assert sdk.SEEN == ["load", "own", "plug", "app"]


async def test_a_file_that_is_loaded_again_hooks_once(written, sdk):
    importlib.reload(written.load("plug", HEAD + says("plug")))
    await run(Container(), "order:placed")
    assert sdk.SEEN == ["plug"]


async def test_a_hook_of_one_container_is_not_the_next_ones():
    one, seen = Container(), []
    put(one, "told", lambda: seen.append("one"))
    await run(Container(), "told")
    assert seen == []


# -- where it is looked for ------------------------------------------------------------


@pytest.mark.parametrize(
    ("at", "called"),
    [
        ("order:placed", True),
        ("order:*", True),
        ("*", True),
        ("*:placed", True),
        ("order", False),
        ("order:placed:eu", False),
        ("order:place", False),
    ],
)
async def test_a_star_is_for_every_name(at, called):
    container, seen = Container(), []
    put(container, at, lambda: seen.append(1))
    await run(container, "order:placed")
    assert bool(seen) is called


async def test_who_is_there_is_what_is_called(written, sdk):
    written.load("plug", HEAD + says("plug", "mail"))
    container = Container(app="acme_app")
    hooks = await container.get(Hooks)
    put(container, "order:*", print)
    found = hooks.find("order:placed")
    assert [(each.label, each.file) for each in found] == [
        ("order:*:0 print", ""),
        ("order:placed:mail", "plug"),
    ]
    assert found is hooks.find("order:placed")  # worked out once
    assert container.names(Hook, "order:placed:*") == ["order:placed:mail"]
    container.remove(Hook, "order:placed:*")
    assert [each.name for each in hooks.find("order:placed")] == ["0 print"]
    there = await container.get_all(Hook, "order:*")
    assert there == {"order:*:0 print": found[0].hook}


async def test_a_module_gives_one_only_while_there_is_something_to_do():
    container, on = Container(), []
    label = Annotated[Hook, Label("told:when")]
    container.register(label, Recipe(lambda: Hook(print) if on else None, TRANSIENT))
    hooks = await container.get(Hooks)
    assert hooks.find("told") == []
    on.append(1)
    container.provide(int, 1)  # something was registered
    assert len(hooks.find("told")) == 1


# -- a method and a class --------------------------------------------------------------


async def test_the_object_of_a_method_is_made_for_it():
    container = holding(Feed)
    await run(container, "told", told := Told(1))
    assert (await container.resolve(Feed)).seen == [told]
    await run(Container(), "told", told)  # which has none of that class


async def test_what_overrides_a_hook_is_the_hook():
    class Mine(Feed):
        async def release(self, needed: Needed) -> None:
            self.seen.append(needed)

    container = holding(Mine, Needed)
    await run(container, "told", Told())
    mine = await container.resolve(Mine)
    assert mine.seen == [await container.resolve(Needed)]


async def test_a_static_and_a_class_method_can_be_hooks():
    seen = []

    class Thing:
        @hook("told")
        @staticmethod
        def one() -> None:
            seen.append("one")

        @staticmethod
        @hook("told")
        def two() -> None:
            seen.append("two")

        @hook("told")
        @classmethod
        def three(cls) -> None:
            seen.append("three")

        @classmethod
        @hook("told")
        def four(cls) -> None:
            seen.append("four")

    await run(holding(Thing), "told")
    assert seen == ["one", "two", "three", "four"]


async def test_one_function_can_be_looked_for_in_two_places(written, sdk):
    source = "@hook('a', name='first')\n@hook('b', 'c')\ndef both(): SEEN.append(1)"
    written.load("plug", HEAD + source)
    container = Container()
    for at in ("a", "b:c", "b"):
        await run(container, at)
    assert sdk.SEEN == [1, 1]
    names = [e for e in container.names(Hook) if e[:2] in ("a:", "b:")]
    assert sorted(names) == ["a:first", "b:c:both"]


async def test_a_class_with_call_has_its_needs_by_its_constructor(written, sdk):
    source = (
        HEAD
        + """
class Post: ...
@hook("order:placed")
class Mail:
    def __init__(self, post: Post): self.post = post
    async def __call__(self, order): SEEN.append((type(self.post).__name__, order))
"""
    )
    written.load("acme_app.main", source)
    container = Container(app="acme_app")
    await run(container, "order:placed", 42)
    assert sdk.SEEN == [("Post", 42)]
    assert "order:placed:Mail" in container.names(Hook)


async def test_an_object_that_answers_for_any_name_has_no_hooks():
    class Anything:
        def __getattr__(self, name: str) -> object:
            return self

    class Holder:
        thing = Anything()

    container = Container()
    container.provide(Holder, Holder())
    await run(container, "told")


# -- what is refused where it is written -----------------------------------------------


def test_what_would_never_be_called_is_refused():
    def inner() -> None: ...

    with pytest.raises(TypeError, match="inside a function"):
        hook("told")(inner)
    for wrong in (hook, lambda: hook(Told), lambda: hook("told", "")):  # type: ignore
        with pytest.raises(TypeError, match="the name that it is looked for by"):
            wrong()
    with pytest.raises(TypeError, match="a name without a colon, and not 'a:b'"):
        hook("told", name="a:b")
    with pytest.raises(TypeError, match="has no __call__"):
        hook("told")(Needed)
    with pytest.raises(TypeError, match="yields"):
        hook("told")(_opens)
    with pytest.raises(TypeError, match="takes a function"):
        hook("told")(Run("x"))  # type: ignore[type-var]


def _opens() -> Iterator[None]:
    yield
