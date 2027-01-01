"""An app has many of what a module makes once (``@each``)."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

import pytest

from kubed.core import App, Container, Label, Property, Recipe, each
from kubed.core.errors import Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

SDK = """
SEEN = []
class Connection:
    def __init__(self, url, **more):
        self.url, self.more = url, more
        SEEN.append(f"open {url}")
    def close(self): SEEN.append(f"close {self.url}")
class Tracer: ...
"""
HEAD = """
from __future__ import annotations
from collections.abc import AsyncIterator, Iterator
from typing import Annotated
from rabbit_sdk import SEEN, Connection, Tracer
from kubed.core import (
    SESSION, TRANSIENT, Config, Container, Label, KubedModule, Property, client, command,
    config, each, key, move, provide, remove, wrap,
)
def called(name): return Annotated[Connection, Label(name)]
"""
RABBIT = """
class Plug(KubedModule): ...
@config("rabbitmq")
class RabbitConfig(Config):
    url: str = "amqp://localhost"
@provide
def connection(rabbitmq: Property[RabbitConfig]) -> Iterator[Connection]:
    made = Connection(rabbitmq.url)
    yield made
    made.close()
"""
MANY = """
from rabbit_plug import RabbitConfig
key("rabbits", dict[str, RabbitConfig], {
    "orders": {"url": "amqp://orders"}, "logs": {"url": "amqp://logs"},
    "rest": {"url": "amqp://rest"},
})
@each(Connection)
def rabbits(rabbits: Property[dict[str, RabbitConfig]]):
    SEEN.append("listed")
    return rabbits
"""


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch):
    for name in ("CONFIG_FILE", "RABBITMQ_URL", "RABBITS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def sdk(written):
    return written.load("rabbit_sdk", SDK)


@pytest.fixture
def make(written, sdk):
    """An app whose file has ``source``, with the modules loaded before it is."""

    def make(source: str = MANY, rabbit: str = RABBIT, **more: str) -> App:
        plugs = [
            written.load(name, HEAD + its).Plug
            for name, its in {"rabbit_plug": rabbit, **more}.items()
        ]
        written.load("acme.main", HEAD + source)
        app = App("acme", file="acme.main", autoload=False)
        for plug in plugs:
            app.load(plug)
        return app

    return make


def labelled(sdk, name: str) -> Any:
    return Annotated[sdk.Connection, Label(name)]


def needing(key: Any) -> Any:
    def factory(it) -> Any:
        return it

    factory.__annotations__["it"] = key
    return factory


# -- the one of a name ------------------------------------------------------------------


async def test_only_those_that_are_asked_for_are_opened_each_once(make, sdk):
    box = make('remove(Property, "rabbitmq")' + MANY).container
    assert sdk.SEEN == []
    orders, again = await asyncio.gather(
        *(box.get(sdk.Connection, "orders") for _ in range(2))
    )
    logs = await box.get(sdk.Connection, "logs")
    assert orders is again is not logs
    assert await box.call(needing(labelled(sdk, "orders"))) is orders
    assert sdk.SEEN == ["listed", "open amqp://orders", "open amqp://logs"]
    await box.aclose()
    assert sdk.SEEN[3:] == ["close amqp://logs", "close amqp://orders"]


async def test_the_modules_own_is_there_beside_them(make, sdk):
    box = make().container
    assert (await box.get(sdk.Connection)).url == "amqp://localhost"
    assert sdk.SEEN == ["open amqp://localhost"]  # nothing is listed for it


async def test_a_name_that_is_not_there_lists_those_that_are(make, sdk):
    box = make().container
    with pytest.raises(Missing) as failed:
        await box.get(sdk.Connection, "ordres")
    said = str(failed.value)
    assert "nothing provides Connection labelled 'ordres'" in said
    assert "the labels are 'logs', 'orders', 'rest', by acme.main.rabbits" in said
    assert "amqp" not in said
    assert sdk.SEEN == ["listed"]


async def test_one_that_may_be_none(make, sdk):
    box = make().container
    wrong, right = labelled(sdk, "ordres"), labelled(sdk, "orders")
    assert await box.call(needing(wrong | None)) is None
    assert await box.resolve(wrong | None) is None
    assert (await box.call(needing(right | None))).url == "amqp://orders"
    assert (await box.resolve(right | None)).url == "amqp://orders"


async def test_a_default_of_a_parameter_hides_no_wrong_name(make, sdk):
    def factory(it="mine") -> Any:
        return it

    factory.__annotations__["it"] = labelled(sdk, "ordres")
    with pytest.raises(Missing, match="ordres"):
        await make().container.call(factory)


async def test_what_is_registered_under_the_name_goes_first(make, sdk):
    own = '@provide\ndef mine() -> called("orders"): return Connection("mine")\n'
    box = make(MANY + own).container
    assert (await box.get(sdk.Connection, "orders")).url == "mine"
    assert "listed" not in sdk.SEEN


@pytest.mark.parametrize(
    "listing",
    [
        "@each(Connection)\nasync def many(rabbits: Property[list[Named]], tracer: Tracer): return rabbits",
        "@each(Connection)\ndef many(rabbits: Property[list[Named]]): return {r.name: r for r in rabbits}",
        "@each(Connection)\ndef many(rabbits: Property[list[Named]]): return (r for r in rabbits)",
    ],
    ids=["async list", "dict", "generated"],
)
async def test_a_list_whose_settings_have_a_name(make, sdk, listing):
    source = f"""
from rabbit_plug import RabbitConfig
class Named(RabbitConfig):
    name: str
key("rabbits", list[Named], [{{"name": "orders", "url": "amqp://example.com"}}])
@provide
def tracer() -> Tracer: return Tracer()
{listing}
"""
    box = make(source).container
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://example.com"


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ("[RabbitConfig()]", "number 0 of what .* gives has no name"),
        ("[dict(name='a'), dict(name='a')]", "gives two that are called 'a'"),
        ("None", "gives settings by name, or a list .* not NoneType"),
        ("'orders'", "gives settings by name, or a list .* not str"),
    ],
)
async def test_what_is_no_settings_by_name(make, sdk, given, said):
    source = f"""
from rabbit_plug import RabbitConfig
@each(Connection)
def many(): return {given}
"""
    with pytest.raises(Miswired, match=said):
        await make(source).container.get(sdk.Connection, "a")


# -- how the settings find their parameter ----------------------------------------------


def module(parameters: str) -> str:
    return f"""
from typing import Protocol
class Plug(KubedModule): ...
class Base(Config):
    url: str = "base"
class RabbitConfig(Base): ...
class Spans(Protocol):
    def span(self): ...
config("base")(Base)
config("rabbitmq")(RabbitConfig)
@provide
def spans() -> Spans: return "spans"
@provide
def tracer() -> Tracer: return Tracer()
@provide
def connection({parameters}) -> Connection:
    return Connection(rabbitmq.url, **{{k: v for k, v in locals().items() if k != "rabbitmq"}})
"""


@pytest.mark.parametrize(
    "parameters",
    [
        "tracer: Tracer, rabbitmq: Property[RabbitConfig]",
        "spans: Spans, rabbitmq: Property[Base]",
        "base: Property[Base], rabbitmq: Property[RabbitConfig]",
        "rabbitmq: Property[RabbitConfig | None], size: int = 3",
        "rabbitmq: Annotated[Property[RabbitConfig], Label('rabbitmq')]",
    ],
)
async def test_by_its_type_and_the_nearest_wins(make, sdk, parameters):
    box = make(rabbit=module(parameters)).container
    made = await box.get(sdk.Connection, "orders")
    assert made.url == "amqp://orders"
    assert all(value is not None for value in made.more.values())


@pytest.mark.parametrize(
    ("parameters", "said"),
    [
        ("rabbitmq: Property[RabbitConfig], base: Property[RabbitConfig]",
         "'rabbitmq' and 'base' could each get the settings of 'orders'"),
        ("rabbitmq: Tracer", "none is for the settings of 'orders'"),
    ],
)  # fmt: skip
async def test_when_two_fit_or_none(make, sdk, parameters, said):
    box = make(rabbit=module(parameters)).container
    with pytest.raises(Miswired) as failed:
        await box.get(sdk.Connection, "orders")
    assert said in str(failed.value)
    assert "rabbit_plug.connection (" in str(failed.value)
    assert "which are RabbitConfig" in str(failed.value)
    assert "amqp" not in str(failed.value)


# -- who makes them -----------------------------------------------------------------------


async def test_the_apps_own_way_makes_them(make, sdk):
    own = """
@provide
def connection(rabbitmq: Property[RabbitConfig]) -> Connection:
    return Connection(f"mine {rabbitmq.url}")
"""
    box = make(MANY + own).container
    assert (await box.get(sdk.Connection, "orders")).url == "mine amqp://orders"


@pytest.mark.parametrize(
    "default",
    [
        "def connection(one: called('orders')) -> Connection: return one",
        "def connection() -> Connection: return Connection('mine')",
    ],
    ids=["one of them", "another"],
)
async def test_an_app_can_say_what_the_type_alone_is(make, sdk, default):
    box = make(MANY + f"@provide\n{default}").container
    alone = await box.get(sdk.Connection)
    orders = await box.get(sdk.Connection, "orders")
    assert orders.url == "amqp://orders"
    assert (alone is orders) == ("one" in default)


async def test_a_class_of_the_apps_own(make, written):
    app = make("""
class TenantConfig(Config):
    url: str = "x"
@provide
class Tenant:
    def __init__(self, settings: TenantConfig, container: Container):
        self.settings = settings
key("tenants", dict[str, TenantConfig], {"a": {"url": "its"}})
@each(Tenant)
def tenants(tenants: Property[dict[str, TenantConfig]]): return tenants
""")
    import acme.main

    assert (await app.container.get(acme.main.Tenant, "a")).settings.url == "its"


async def test_a_class_that_nothing_registers(make):
    app = make("""
class TenantConfig(Config): url: str = "x"
config("tenant")(TenantConfig)
class Tenant:
    def __init__(self, tenant: Property[TenantConfig]): self.url = tenant.url
@each(Tenant)
def tenants(): return {"a": TenantConfig(url="its")}
""")
    import acme.main

    assert (await app.container.get(acme.main.Tenant, "a")).url == "its"
    assert (await app.container.get(acme.main.Tenant)).url == "x"


async def test_nothing_that_makes_them(make, written, sdk):
    plug = written.load("rabbit_plug", HEAD + RABBIT)
    written.load("acme.main", HEAD + MANY)
    app = App("acme", file="acme.main", autoload=False)
    with pytest.raises(Missing) as failed:
        await app.container.get(sdk.Connection, "orders")
    said = str(failed.value)
    assert "nothing makes a Connection out of what acme.main.rabbits" in said
    assert "rabbit_plug.connection (" in said and "isn't loaded" in said
    app.load(plug.Plug)
    assert (await app.container.get(sdk.Connection, "orders")).url == "amqp://orders"


async def test_the_pattern_was_removed(make, sdk):
    box = make("remove(Connection)" + MANY).container
    with pytest.raises(Missing, match=r"the app removed it, in acme.main"):
        await box.get(sdk.Connection, "orders")


async def test_the_pattern_was_moved(make, sdk):
    box = make('move(Connection, None, "main")' + MANY).container
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://orders"
    main = await box.get(sdk.Connection, "main")
    assert main.url == "amqp://localhost" and await box.get(sdk.Connection) is main


# -- what is around it, and how long it lives --------------------------------------------


async def test_what_wraps_the_type_goes_around_each(make, sdk):
    wrapped = """
@wrap
def traced(connection: Connection) -> Connection:
    return Connection(f"traced {connection.url}")
@wrap
def orders(connection: called("orders")) -> called("orders"):
    return Connection(f"own {connection.url}")
"""
    box = make(MANY + wrapped).container
    orders = await box.get(sdk.Connection, "orders")
    assert orders.url == "own traced amqp://orders"
    assert (await box.get(sdk.Connection, "logs")).url == "traced amqp://logs"
    assert await box.get(sdk.Connection, "orders") is orders
    assert sdk.SEEN.count("open amqp://orders") == 1


async def test_as_long_as_the_one_without_a_label(make, sdk):
    transient = RABBIT.replace("@provide", "@provide(lifetime=TRANSIENT)")
    box = make(rabbit=transient).container
    async with box.in_call():
        one = await box.get(sdk.Connection, "orders")
        assert await box.get(sdk.Connection, "orders") is one
    assert sdk.SEEN[-1] == "close amqp://orders"
    async with box.in_call():
        assert await box.get(sdk.Connection, "orders") is not one
    assert sdk.SEEN.count("listed") == 1


async def test_one_for_each_session_and_name(make, sdk):
    source = MANY + "\nclass User: ...\n"
    rabbit = RABBIT.replace("@provide", "@provide(lifetime=SESSION, by=Tracer)")
    box = make(source, rabbit).container
    user = ["ann"]
    box.register(sdk.Tracer, Recipe(lambda: user[0], "transient"))
    ann = await box.get(sdk.Connection, "orders")
    assert await box.get(sdk.Connection, "orders") is ann
    assert await box.get(sdk.Connection, "logs") is not ann
    user[0] = "bob"
    assert await box.get(sdk.Connection, "orders") is not ann
    await box.end_session("ann")
    assert sdk.SEEN[-2:] == ["close amqp://logs", "close amqp://orders"]


async def test_a_list_that_needs_one_of_them_is_a_loop(make, sdk):
    source = """
@each(Connection)
def many(orders: called("orders")): return {}
"""
    with pytest.raises(Miswired) as failed:
        await make(source).container.get(sdk.Connection, "orders")
    one = "Connection labelled 'orders'"
    assert str(failed.value) == f"{one} -> @each many -> {one} is a cycle"


async def test_it_is_made_again_after_the_container_was_closed(make, sdk):
    box = make().container
    first = await box.get(sdk.Connection, "orders")
    await box.aclose()
    assert await box.get(sdk.Connection, "orders") is not first
    assert sdk.SEEN.count("listed") == 2


async def test_one_that_fails_is_tried_again(make, sdk):
    failing = RABBIT.replace(
        "    made = Conn",
        '    if SEEN.append("try") or SEEN.count("try") < 2: raise OSError("down")\n'
        "    made = Conn",
    )
    box = make(rabbit=failing).container
    with pytest.raises(OSError, match="down") as failed:
        await box.get(sdk.Connection, "orders")
    assert failed.value.__notes__ == ["While building Connection labelled 'orders'"]
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://orders"


async def test_it_needs_the_loop(make, sdk):
    with pytest.raises(Missing, match="needs the event loop"):
        make().container.build_now(needing(labelled(sdk, "orders")))


# -- the type alone ----------------------------------------------------------------------


async def test_the_type_alone_when_its_key_is_gone(make, sdk):
    box = make('remove(Property, "rabbitmq")' + MANY).container
    with pytest.raises(Missing) as failed:
        await box.get(sdk.Connection)
    said = str(failed.value)
    assert "the app removed it, in acme.main" in said
    assert "@each(Connection, default=...)" in said


@pytest.mark.parametrize("gone", ["", 'remove(Property, "rabbitmq")'])
@pytest.mark.parametrize("how", ["decorator", "container"])
async def test_the_default_is_one_of_them(make, sdk, how, gone):
    source = gone + MANY
    if how == "decorator":
        source = source.replace(
            "@each(Connection)", '@each(Connection, default="logs")'
        )
    box = make(source).container
    if how == "container":
        box.set_default(sdk.Connection, "logs")
    alone = await box.get(sdk.Connection)
    assert alone is await box.get(sdk.Connection, "logs")
    assert alone.url == "amqp://logs"
    assert "open amqp://localhost" not in sdk.SEEN


async def test_a_modules_default_is_below_the_apps_own(make, sdk):
    plug = MANY.replace("@each(Connection)", '@each(Connection, default="logs")')
    rabbit = RABBIT + plug.replace("from rabbit_plug import RabbitConfig", "")
    assert (await make("", rabbit).container.get(sdk.Connection)).url == "amqp://logs"


async def test_the_app_goes_before_a_modules_default(make, sdk):
    plug = MANY.replace("@each(Connection)", '@each(Connection, default="logs")')
    rabbit = RABBIT + plug.replace("from rabbit_plug import RabbitConfig", "")
    own = "@provide\ndef mine() -> Connection: return Connection('mine')"
    box = make(own, rabbit).container
    assert (await box.get(sdk.Connection)).url == "mine"
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://orders"


async def test_two_defaults_of_one_layer(make, sdk):
    source = (
        MANY.replace("@each(Connection)", '@each(Connection, default="logs")')
        + '@each(Connection, default="a")\ndef more(): return {}'
    )
    with pytest.raises(Missing, match="Connection has more than one default: 'logs'"):
        await make(source).container.get(sdk.Connection)


# -- more than one of them ---------------------------------------------------------------


MORE = """
class Plug(KubedModule): ...
@each(Connection)
def theirs():
    from rabbit_plug import RabbitConfig
    SEEN.append("theirs")
    return {n: RabbitConfig(url=f"theirs {n}") for n in ("orders", "spare")}
"""


async def test_the_apps_names_go_before_a_modules(make, sdk):
    box = make(more_plug=MORE).container
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://orders"
    assert "theirs" not in sdk.SEEN  # nothing asked for it
    assert (await box.get(sdk.Connection, "spare")).url == "theirs spare"
    names = ["orders", "spare", "logs", "rest"]
    assert await box.all_names(sdk.Connection) == names


async def test_two_modules_with_one_name(make, sdk):
    other = MORE.replace('"spare"', '"other"')
    box = make("", more_plug=MORE, other_plug=other).container
    assert (await box.get(sdk.Connection, "spare")).url == "theirs spare"
    with pytest.raises(Missing, match="more than one has Connection labelled 'orders'"):
        await box.get(sdk.Connection, "orders")


async def test_what_comes_late_leaves_what_is_built(make, written, sdk):
    app = make()
    orders = await app.container.get(sdk.Connection, "orders")
    app.load(written.load("more_plug", HEAD + MORE).Plug)
    assert await app.container.get(sdk.Connection, "orders") is orders
    assert (await app.container.get(sdk.Connection, "spare")).url == "theirs spare"


# -- listing -----------------------------------------------------------------------------


async def test_listing_reads_nothing_unless_it_is_asked_to(make, sdk):
    box = make(MANY + '@provide\ndef a() -> called("a"): ...').container
    assert box.names(sdk.Connection) == ["a"]
    assert sdk.SEEN == [] and box.built == {}
    assert await box.all_names(sdk.Connection) == ["a", "orders", "logs", "rest"]
    assert await box.all_names(Property) == box.names(Property)
    assert sdk.SEEN == ["listed"]


# -- removed and moved -------------------------------------------------------------------


THEIRS = {"more_plug": MORE}


async def test_a_modules_name_is_removed(make, sdk):
    box = make('remove(Connection, "spare")', **THEIRS).container
    with pytest.raises(Missing, match=r"'spare': the app removed it, in acme.main"):
        await box.get(sdk.Connection, "spare")
    assert await box.all_names(sdk.Connection) == ["orders"]
    assert await box.call(needing(labelled(sdk, "spare") | None)) is None


async def test_the_apps_own_takes_the_place_of_a_removed_one(make, sdk):
    box = make('remove(Connection, "orders")' + MANY, **THEIRS).container
    assert (await box.get(sdk.Connection, "orders")).url == "amqp://orders"


@pytest.mark.parametrize("first", ["spare", "main"])
async def test_a_modules_name_is_moved(make, sdk, first):
    box = make('move(Connection, "spare", "main")', **THEIRS).container
    made = await box.get(sdk.Connection, first)
    assert made.url == "theirs spare"
    assert await box.get(sdk.Connection, "main") is made
    assert await box.get(sdk.Connection, "spare") is made
    assert await box.all_names(sdk.Connection) == ["orders", "main"]


async def test_a_moved_name_is_found_past_an_each_of_the_apps(make, sdk):
    box = make('move(Connection, "spare", "main")' + MANY, **THEIRS).container
    made = await box.get(sdk.Connection, "spare")  # it isn't among the app's
    assert made is await box.get(sdk.Connection, "main")
    assert await box.call(needing(labelled(sdk, "spare") | None)) is made


async def test_what_is_moved_replaces_what_has_the_name(make, sdk):
    box = make('move(Connection, "spare", "orders")', **THEIRS).container
    assert (await box.get(sdk.Connection, "orders")).url == "theirs spare"


async def test_a_wrong_name_after_a_move(make, sdk):
    box = make('move(Connection, "nope", "main")', **THEIRS).container
    for name in ("nope", "main"):
        with pytest.raises(Missing, match="the labels are 'orders', 'spare'"):
            await box.get(sdk.Connection, name)


async def test_done_to_the_container_and_too_late(make, sdk):
    box = make().container
    box.move(sdk.Connection, "logs", "log")
    log = await box.get(sdk.Connection, "logs")
    assert await box.get(sdk.Connection, "log") is log
    for change in (
        lambda: box.remove(sdk.Connection, "log"),
        lambda: box.move(sdk.Connection, "log", "x"),
        lambda: box.move(sdk.Connection, "orders", "log"),
        lambda: box.register(labelled(sdk, "log"), Recipe(object, "singleton")),
    ):
        with pytest.raises(TooLate):
            change()
    assert await box.get(sdk.Connection, "log") is log
    box.remove(sdk.Connection, "orders")
    with pytest.raises(Missing, match="the app removed it"):
        await box.get(sdk.Connection, "orders")


@pytest.mark.parametrize("change", ['remove(C, "spare")', 'move(C, "spare", "x")'])
async def test_a_module_that_changes_it_too_late(make, written, sdk, caplog, change):
    change = change.replace("C,", "Connection,")
    app = make(**THEIRS)
    spare = await app.container.get(sdk.Connection, "spare")
    plug = f"class Plug(KubedModule): ...\n{change}"
    app.load(written.load("late_plug", HEAD + plug).Plug)
    assert await app.container.get(sdk.Connection, "spare") is spare
    assert "Connection labelled 'spare' goes on" in caplog.text


@pytest.mark.parametrize("change", ['remove(C, "spare")', 'move(C, "spare", "x")'])
async def test_an_apps_module_that_changes_it_too_late(make, written, sdk, change):
    app = make(**THEIRS)
    await app.container.get(sdk.Connection, "spare")
    written.load("acme.late", HEAD + change.replace("C,", "Connection,"))
    with pytest.raises(TooLate, match="'spare' is built already"):
        await app.container.get(sdk.Connection, "spare")


async def test_a_module_that_loads_while_a_wrapped_one_is_built(make, written, sdk):
    rabbit = (
        RABBIT.replace("@provide\ndef", "@provide\nasync def")
        .replace("Iterator[C", "AsyncIterator[C")
        .replace(
            "    made = C", "    await __import__('asyncio').sleep(0.05)\n    made = C"
        )
    )
    wrapped = """
@wrap
def traced(connection: Connection) -> Connection:
    return Connection(f"traced {connection.url}")
"""
    app = make(MANY + wrapped, rabbit)
    first = asyncio.create_task(app.container.get(sdk.Connection, "orders"))
    await asyncio.sleep(0.02)
    app.load(written.load("more_plug", HEAD + "class Plug(KubedModule): ...").Plug)
    second = await app.container.get(sdk.Connection, "orders")
    assert await first is second
    assert sdk.SEEN.count("open amqp://orders") == 1


async def test_a_module_that_failed_to_load_leaves_no_names(make, written, sdk):
    app = make("")
    broken = MORE.replace(
        "class Plug(KubedModule): ...",
        "class Plug(KubedModule):\n    def on_load(self):\n"
        "        self.container.names(Connection)\n"
        "        self.container.knows(called('spare'))\n        raise OSError",
    )
    with pytest.raises(OSError):
        app.load(written.load("broken_plug", HEAD + broken).Plug)
    app.load(written.load("fine_plug", HEAD + "class Plug(KubedModule): ...").Plug)
    assert await app.container.all_names(sdk.Connection) == []


async def test_a_pattern_with_a_trait_that_has_needs(make, sdk):
    app = make("""
from kubed.core import Host, traits, trait_of
class Sized:
    def __init__(self, of: Host[object], tracer: Tracer): self.tracer = tracer
    def size(self): return type(self.tracer).__name__
@provide
def tracer() -> Tracer: return Tracer()
@provide
@traits(Sized)
class Tenant:
    def __init__(self, url: str): self.url = url
@each(Tenant)
def tenants(): return {"a": "its"}
""")
    import acme.main

    tenant = await app.container.get(acme.main.Tenant, "a")
    assert (tenant.url, tenant.size()) == ("its", "Tracer")


async def test_two_containers_have_their_own(make, sdk):
    app = make()
    other = App("acme", file="acme.main", autoload=False)
    for plug in app.modules.loaded:
        other.load(plug)
    ours, theirs = [
        await box.get(sdk.Connection, "orders")
        for box in (app.container, other.container)
    ]
    assert ours is not theirs


async def test_an_override_stands_for_one(make, sdk):
    box = make().container
    box.overrides[labelled(sdk, "orders")] = "fake"
    assert await box.get(sdk.Connection, "orders") == "fake"
    assert sdk.SEEN == []


# -- how it is written -------------------------------------------------------------------


def test_what_it_is_put_on():
    with pytest.raises(TypeError, match="takes a type that is made"):
        each("Connection")
    with pytest.raises(TypeError, match="takes a type that is made"):
        each(Annotated[int, Label("a")])
    with pytest.raises(TypeError, match="takes a type that is made"):
        each(Property)
    with pytest.raises(TypeError, match="is defined inside a function"):

        @each(int)
        def inside(): ...

    with pytest.raises(TypeError, match="takes a function"):
        each(int)(Container)
