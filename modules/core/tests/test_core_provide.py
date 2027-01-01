"""``@provide`` and the registry it records in (RULE-28, RULE-5)."""

from __future__ import annotations

import subprocess
import sys
from itertools import permutations
from typing import Annotated

import pytest

from kubed.core import SESSION, SINGLETON, TRANSIENT, Container, Label, Recipe, provide

pytestmark = pytest.mark.unit


# -- the registry ----------------------------------------------------------------------


async def test_a_container_sees_what_is_loaded_after_it(written):
    c = Container()
    plug = written.load(
        "acme_late",
        """
        from kubed.core import provide

        @provide
        class Client: ...
        """,
    )
    assert isinstance(await c.resolve(plug.Client), plug.Client)


async def test_what_is_built_stays_in_the_container(written):
    plug = written.load(
        "acme_two",
        "from kubed.core import provide\n@provide\nclass Client: ...\n",
    )
    one, two = Container(), Container()
    first = await one.resolve(plug.Client)
    assert await one.resolve(plug.Client) is first
    assert await two.resolve(plug.Client) is not first


FIVE = {
    "Config": "class Config:\n    def __init__(self): BUILT.append('Config')",
    "Db": "class Db:\n    def __init__(self, c: Config): BUILT.append('Db')",
    "Cache": "class Cache:\n    def __init__(self, c: Config, d: Db): BUILT.append('Cache')",
    "Users": "class Users:\n    def __init__(self, d: Db, c: Cache): BUILT.append('Users')",
    "App": "class App:\n    def __init__(self, u: Users, c: Cache): BUILT.append('App')",
}


@pytest.mark.parametrize("future", [True, False], ids=["strings", "as written"])
@pytest.mark.parametrize("order", list(permutations(FIVE))[::17])
async def test_the_order_in_a_file_does_not_matter(written, order, future):
    if not future and sys.version_info < (3, 14):
        pytest.skip("before 3.14, a type that is further down has to be a string")
    head = "from __future__ import annotations\n" if future else ""
    head += "from kubed.core import provide\nBUILT = []\n"
    five = written.load(
        "acme_five", head + "\n".join(f"@provide\n{FIVE[name]}" for name in order)
    )
    assert five.BUILT == []
    await Container().resolve(five.App)
    assert five.BUILT == ["Config", "Db", "Cache", "Users", "App"]


async def test_a_file_that_fails_to_import_leaves_nothing_behind(written):
    source = """
        from acme_type import Client
        from kubed.core import provide

        @provide
        def client() -> Client:
            return Client()
        """
    client = written.load("acme_type", "class Client: ...").Client
    with pytest.raises(ZeroDivisionError):
        written.load("acme_broken", source + "\n        1 / 0\n")
    c = Container()
    with pytest.raises(LookupError, match="is not registered"):
        await c.resolve(client)
    written.load("acme_mended", source)
    assert isinstance(await c.resolve(client), client)


def test_importing_the_core_does_not_load_the_registry():
    code = (
        "import sys, kubed.core\n"
        "assert not [m for m in sys.modules if m.startswith('kubed.core.')]"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


# -- what a decorated function stands for ----------------------------------------------


@pytest.mark.parametrize("future", ["", "from __future__ import annotations\n"])
@pytest.mark.parametrize(
    "factory",
    [
        "def make() -> Client: return Client()",
        "async def make() -> Client: return Client()",
        "def make() -> 'Client': return Client()",
        *[
            "once def make() -> Iterator[Client]: yield Client()",
            "once def make() -> Iterator['Client']: yield Client()",
            "once def make() -> Generator[Client, None, None]: yield Client()",
            "once async def make() -> AsyncIterator[Client]: yield Client()",
            "once async def make() -> AsyncGenerator[Client, None]: yield Client()",
            "once @contextmanager\ndef make() -> Iterator[Client]: yield Client()",
            "once @asynccontextmanager\nasync def make() -> AsyncIterator[Client]: yield Client()",
            "once def make() -> AbstractContextManager[Client]: return nullcontext(Client())",
            "once def make() -> AbstractAsyncContextManager[Client]: return nullcontext(Client())",
            "once def make() -> typing.ContextManager[Client]: return nullcontext(Client())",
            "once async def make() -> AbstractContextManager[Client]: return nullcontext(Client())",
        ],
    ],
)
async def test_a_factory_stands_for_what_it_gives(written, factory, future):
    """One for a single call can open it, and then close it."""
    how = '(lifetime="transient")' if factory.startswith("once ") else ""
    factory = factory.removeprefix("once ")
    plug = written.load(
        "acme_gives",
        f"""{future}
import typing
from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterator
from contextlib import *
from kubed.core import provide

class Client: ...

@provide{how}
{factory}
""",
    )
    c = Container()
    async with c.in_call():
        assert isinstance(await c.resolve(plug.Client), plug.Client)


@pytest.mark.parametrize("kind", ["def", "async def"])
async def test_a_generator_opens_and_closes(written, kind):
    of = "Iterator" if kind == "def" else "AsyncIterator"
    plug = written.load(
        "acme_opens",
        f"""
        from collections.abc import {of}
        from kubed.core import provide

        SEEN = []

        @provide
        class Url: ...

        class Client: ...

        @provide(lifetime="transient")
        {kind} client(url: Url) -> {of}[Client]:
            SEEN.append(type(url).__name__)
            yield Client()
            SEEN.append("closed")
        """,
    )
    c = Container()
    async with c.in_call():
        await c.resolve(plug.Client)
        assert plug.SEEN == ["Url"]
    assert plug.SEEN == ["Url", "closed"]


@pytest.mark.parametrize(
    "factory",
    [
        "@provide\ndef make() -> Iterator[Client]: yield Client()",
        "@provide\nasync def make() -> AsyncIterator[Client]: yield Client()",
        "@provide\n@contextmanager\ndef make() -> Iterator[Client]: yield Client()",
        "@provide(lifetime='session', by=str)\ndef make() -> Client: yield Client()",
        "@client\nasync def make() -> AsyncIterator[Client]: yield Client()",
        "class Plug(KubedModule):\n    @provide\n"
        "    def make(self) -> Iterator[Client]: yield Client()",
    ],
)
def test_what_is_shared_does_not_yield(written, factory):
    """Nobody knows when to go on after it, so it is refused where it is written."""
    head = "from collections.abc import AsyncIterator, Iterator\n"
    head += "from contextlib import contextmanager\n"
    head += "from kubed.core import KubedModule, client, provide\nclass Client: ...\n"
    with pytest.raises(TypeError) as refused:
        written.load("acme_yields", head + factory)
    said = str(refused.value)
    assert "acme_yields" in said and "make (" in said
    assert "Return it, and close it in a command or a hook of the app" in said


async def test_what_is_shared_gives_no_context_manager(written):
    plug = written.load(
        "acme_gives",
        """
        from contextlib import AbstractAsyncContextManager, nullcontext
        from kubed.core import provide
        class Client: ...
        @provide
        def make() -> AbstractAsyncContextManager[Client]: return nullcontext(Client())
        """,
    )
    with pytest.raises(LookupError, match="return what is inside it"):
        await Container().resolve(type("Other", (), {"__init__": lambda s, a: None}))
    assert plug


async def test_the_symbol_can_be_given(written):
    plug = written.load(
        "acme_given",
        """
        from typing import Annotated
        from kubed.core import Label, provide

        class Store: ...
        class Client: ...

        @provide(symbol=Store)
        class Redis(Store): ...

        @provide(symbol=Client)
        def client():
            return Client()

        @provide(symbol=Annotated[Store, Label("files")])
        class Files(Store): ...
        """,
    )
    c = Container()
    files = Annotated[plug.Store, Label("files")]
    assert type(await c.resolve(files)) is plug.Files
    assert type(await c.resolve(plug.Store)) is plug.Redis
    assert isinstance(await c.resolve(plug.Client), plug.Client)
    assert not c.knows(plug.Redis)


def test_it_returns_what_it_decorates(written):
    plug = written.load(
        "acme_returned",
        """
        from kubed.core import TRANSIENT, provide

        def made() -> int: ...

        same = provide(made) is made
        same_with_options = provide(lifetime=TRANSIENT)(made) is made
        """,
    )
    assert plug.same and plug.same_with_options


# -- lifetimes -------------------------------------------------------------------------


async def test_each_lifetime(written):
    plug = written.load(
        "acme_lives",
        """
        from kubed.core import SESSION, TRANSIENT, provide

        class Owner: ...
        class Desk: ...

        @provide
        class Kept: ...

        @provide(lifetime=TRANSIENT)
        class Fresh: ...

        @provide(lifetime=SESSION, by=Owner, ttl=60)
        def desk() -> Desk:
            return Desk()
        """,
    )
    c = Container()
    c.provide(plug.Owner, "ada")
    assert [c.lifetime_of(k) for k in (plug.Kept, plug.Fresh, plug.Desk)] == [
        SINGLETON,
        TRANSIENT,
        SESSION,
    ]
    assert await c.resolve(plug.Fresh) is not await c.resolve(plug.Fresh)
    desk = await c.resolve(plug.Desk)
    assert await c.resolve(plug.Desk) is desk
    await c.end_session("ada")
    assert await c.resolve(plug.Desk) is not desk


async def test_a_longer_lifetime_needs_no_shorter_one(written):
    plug = written.load(
        "acme_order",
        """
        from kubed.core import TRANSIENT, provide

        @provide(lifetime=TRANSIENT)
        class Fresh: ...

        @provide
        class Kept:
            def __init__(self, fresh: Fresh): ...
        """,
    )
    with pytest.raises(TypeError, match="Kept is a singleton and cannot depend on"):
        await Container().resolve(plug.Kept)


@pytest.mark.parametrize(
    ("options", "says"),
    [
        ({"lifetime": "forever"}, "'forever'"),
        ({"lifetime": SESSION}, "needs by="),
        ({"by": int}, "only a session"),
        ({"ttl": 5}, "only a session"),
    ],
)
def test_options_that_do_not_fit(options, says):
    with pytest.raises((TypeError, ValueError), match=says):
        provide(**options)


# -- reading nothing at import ---------------------------------------------------------

UNREADABLE = """
    from __future__ import annotations
    from typing import TYPE_CHECKING
    from kubed.core import provide

    if TYPE_CHECKING:
        from acme_nowhere import Client

    @provide
    def client() -> Client: ...

    @provide
    def says_nothing(): ...

    @provide(lifetime="transient")
    def not_an_iterator() -> Other:
        yield Other()

    @provide
    class Other: ...
    """


class Unfilled:
    def __init__(self, host: str) -> None: ...


@pytest.fixture
def unreadable(written):
    return written.load("acme_unreadable", UNREADABLE)


async def test_a_type_that_cannot_be_read_breaks_nothing_else(unreadable):
    assert isinstance(await Container().resolve(unreadable.Other), unreadable.Other)


async def test_a_factory_that_cannot_be_read_is_named_when_nothing_fills(unreadable):
    class Wanted: ...

    with pytest.raises(LookupError) as failed:
        await Container().resolve(Wanted)
    said = str(failed.value)
    assert "Wanted is not registered with this container" in said
    for factory in ("client", "says_nothing", "not_an_iterator"):
        assert f"acme_unreadable.{factory} (" in said
    assert "name 'Client' is not defined" in said


async def test_a_need_that_nothing_fills_names_it_too(unreadable):
    def factory(it: Unfilled) -> None: ...

    with pytest.raises(TypeError, match=r"needs 'it', .*acme_unreadable\.client \("):
        await Container().call(factory)


# -- what is refused -------------------------------------------------------------------


def test_what_is_defined_in_a_function_is_refused():
    class Local: ...

    def factory() -> int: ...

    for made in (Local, factory):
        with pytest.raises(TypeError, match=r"inside a function.*container\.register"):
            provide(made)


def test_a_type_from_elsewhere_is_refused():
    """``@provide(Redis)`` above a function would register Redis with no arguments."""
    with pytest.raises(TypeError, match=r"symbol=Recipe"):
        provide(Recipe)


@pytest.mark.parametrize("made", ["cache", 3, object()])
def test_what_is_no_class_or_function_is_refused(made):
    with pytest.raises(TypeError, match="a class or a function"):
        provide(made)
