"""A wrapper gets what it takes the place of, and never itself (RULE-36)."""

from __future__ import annotations

import asyncio
from importlib import metadata
from itertools import permutations
from typing import Annotated, Any

import pytest

from kubed.core import SESSION, SINGLETON, TRANSIENT, Container, Label, Recipe, wrap

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from typing import Annotated
from acme_sdk import SEEN, Client, Owner, Traced, Url
from kubed.core import Label, SESSION, TRANSIENT, provide, wrap
"""
SDK = """
SEEN = []

class Owner: ...
class Url: ...

class Client:
    def __init__(self, of: str = "sdk"): self.of = of

class Traced(Client):
    def __init__(self, client: Client, of: str = "traced"):
        self.below, self.of = client, f"{of}({client.of})"
"""
PLUG = "@provide\ndef client() -> Client: return Client('plug')\n"


@pytest.fixture
def sdk(written):
    return written.load("acme_sdk", SDK)


@pytest.fixture
def load(written, sdk):
    return lambda name, *sources: written.load(name, HEAD + "\n".join(sources))


def wrapper(of: str, name: str = "traced") -> str:
    return (
        f"@wrap\ndef {name}(client: Client) -> Client: return Traced(client, '{of}')\n"
    )


def app(**options: Any) -> Container:
    return Container(app="acme_app", **options)


def needing(key: Any) -> Any:
    def factory(it) -> Any:
        return [it]

    factory.__annotations__["it"] = key
    return factory


# -- what it is handed -----------------------------------------------------------------


@pytest.mark.parametrize(
    "written_as",
    [
        "@wrap\ndef traced(client: Client) -> Client: return Traced(client)",
        "@wrap\nasync def traced(client: Client) -> Client: return Traced(client)",
        "@wrap()\ndef traced(client: Client | None = None) -> Client: return Traced(client)",
        "@wrap(symbol=Client)\ndef traced(client: Client): return Traced(client)",
        "from collections.abc import Iterator\n@wrap\ndef traced(client: Client) -> Iterator[Client]: yield Traced(client)",
        "from collections.abc import AsyncIterator\n@wrap\nasync def traced(client: Client) -> AsyncIterator[Client]: yield Traced(client)",
        "@wrap(symbol=Client)\nclass Mine(Traced):\n    def __init__(self, client: Client): super().__init__(client)",
    ],
    ids=["def", "async", "may be none", "symbol", "yields", "async yields", "class"],
)
async def test_it_gets_the_one_below_and_is_what_everyone_gets(load, sdk, written_as):
    load("acme_plug", PLUG)
    load("acme_app", written_as)
    c = app()
    client = await c.resolve(sdk.Client)
    assert client.of == "traced(plug)"
    assert await c.resolve(sdk.Client) is client
    assert await c.call(needing(sdk.Client)) == [client]
    await c.aclose()


async def test_it_can_have_other_needs(load, sdk):
    load("acme_plug", PLUG)
    load(
        "acme_app",
        "@provide\ndef url() -> Url: return 'example.com'",
        "@wrap\ndef traced(url: Url, client: Client) -> Client: return Traced(client, url)",
    )
    assert (await app().resolve(sdk.Client)).of == "example.com(plug)"


async def test_a_need_of_its_own_that_asks_for_it_is_a_loop(load, sdk):
    load("acme_plug", PLUG)
    load(
        "acme_app",
        "@provide\ndef url(client: Client) -> Url: return client.of",
        "@wrap\ndef traced(url: Url, client: Client) -> Client: return Traced(client, url)",
    )
    with pytest.raises(TypeError, match="Client -> Url -> Client is a cycle"):
        await app().resolve(sdk.Client)


async def test_one_that_does_not_ask_for_it_is_an_error(load, sdk):
    load("acme_plug", PLUG + "BUILT = []")
    load("acme_app", "@wrap\ndef traced(url: Url) -> Client: ...")
    with pytest.raises(TypeError) as failed:
        await app().resolve(sdk.Client)
    said = str(failed.value)
    assert "acme_app.traced (" in said and "wraps Client" in said
    assert "no parameter of it asks for Client" in said


# -- what it wraps ---------------------------------------------------------------------


async def test_it_wraps_the_one_that_the_layers_chose(load, sdk):
    load("acme_plug", PLUG, wrapper("w"))
    load("acme_app", "@provide\ndef client() -> Client: return Client('app')")
    assert (await app().resolve(sdk.Client)).of == "w(app)"
    c = app()
    c.register(sdk.Client, Recipe(lambda: sdk.Client("container"), SINGLETON))
    assert (await c.resolve(sdk.Client)).of == "w(container)"
    c = app()
    c.provide(sdk.Client, sdk.Client("value"))
    assert (await c.resolve(sdk.Client)).of == "w(value)"


async def test_a_value_is_not_closed_and_its_wrapper_is(load, sdk):
    load(
        "acme_app",
        "from collections.abc import Iterator",
        "@wrap\ndef traced(client: Client) -> Iterator[Client]:",
        "    yield Traced(client)",
        "    SEEN.append('closed')",
    )
    c, value = app(), sdk.Client("value")
    c.provide(sdk.Client, value)
    assert (await c.resolve(sdk.Client)).below is value
    await c.aclose()
    assert sdk.SEEN == ["closed"]
    assert (await c.resolve(sdk.Client)).below is value


async def test_an_override_is_wrapped_by_nothing(load, sdk):
    load("acme_app", wrapper("w"))
    c = app()
    c.overrides[sdk.Client] = "fake"
    assert await c.resolve(sdk.Client) == "fake"


async def test_it_wraps_a_plain_class(written):
    module = written.load(
        "acme_app",
        """
        from kubed.core import wrap

        class Hub: ...

        @wrap
        def louder(hub: Hub) -> Hub:
            hub.loud = True
            return hub

        def ask(hub: Hub): return hub
        """,
    )
    assert (await Container().call(module.ask)).loud
    assert Container().build_now(module.ask).loud
    assert Container().needs_of(module.ask) == {"hub": module.Hub}


async def test_a_plugin_that_is_only_installed_is_wrapped(load, written, sdk):
    written.write("acme_plug", HEAD + PLUG)
    written.install("acme-plug", acme_sdk__Client="acme_plug")
    load("acme_app", wrapper("w"))
    assert (await app().resolve(sdk.Client)).of == "w(plug)"


@pytest.mark.parametrize("ask", ["resolve", "call", "build_now"])
async def test_with_nothing_to_wrap_the_error_names_it(load, sdk, ask):
    load("acme_app", wrapper("w"))
    c = app()
    with pytest.raises((LookupError, TypeError)) as failed:
        if ask == "resolve":
            await c.resolve(sdk.Client)
        elif ask == "call":
            await c.call(needing(sdk.Client))
        else:
            c.build_now(needing(sdk.Client))
    said = str(failed.value)
    assert "acme_app.traced (" in said and "nothing to wrap" in said


async def test_with_nothing_to_wrap_an_optional_need_is_left(load, sdk):
    load("acme_app", wrapper("w"))
    c = app()
    assert not c.knows(sdk.Client)
    assert await c.call(needing(sdk.Client | None)) == [None]


# -- labels ----------------------------------------------------------------------------

CACHE = """
Cache = Annotated[Client, Label("cache")]

@provide
def cache() -> Cache: return Client("cache")
"""
WRAPS_CACHE = "@wrap\ndef t(it: Annotated[Client, Label('cache')]) -> Annotated[Client, Label('cache')]: return Traced(it, 'c')\n"


async def test_a_labelled_one_is_wrapped_by_its_label_alone(load, sdk):
    load("acme_plug", PLUG, CACHE)
    load("acme_app.one", WRAPS_CACHE)
    cache = Annotated[sdk.Client, Label("cache")]
    assert (await app().resolve(cache)).of == "c(cache)"
    assert (await app().resolve(sdk.Client)).of == "plug"
    load("acme_app.two", wrapper("w"))
    assert (await app().resolve(cache)).of == "c(cache)"
    assert (await app().resolve(sdk.Client)).of == "w(plug)"


@pytest.mark.parametrize("wraps", [WRAPS_CACHE, wrapper("c")], ids=["label", "type"])
async def test_the_one_that_the_type_alone_means_is_one_thing(load, sdk, wraps):
    """The only one has a label, so both names stand for it and both get the wrapper."""
    load("acme_plug", CACHE)
    load("acme_app", wraps)
    c = app()
    client = await c.resolve(sdk.Client)
    assert client.of == "c(cache)"
    assert await c.resolve(Annotated[sdk.Client, Label("cache")]) is client


async def test_a_plugin_that_does_not_load_is_no_matter_to_a_label(load, written, sdk):
    """Whether a wrapper of the type is this label's too can't be told then."""
    written.write("acme_plug", "import acme_missing")
    written.install("acme-plug", acme_sdk__Client="acme_plug")
    load("acme_app", CACHE, wrapper("w"))
    cache = Annotated[sdk.Client, Label("cache")]
    assert (await app().resolve(cache)).of == "cache"
    with pytest.raises(ImportError, match="acme-plug"):
        await app().resolve(sdk.Client)


async def test_a_label_that_nothing_has_names_the_wrapper_too(load, sdk):
    load("acme_plug", PLUG)
    load("acme_app", WRAPS_CACHE)
    with pytest.raises(LookupError) as failed:
        await app().resolve(Annotated[sdk.Client, Label("cache")])
    said = str(failed.value)
    assert "nothing provides Client labelled 'cache'" in said
    assert "acme_app.t (" in said and "nothing to wrap" in said


# -- several ---------------------------------------------------------------------------


@pytest.mark.parametrize("order", list(permutations(range(4)))[::3])
async def test_the_order_does_not_depend_on_what_was_loaded_first(load, sdk, order):
    """A plugin's inside the app's, then by the module's name, then as it is written."""
    modules = [
        ("acme_app.first", [wrapper("app1", "z"), wrapper("app2", "a")]),
        ("acme_zed", [PLUG, wrapper("zed")]),
        ("acme_one", [wrapper("one")]),
        ("acme_app.late", [wrapper("late")]),
    ]
    for each in order:
        name, sources = modules[each]
        load(name, *sources)
    of = (await app().resolve(sdk.Client)).of
    assert of == "late(app2(app1(zed(one(plug)))))"


@pytest.mark.parametrize("backwards", [False, True])
async def test_the_order_does_not_depend_on_the_disks(
    written, sdk, monkeypatch, backwards
):
    """One distribution's lines are read in the order that the disk gives them."""
    written.write("acme_one", HEAD + PLUG + wrapper("one"))
    written.write("acme_two", HEAD + wrapper("two"))
    written.load("acme_api", "from acme_sdk import Client")
    written.install(
        "acme-plug", acme_sdk__Client="acme_one", acme_api__Client="acme_two"
    )
    real = metadata.entry_points

    def listed(**wanted: Any) -> Any:
        return sorted(real(**wanted), reverse=backwards)

    monkeypatch.setattr(metadata, "entry_points", listed)
    assert (await app().resolve(sdk.Client)).of == "two(one(plug))"


# -- how long it lives -----------------------------------------------------------------

OPENS = """
from contextlib import asynccontextmanager

@{how}
async def {name}({needs}) -> AsyncIterator[Client]:
    SEEN.append("{name} opened")
    yield {gives}
    SEEN.append("{name} closed")
"""


def opens(how: str, name: str, needs: str, gives: str) -> str:
    source = OPENS.format(how=how, name=name, needs=needs, gives=gives)
    return "from collections.abc import AsyncIterator\n" + source


IN_AND_OUT = ["base opened", "over opened", "over closed", "base closed"]
OVER = opens("wrap", "over", "client: Client", "Traced(client)")


async def test_a_singleton_is_closed_after_its_wrapper(load, sdk):
    load("acme_plug", opens("provide", "base", "", "Client()"))
    load("acme_app", OVER)
    c = app()
    clients = await asyncio.gather(*(c.resolve(sdk.Client) for _ in range(5)))
    assert len(set(clients)) == 1
    await c.aclose()
    assert sdk.SEEN == IN_AND_OUT


async def test_a_transients_wrapper_lives_for_the_call(load, sdk):
    how = "provide(lifetime=TRANSIENT)"
    load("acme_plug", opens(how, "base", "", "Client()"))
    load("acme_app", OVER)
    c = app()
    assert c.lifetime_of(sdk.Client) == TRANSIENT
    async with c.in_call():
        first = await c.resolve(sdk.Client)
        assert await c.resolve(sdk.Client) is first
    assert sdk.SEEN == IN_AND_OUT
    async with c.in_call():
        assert await c.resolve(sdk.Client) is not first
    assert sdk.SEEN == IN_AND_OUT * 2


async def test_a_sessions_wrapper_lives_for_the_session(load, sdk):
    how = "provide(lifetime=SESSION, by=Owner)"
    load("acme_plug", opens(how, "base", "", "Client()"))
    load("acme_app", OVER)
    c = app()
    c.provide(sdk.Owner, "ada")
    assert c.lifetime_of(sdk.Client) == SESSION
    first = await c.resolve(sdk.Client)
    assert await c.resolve(sdk.Client) is first
    await c.end_session("ada")
    assert sdk.SEEN == IN_AND_OUT
    assert await c.resolve(sdk.Client) is not first
    await c.aclose()
    assert sdk.SEEN == IN_AND_OUT * 2


async def test_a_wrapper_needs_nothing_that_lives_shorter(load, sdk):
    load("acme_plug", PLUG)
    load(
        "acme_app",
        "@provide(lifetime=TRANSIENT)\ndef url() -> Url: return Url()",
        "@wrap\ndef traced(url: Url, client: Client) -> Client: return Traced(client)",
    )
    with pytest.raises(TypeError, match="Client is a singleton and cannot depend on"):
        await app().resolve(sdk.Client)


async def test_build_now_wraps_too_and_builds_one(load, sdk):
    load("acme_plug", PLUG, wrapper("inner"))
    load("acme_app", wrapper("outer"))
    c = app()
    (client,) = c.build_now(needing(sdk.Client))
    assert client.of == "outer(inner(plug))"
    assert await c.resolve(sdk.Client) is client
    assert c.build_now(needing(sdk.Client)) == [client]


async def test_a_build_that_fails_below_is_the_askers_error(load, sdk):
    load("acme_plug", "@provide\ndef client() -> Client: raise ConnectionError('down')")
    load("acme_app", wrapper("w"))
    with pytest.raises(ConnectionError, match="down"):
        await app().resolve(sdk.Client)


# -- too late --------------------------------------------------------------------------


@pytest.mark.parametrize("wrapped_before", [True, False])
async def test_an_apps_that_comes_late_is_an_error(load, sdk, wrapped_before):
    load("acme_plug", PLUG, *[wrapper("w")] * wrapped_before)
    c = app()
    await c.resolve(sdk.Client)
    load("acme_app", wrapper("late"))
    with pytest.raises(RuntimeError) as failed:
        await c.resolve(sdk.Client)
    said = str(failed.value)
    assert "Client is built already" in said
    assert "acme_app.traced (" in said and "too late" in said


@pytest.mark.parametrize("wrapped_before", [True, False])
async def test_a_plugins_that_comes_late_breaks_nobody(
    load, sdk, caplog, wrapped_before
):
    load("acme_plug", PLUG)
    load("acme_app", *[wrapper("w")] * wrapped_before)
    c = app()
    client = await c.resolve(sdk.Client)
    load("acme_late", wrapper("late"))
    assert await c.resolve(sdk.Client) is client
    load("acme_other", "")
    load("acme_more", "@provide\nclass Another: ...")  # so that it is worked out again
    assert await c.resolve(sdk.Client) is client
    assert c.build_now(needing(sdk.Client)) == [client]
    (said,) = [r.getMessage() for r in caplog.records if r.name == "kubed.core"]
    assert "Client goes on" in said and "acme_late.traced (" in said
    of = (await app().resolve(sdk.Client)).of
    assert of == ("w(late(plug))" if wrapped_before else "late(plug)")


async def test_one_that_cannot_work_breaks_nobody_when_it_comes_late(load, sdk):
    load("acme_plug", PLUG)
    c = app()
    client = await c.resolve(sdk.Client)
    load("acme_late", "@wrap\ndef traced(url: Url) -> Client: ...")
    assert await c.resolve(sdk.Client) is client


SLOW = """
import asyncio
GO = asyncio.Event()

@provide
async def client() -> Client:
    await GO.wait()
    return Client("slow")
"""


async def test_a_plugins_that_comes_while_it_is_built_breaks_nobody(load, sdk):
    slow = load("acme_plug", SLOW)
    c = app()
    first = asyncio.create_task(c.resolve(sdk.Client))
    await asyncio.sleep(0)
    load("acme_late", wrapper("late"))
    second = asyncio.create_task(c.resolve(sdk.Client))
    await asyncio.sleep(0)
    slow.GO.set()
    async with asyncio.timeout(1):
        one, two = await asyncio.gather(first, second)
    assert one is two is await c.resolve(sdk.Client)


async def test_an_apps_that_comes_while_it_is_built_is_an_error(load, sdk):
    slow = load("acme_plug", SLOW)
    c = app()
    first = asyncio.create_task(c.resolve(sdk.Client))
    await asyncio.sleep(0)
    load("acme_app", wrapper("late"))
    second = asyncio.create_task(c.resolve(sdk.Client))
    await asyncio.sleep(0)
    slow.GO.set()
    async with asyncio.timeout(1):
        told = await asyncio.gather(first, second, return_exceptions=True)
    assert [type(each) for each in told].count(RuntimeError) >= 1
    with pytest.raises(RuntimeError, match="Client is built already"):
        await c.resolve(sdk.Client)


async def test_a_reload_is_not_late(load, sdk, written):
    import importlib

    load("acme_plug", PLUG)
    module = load("acme_app", wrapper("w"))
    c = app()
    client = await c.resolve(sdk.Client)
    importlib.reload(module)
    assert await c.resolve(sdk.Client) is client
    assert (await app().resolve(sdk.Client)).of == "w(plug)"


async def test_the_container_refuses_another_below_a_wrapper(load, sdk):
    load("acme_plug", PLUG)
    load("acme_app", wrapper("w"))
    c = app()
    await c.resolve(sdk.Client)
    with pytest.raises(RuntimeError, match="Client is built already"):
        c.register(sdk.Client, Recipe(lambda: sdk.Client("other"), SINGLETON))


# -- what is refused when it is registered ---------------------------------------------


def test_a_class_has_to_say_what_it_wraps():
    class Mine: ...

    Mine.__qualname__ = "Mine"
    with pytest.raises(TypeError, match=r"@wrap\(symbol=\.\.\.\)"):
        wrap(Mine)


def test_what_is_defined_in_a_function_is_refused():
    def local(it: int) -> int: ...

    with pytest.raises(TypeError, match=r"inside a function, and @wrap is for"):
        wrap(local)


@pytest.mark.parametrize("made", ["cache", 3])
def test_what_is_no_class_or_function_is_refused(made):
    with pytest.raises(TypeError, match="@wrap takes a class or a function"):
        wrap(made)


async def test_one_that_cannot_be_read_is_said_once(written, sdk, load, caplog):
    load("acme_plug", PLUG)
    load(
        "acme_app",
        "from typing import TYPE_CHECKING",
        "if TYPE_CHECKING: from acme_nowhere import Thing",
        "@wrap\ndef traced(it: Thing) -> Thing: ...",
    )
    c = app()
    for _ in range(3):
        assert (await c.resolve(sdk.Client)).of == "plug"
    await c.call(needing(sdk.Client | None))
    (said,) = [r.getMessage() for r in caplog.records if r.name == "kubed.core"]
    assert "acme_app.traced (" in said and "'Thing' is not defined" in said
