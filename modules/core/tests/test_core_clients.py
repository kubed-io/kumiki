"""What ``@client`` makes is listed, and can be asked whether it is well."""

from __future__ import annotations

import asyncio
from time import monotonic
from typing import Annotated, Any

import pytest

from kubed.core import App, Client, Label, check_clients, client
from kubed.core.errors import Missing, TooLate, Unavailable

pytestmark = pytest.mark.unit

SDK = """
SEEN = []
class Broker:
    def __init__(self, url="broker"): self.url = url; SEEN.append(f"open {url}")
    async def ping(self): SEEN.append(f"ping {self.url}"); return "pong"
    def is_open(self): return not self.url.endswith("down")
    async def fails(self): raise ConnectionError(f"{self.url} is gone")
    async def hangs(self):
        try: await __import__("asyncio").sleep(60)
        finally: SEEN.append("let go")
class Mail(Broker):
    # A client that is a context manager too, as many are.
    async def __aenter__(self): SEEN.append("enter mail"); return self
    async def __aexit__(self, *error): SEEN.append("leave mail")
"""
HEAD = """
from __future__ import annotations
from collections.abc import AsyncIterator
from typing import Annotated
from broker_sdk import SEEN, Broker, Mail
from kubed.core import (
    Client, Command, Container, Label, KubedModule, Property, before, client, command,
    each, key, move, provide, remove, wrap,
)
"""
PLUG = """
class Plug(KubedModule): ...
key("url", str, "broker")
@client(ping="ping")
async def broker(url: Property[str]) -> AsyncIterator[Broker]:
    yield Broker(url)
    SEEN.append(f"close {url}")
@client
def mail() -> Mail: return Mail("mail")
"""
MANY = """
@each(Broker)
def brokers():
    SEEN.append("listed")
    return {"a": "url-a", "b": "url-b"}
"""


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch):
    for name in ("CONFIG_FILE", "URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def sdk(written):
    return written.load("broker_sdk", SDK)


@pytest.fixture
def make(written, sdk):
    def make(source: str = "", plug: str = PLUG) -> App:
        written.load("acme.main", HEAD + source)
        app = App("acme", file="acme.main", autoload=False)
        app.load(written.load("broker_plug", HEAD + plug).Plug)
        return app

    return make


async def errors(app: App, **how: Any) -> dict[str, str]:
    found = await check_clients(app.container, **how)
    return {name: str(health.error) for name, health in found.items()}


# -- the list ----------------------------------------------------------------------------


async def test_it_is_the_same_thing_as_by_its_type(make, sdk):
    box = make().container
    assert box.names(Client) == ["broker", "mail"]
    assert sdk.SEEN == []
    broker = await box.get(Client, "broker")
    assert broker is await box.get(sdk.Broker)
    mail = await box.get(Client, "mail")
    assert mail is await box.get(sdk.Mail) is await box.get(Client, "mail")
    assert sdk.SEEN == ["open broker", "open mail", "enter mail"]
    await box.aclose()
    assert sdk.SEEN[3:] == ["leave mail", "close broker"]


async def test_a_modules_count_once_it_is_loaded(make, written, sdk):
    app = make()
    more = written.load(
        "more_plug",
        HEAD + 'class Plug(KubedModule): ...\n@client("cache")\ndef f() -> dict: ...',
    )
    assert app.container.names(Client) == ["broker", "mail"]
    with pytest.raises(Missing, match="nothing provides Client labelled 'cache'"):
        await app.container.get(Client, "cache")
    app.load(more.Plug)
    assert app.container.names(Client) == ["broker", "mail", "cache"]


async def test_a_wrong_name_lists_those_there_are(make):
    with pytest.raises(Missing, match="the labels are 'broker', 'mail'"):
        await make().container.get(Client, "borker")


async def test_a_method_of_a_module(make, sdk):
    plug = """
class Plug(KubedModule):
    @client(ping="ping")
    async def broker(self) -> AsyncIterator[Broker]: yield Broker("mine")
"""
    app = make(plug=plug)
    assert app.container.names(Client) == ["broker"]
    assert await app.container.get(Client, "broker") is await app.container.get(
        sdk.Broker
    )
    assert (await check_clients(app.container))["broker"].well is True


async def test_a_class(make, sdk):
    app = make('@client("api", ping="ping")\nclass Api(Broker): ...')
    import acme.main

    assert app.container.names(Client) == ["broker", "mail", "api"]
    api = await app.container.get(Client, "api")
    assert type(api) is acme.main.Api


async def test_what_the_app_has_in_its_place(make, sdk):
    own = '@provide\ndef own() -> Broker: return Broker("own")'
    box = make(own).container
    assert box.names(Client) == ["broker", "mail"]
    assert (await box.get(Client, "broker")).url == "own"
    assert (await check_clients(box))["broker"].well is True


async def test_one_thing_is_listed_once_by_the_apps_name(make, sdk):
    own = '@client\ndef rabbit() -> Broker: return Broker("own")'
    box = make(own).container
    assert box.names(Client) == ["mail", "rabbit"]
    assert await box.get(Client, "broker") is await box.get(Client, "rabbit")
    assert list(await check_clients(box)) == ["rabbit"]


async def test_removed_and_moved(make, sdk):
    box = make('remove(Mail)\nmove(Client, "broker", "rabbit")').container
    assert box.names(Client) == ["rabbit"]
    rabbit = await box.get(Client, "rabbit")
    assert rabbit is await box.get(Client, "broker")
    with pytest.raises(Missing, match=r"'mail' is Mail, and nothing .* app removed it"):
        await box.get(Client, "mail")


async def test_out_of_the_list_and_still_there(make, sdk):
    box = make('remove(Client, "mail")').container
    assert box.names(Client) == ["broker"]
    assert (await box.get(sdk.Mail)).url == "mail"
    assert await check_clients(box) == {}


async def test_what_it_makes_is_moved_and_replaced(make, sdk):
    own = (
        'move(Broker, None, "theirs")\n'
        '@client\ndef own() -> Broker: return Broker("own")'
    )
    box = make(own).container
    assert box.names(Client) == ["broker", "mail", "own"]
    assert (await box.get(Client, "broker")).url == "broker"
    assert (await box.get(Client, "own")).url == "own"


async def test_what_wraps_it_is_around_it(make, sdk):
    own = '@wrap\ndef traced(it: Broker) -> Broker: return Broker(f"traced {it.url}")'
    box = make(own).container
    made = await box.get(Client, "broker")
    assert made.url == "traced broker" and made is await box.get(sdk.Broker)
    await check_clients(box)
    assert sdk.SEEN[-1] == "ping traced broker"


async def test_too_late(make, sdk):
    box = make().container
    await box.get(Client, "broker")
    with pytest.raises(TooLate):
        box.remove(sdk.Broker)


async def test_all_at_the_start_together(make, sdk):
    source = """
import asyncio
@client
async def slow() -> dict:
    await asyncio.sleep(0.05)
    SEEN.append("slow")
    return {}
@before("go")
async def connect_all(container: Container):
    names = await container.all_names(Client)
    await asyncio.gather(*(container.get(Client, name) for name in names))
@command
def go(): SEEN.append("go")
"""
    assert await asyncio.to_thread(make(source).run, "go") == 0
    at = sdk.SEEN.index("go")
    assert sorted(sdk.SEEN[:at]) == [
        *("enter mail", "open broker", "open mail", "slow"),
    ]


# -- with an @each -------------------------------------------------------------------------


async def test_those_of_an_each(make, sdk):
    box = make(MANY).container
    assert box.names(Client) == ["broker", "mail"]
    assert sdk.SEEN == []
    names = ["broker", "mail", "broker.a", "broker.b"]
    assert await box.all_names(Client) == names
    made = await box.get(Client, "broker.a")
    assert made.url == "url-a"
    assert made is await box.get(sdk.Broker, "a")
    with pytest.raises(Missing, match="Broker labelled 'c': the labels are 'a', 'b'"):
        await box.get(Client, "broker.c")
    with pytest.raises(Missing, match=r"Client labelled 'mail\.a'"):
        await box.get(Client, "mail.a")


async def test_the_pattern_alone_is_no_client_when_its_key_is_gone(make, sdk):
    box = make('remove(Property, "url")' + MANY).container
    assert box.names(Client) == ["mail"]
    assert await box.all_names(Client) == ["mail", "broker.a", "broker.b"]


async def test_the_default_is_listed_once(make, sdk):
    source = 'remove(Property, "url")' + MANY.replace(
        "each(Broker", 'each(Broker, default="a"'
    )
    box = make(source).container
    assert box.names(Client) == ["broker", "mail"]
    assert await box.all_names(Client) == ["broker", "mail", "broker.b"]
    assert await box.get(Client, "broker") is await box.get(Client, "broker.a")
    assert list(await check_clients(box)) == ["broker"]


async def test_those_of_an_each_are_asked_when_they_are_built(make, sdk):
    box = make('remove(Property, "url")' + MANY).container
    assert await check_clients(box) == {}
    assert sdk.SEEN == []
    await box.get(sdk.Broker, "b")
    found = await check_clients(box)
    assert list(found) == ["broker.b"] and found["broker.b"].well
    assert sdk.SEEN == ["listed", "open url-b", "ping url-b"]


# -- whether they are well -------------------------------------------------------------------


async def test_only_what_is_built_is_asked(make, sdk):
    box = make().container
    assert await check_clients(box) == {}
    assert sdk.SEEN == [] and box.built == {}
    await box.get(sdk.Broker)
    await box.get(sdk.Mail)
    broker, mail = (await check_clients(box)).values()
    assert broker.well is True and broker.error is None and broker.seconds >= 0
    assert mail.well is None  # nobody said how


@pytest.mark.parametrize(
    ("ping", "said"),
    [
        ('"ping"', "None"),
        ('"fails"', "broker is gone"),
        ('"nope"', "'Broker' object has no attribute 'nope'"),
        ("lambda broker: broker.fails()", "broker is gone"),
        ("lambda broker: broker.ping()", "None"),
        ("lambda broker: 1 / 0", "division by zero"),
        ("lambda broker: False", "it says that it isn't well"),
        ("lambda broker: 0", "None"),
        ("lambda broker: exec('raise SystemExit(3)')", "3"),
    ],
)
async def test_how_it_is_asked(make, sdk, ping, said):
    app = make(plug=PLUG.replace('"ping"', ping))
    await app.container.get(sdk.Broker)
    assert await errors(app) == {"broker": said}


async def test_each_has_the_time_and_all_go_at_once(make, sdk):
    plug = PLUG.replace('"ping"', '"hangs"').replace(
        "@client\n", '@client(ping="ping")\n'
    )
    app = make(MANY, plug)
    for name in ("broker", "mail", "broker.a", "broker.b"):
        await app.container.get(Client, name)
    began = monotonic()
    found = await errors(app, within=0.1)
    assert monotonic() - began < 0.3
    late = "didn't answer within 0.1 seconds"
    assert found == {
        "broker": f"broker {late}",
        "mail": "None",
        "broker.a": f"broker.a {late}",
        "broker.b": f"broker.b {late}",
    }
    await asyncio.sleep(0)
    assert sdk.SEEN.count("let go") == 3


async def test_whoever_asks_gives_up(make, sdk):
    app = make(plug=PLUG.replace('"ping"', '"hangs"'))
    await app.container.get(sdk.Broker)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(check_clients(app.container), 0.05)
    await asyncio.sleep(0)
    assert sdk.SEEN[-1] == "let go"


async def test_one_that_is_cancelled_from_inside(make, sdk):
    def ping(_: Any) -> None:
        raise asyncio.CancelledError

    app = make("@client('odd', ping=lambda it: PING(it))\ndef odd() -> dict: return {}")
    import acme.main

    acme.main.PING = ping
    await app.container.get(Client, "odd")
    assert await errors(app) == {"odd": "odd was cancelled"}


async def test_a_fake_is_asked_too(make, sdk):
    box = make().container
    box.provide(sdk.Broker, sdk.Broker("fake"))
    box.provide(Annotated[Client, Label("other")], object())
    assert box.names(Client) == ["broker", "mail", "other"]
    found = await check_clients(box)
    assert {name: health.well for name, health in found.items()} == {
        "broker": True,
        "other": None,
    }


async def test_a_client_that_is_down_fails_whoever_asks_and_not_the_check(make, sdk):
    plug = PLUG.replace("yield Broker(url)", "raise Unavailable('down'); yield")
    box = make(plug="from kubed.core import Unavailable\n" + plug).container
    with pytest.raises(Unavailable):
        await box.get(Client, "broker")
    assert await check_clients(box) == {}


# -- how it is written ----------------------------------------------------------------------


def test_what_it_takes():
    with pytest.raises(ValueError, match="can't be a client's name"):
        client("a.b")
    with pytest.raises(ValueError, match="can't be a client's name"):
        client("")
    with pytest.raises(TypeError, match="ping= is a function or the name of a method"):
        client(ping=3)  # type: ignore[call-overload]
