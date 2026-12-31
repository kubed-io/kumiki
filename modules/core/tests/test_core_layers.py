"""The app before a plugin before the core, and too late (RULE-29, 30, 35)."""

from __future__ import annotations

import asyncio
import importlib
from typing import Annotated

import pytest

from kubed.core import SINGLETON, Container, Label, Recipe

pytestmark = pytest.mark.unit

FILLS = """
    from acme_sdk import Client
    from kubed.core import provide

    @provide
    def client() -> Client:
        return Client(__name__)
    """
SDK = """
    class Client:
        def __init__(self, of): self.of = of
    """


@pytest.fixture
def Client(written):
    return written.load("acme_sdk", SDK).Client


@pytest.fixture
def fill(written, Client):
    """Loads a module of that name which fills ``Client``."""
    return lambda name, source=FILLS: written.load(name, source)


async def of(c: Container, key) -> str:
    return (await c.resolve(key)).of


@pytest.mark.parametrize("app_first", [True, False])
async def test_the_app_replaces_a_plugin(fill, Client, app_first):
    names = ["acme_app.clients", "acme_plug"]
    for name in names if app_first else names[::-1]:
        fill(name)
    assert await of(Container(app="acme_app"), Client) == "acme_app.clients"
    assert await of(Container(app="acme_plug"), Client) == "acme_plug"


async def test_a_package_that_only_starts_alike_is_not_the_app(fill, Client):
    fill("acme_app_extra")
    fill("acme_app")
    assert await of(Container(app="acme_app"), Client) == "acme_app"


async def test_main_is_the_apps(fill, Client, monkeypatch):
    fill("acme_plug")
    main = fill("acme_script", "from kubed.core import provide\n")
    code = "from acme_sdk import Client\n@provide\ndef c() -> Client: return Client('main')"
    exec(code, main.__dict__ | {"__name__": "__main__"})
    assert await of(Container(app="acme_app"), Client) == "main"
    with pytest.raises(LookupError, match="more than one plugin"):
        await Container().resolve(Client)


async def test_a_plugin_replaces_the_cores(fill, Client, monkeypatch):
    core = fill("acme_core")
    code = "@provide\ndef c() -> Client: return Client('core')"
    exec(code, core.__dict__ | {"__name__": "kubed.core.plugin"})
    assert await of(Container(), Client) == "acme_core"


async def test_the_cores_own_is_there_without_a_plugin(fill, Client):
    core = fill(
        "acme_core", "from acme_sdk import Client\nfrom kubed.core import provide"
    )
    code = "@provide\ndef c() -> Client: return Client('core')"
    exec(code, core.__dict__ | {"__name__": "kubed.core.plugin"})
    assert await of(Container(app="acme_app"), Client) == "core"


async def test_the_containers_own_replaces_the_apps(fill, Client):
    fill("acme_app")
    c = Container(app="acme_app")
    c.register(Client, Recipe(lambda: Client("container"), SINGLETON))
    assert await of(c, Client) == "container"
    c = Container(app="acme_app")
    c.provide(Client, Client("value"))
    assert await of(c, Client) == "value"


async def test_a_layer_is_looked_at_for_each_symbol(fill, Client):
    """The app's labelled one doesn't replace the plugin's default."""
    fill("acme_plug")
    fill(
        "acme_app",
        """
        from typing import Annotated
        from acme_sdk import Client
        from kubed.core import Label, provide

        @provide
        def cache() -> Annotated[Client, Label("cache")]:
            return Client("cache")
        """,
    )
    c = Container(app="acme_app")
    assert await of(c, Client) == "acme_plug"
    assert await of(c, Annotated[Client, Label("cache")]) == "cache"


async def test_two_plugins_are_refused_when_asked_for(fill, Client):
    fill("acme_one")
    fill("acme_two")
    c = Container(app="acme_app")
    with pytest.raises(LookupError) as failed:
        await c.resolve(Client)
    said = str(failed.value)
    assert "more than one plugin" in said
    for name in ("acme_one", "acme_two"):
        assert f"{name}.client (" in said and f"{name}.py:5)" in said
    fill("acme_app")
    assert await of(c, Client) == "acme_app"


async def test_the_apps_own_twice_is_refused(fill, Client):
    twice = FILLS + FILLS  # under one name in one file, so the line tells them apart
    fill("acme_app", twice)
    with pytest.raises(LookupError, match=r"twice.*acme_app\.py:5.*acme_app\.py:12"):
        await Container(app="acme_app").resolve(Client)


async def test_a_reload_is_not_two(fill, Client, written):
    module = fill("acme_app")
    written.write("acme_app", "\n\n" + FILLS.replace("__name__", "'reloaded'"))
    importlib.reload(module)
    assert await of(Container(app="acme_app"), Client) == "reloaded"


async def test_a_reload_leaves_what_was_built(fill, Client):
    module = fill("acme_app")
    c = Container(app="acme_app")
    built = await c.resolve(Client)
    importlib.reload(module)
    assert await c.resolve(Client) is built


# -- too late --------------------------------------------------------------------------


async def test_an_app_that_comes_late_is_found_when_it_is_asked_for_again(
    fill,
    Client,
):
    fill("acme_plug")
    c = Container(app="acme_app")
    assert await of(c, Client) == "acme_plug"
    fill("acme_app")
    with pytest.raises(RuntimeError) as failed:
        await c.resolve(Client)
    said = str(failed.value)
    assert "Client is built already" in said
    assert "acme_plug.client (" in said and "acme_app.client (" in said


async def test_a_second_plugin_that_comes_late_breaks_nobody(fill, Client, caplog):
    """What is in use goes on, and says so once. A new container is refused."""
    fill("acme_one")
    c = Container()
    first = await c.resolve(Client)
    fill("acme_two")
    assert await c.resolve(Client) is first
    assert await c.resolve(Client) is first
    (said,) = [r.getMessage() for r in caplog.records if r.name == "kubed.core"]
    assert "Client goes on" in said and "more than one plugin" in said
    with pytest.raises(LookupError, match="more than one plugin"):
        await Container().resolve(Client)


async def test_a_late_plugin_that_loses_changes_nothing(fill, Client):
    fill("acme_app")
    c = Container(app="acme_app")
    first = await c.resolve(Client)
    fill("acme_plug")
    assert await c.resolve(Client) is first


async def test_one_that_changes_while_it_is_built_is_found(fill, Client):
    """The asker gave up, so nobody was handed it, and it was built all the same."""
    slow = fill(
        "acme_plug",
        """
        import asyncio
        from acme_sdk import Client
        from kubed.core import provide

        GO = asyncio.Event()

        @provide
        async def client() -> Client:
            await GO.wait()
            return Client("slow")
        """,
    )
    c = Container(app="acme_app")
    asking = asyncio.create_task(c.resolve(Client))
    await asyncio.sleep(0)
    fill("acme_app")
    with pytest.raises(RuntimeError, match="Client is being built"):
        async with asyncio.timeout(0.5):
            await c.resolve(Client)
    asking.cancel()
    slow.GO.set()
    await asyncio.sleep(0.01)
    with pytest.raises(RuntimeError, match="Client is built already"):
        await c.resolve(Client)


async def test_an_override_is_never_too_late(fill, Client):
    fill("acme_plug")
    c = Container()
    await c.resolve(Client)
    c.overrides[Client] = "fake"
    assert await c.resolve(Client) == "fake"
