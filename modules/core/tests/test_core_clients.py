"""A type that a plugin names in its metadata (RULE-33, RULE-26, SYS-5)."""

from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path
from typing import Annotated

import pytest

from kubed.core import Container, Label
from kubed.core.registry import clients

pytestmark = pytest.mark.unit

FILLS = """
    from acme_sdk.client import Client
    from kubed.core import provide

    @provide
    def client() -> Client:
        return Client(__name__)
    """
LABELLED = """
    from typing import Annotated
    from acme_sdk.client import Client
    from kubed.core import Label, provide

    @provide
    def client() -> Annotated[Client, Label("cache")]:
        return Client(__name__)
    """
BROKEN = "raise SystemExit('nobody asked for this one')"


@pytest.fixture
def Client(written):
    """Defined in ``acme_sdk.client``, and public as ``acme_sdk.api.Client``."""
    module = written.load(
        "acme_sdk.client",
        "class Client:\n    def __init__(self, of): self.of = of\n",
    )
    written.load("acme_sdk.api", "from .client import Client")
    return module.Client


async def of(c: Container, key) -> str:
    return (await c.resolve(key)).of


async def test_the_plugin_that_names_the_type_is_loaded_and_no_other(
    written,
    Client,
):
    written.write("acme_plug", FILLS)
    written.write("acme_other", BROKEN)
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    written.install("acme-other", acme_sdk__client__Other="acme_other")
    c = Container()
    assert c.knows(Client) and "acme_plug" not in sys.modules
    assert await of(c, Client) == "acme_plug"
    assert "acme_other" not in sys.modules


async def test_a_need_is_filled_from_the_metadata(written, Client):
    written.write("acme_plug", FILLS)
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    got = []

    def factory(client: Client, now: Client = None) -> None:
        got.extend([client.of, now.of])

    factory.__annotations__ |= {"client": Client, "now": Client}
    await Container().call(factory)
    Container().build_now(factory)
    assert got == ["acme_plug"] * 4


async def test_a_type_is_found_by_its_public_name(written, Client):
    written.write("acme_plug", FILLS)
    written.install("acme-plug", acme_sdk__api__Client="acme_plug")
    assert await of(Container(), Client) == "acme_plug"


async def test_looking_for_the_public_name_imports_nothing(written, Client):
    """Neither a module that isn't loaded, nor what a module gives lazily."""
    written.write("acme_unloaded", BROKEN)
    written.load("acme_lazy", "def __getattr__(name): raise SystemExit(name)")
    written.install("acme-a", acme_unloaded__Client="acme_plug")
    written.install("acme-b", acme_lazy__Client="acme_plug")
    with pytest.raises(LookupError, match="Client is not registered"):
        await Container().resolve(Client)
    assert "acme_unloaded" not in sys.modules


async def test_two_distributions_that_name_one_type_are_refused(written, Client):
    written.write("acme_one", BROKEN)
    written.write("acme_two", BROKEN)
    written.install("acme-one", acme_sdk__client__Client="acme_one")
    written.install("acme-two", acme_sdk__api__Client="acme_two")
    with pytest.raises(LookupError, match=r"Client.*acme-one.*acme-two"):
        await Container().resolve(Client)
    written.load("acme_app", FILLS)
    assert await of(Container(app="acme_app"), Client) == "acme_app"
    assert not {"acme_one", "acme_two"} & set(sys.modules)


async def test_a_second_one_counts_when_the_first_is_loaded(written, Client):
    written.write("acme_two", BROKEN)
    written.install("acme-one", acme_sdk__client__Client="acme_one")
    written.install("acme-two", acme_sdk__client__Client="acme_two")
    written.load("acme_one", FILLS)
    with pytest.raises(LookupError, match=r"acme-one.*acme-two"):
        await Container().resolve(Client)


async def test_two_that_clash_elsewhere_are_no_matter(written, Client):
    written.write("acme_plug", FILLS)
    written.install("acme-one", acme_other__Thing="acme_one")
    written.install("acme-two", acme_other__Thing="acme_two")
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    assert await of(Container(), Client) == "acme_plug"


async def test_an_entry_that_does_not_register_the_type_is_named(written, Client):
    written.write("acme_plug", "")
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    with pytest.raises(
        LookupError, match=r"clients\.kubed\.io.*'acme_sdk\.client\.Client'.*acme-plug"
    ):
        await Container().resolve(Client)


async def test_the_apps_own_does_not_hide_an_entry_that_registers_nothing(
    written,
    Client,
):
    written.write("acme_plug", "")
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    written.load("acme_app", LABELLED)
    with pytest.raises(LookupError, match=r"acme-plug.*doesn't register Client"):
        await Container(app="acme_app").resolve(Client)


async def test_an_app_can_have_a_line_of_its_own(written, Client):
    written.write("acme_app", FILLS)
    written.install("acme-app", acme_sdk__client__Client="acme_app")
    assert await of(Container(app="acme_app"), Client) == "acme_app"


async def test_an_entry_that_does_not_import_is_named(written, Client):
    written.write("acme_plug", "import acme_missing")
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    with pytest.raises(ImportError, match=r"'acme_sdk\.client\.Client'.*acme-plug"):
        await Container().resolve(Client)


@pytest.mark.parametrize("loaded_first", [True, False])
async def test_what_is_installed_counts_before_it_is_loaded(
    written,
    Client,
    loaded_first,
):
    """The app has one with a label, and the plugin's has none: that is the default."""
    written.write("acme_plug", FILLS)
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    if loaded_first:
        written.load("acme_plug", FILLS)
    written.load("acme_app", LABELLED)
    c = Container(app="acme_app")
    assert await of(c, Client) == "acme_plug"
    assert await of(c, Annotated[Client, Label("cache")]) == "acme_app"


async def test_a_label_that_the_app_fills_loads_no_plugin(written, Client):
    written.write("acme_plug", BROKEN)
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    written.load("acme_app", LABELLED)
    cache = Annotated[Client, Label("cache")]
    assert await of(Container(app="acme_app"), cache) == "acme_app"


async def test_a_label_can_come_from_the_metadata(written, Client):
    written.write("acme_plug", LABELLED)
    written.install("acme-plug", acme_sdk__client__Client="acme_plug")
    c = Container()
    cache = Annotated[Client, Label("cache")]
    assert await of(c, cache) == "acme_plug"
    with pytest.raises(LookupError, match="'cache'"):
        await c.resolve(Annotated[Client, Label("queue")])


async def test_what_the_container_has_reads_no_metadata(written, Client, monkeypatch):
    from importlib import metadata

    def refuse(**_):
        raise AssertionError("read")

    monkeypatch.setattr(metadata, "entry_points", refuse)
    c = Container()
    c.provide(Client, "mine")

    def factory(client, size=1, name="n"): ...

    factory.__annotations__ |= {"client": Client, "size": int, "name": str}
    assert await c.resolve(Client) == "mine"
    await c.call(factory)


def test_an_error_names_plugins_in_one_order_on_every_machine(monkeypatch):
    """The disk's order differs between machines."""
    points = [
        metadata.EntryPoint(name, "acme", "clients.kubed.io")
        for name in ("acme.B", "acme.C", "acme.A")
    ]
    monkeypatch.setattr(clients.metadata, "entry_points", lambda group: points)
    found = clients.Clients()
    found.naming(Path)
    assert [point.name for point in found._points] == ["acme.A", "acme.B", "acme.C"]
