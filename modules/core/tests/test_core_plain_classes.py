"""A class that nothing registered is built when that is safe (RULE-32)."""

from __future__ import annotations

import abc
import asyncio
import enum
import subprocess
import sys
import typing
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Protocol

import pytest
from pydantic import BaseModel
from pydantic.dataclasses import dataclass as checked_dataclass

from kubed.core import SESSION, SINGLETON, TRANSIENT, Container, Label, Recipe

pytestmark = pytest.mark.unit

HERE = __name__


class Hub: ...


class Mail:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub


class Desk:
    def __init__(self, mail: Mail, hub: Hub) -> None:
        self.mail, self.hub = mail, hub


class Redis:
    """Stands for a client from elsewhere: it has a plain value."""

    def __init__(self, host: str = "localhost") -> None:
        self.host = host


class Records:
    def __init__(self, redis: Redis, hub: Hub) -> None:
        self.redis = redis


def asking(annotation: Any, *default: Any) -> Any:
    def factory(it) -> Any:
        return [it]

    factory.__annotations__["it"] = annotation
    factory.__defaults__ = default or None
    return factory


async def refused(factory: Any, c: Container | None = None) -> str:
    """What ``factory`` is told, which is the same with an event loop and without."""
    c = c or Container()
    with pytest.raises(TypeError) as now:
        c.build_now(factory)
    with pytest.raises(TypeError) as failed:
        await c.call(factory)
    assert str(failed.value) == str(now.value)
    return str(failed.value)


# -- what is built ---------------------------------------------------------------------


@pytest.mark.parametrize("how", ["call", "build_now"])
async def test_it_is_built_with_all_that_it_needs_and_once(how):
    c = Container()
    (desk,) = (
        c.build_now(asking(Desk)) if how == "build_now" else await c.call(asking(Desk))
    )
    assert type(desk) is Desk and desk.mail.hub is desk.hub
    assert await c.call(asking(Desk)) == [desk] == c.build_now(asking(Desk))


async def test_all_who_ask_at_once_get_one():
    c = Container()
    asked = [c.call(asking(key)) for key in (Desk, Desk, Hub, Mail)]
    (one,), (two,), (hub,), (mail,) = await asyncio.gather(*asked)
    assert one is two and one.hub is hub and one.mail is mail


async def test_one_of_its_needs_can_be_registered():
    c, redis = Container(), Redis("example.com")
    c.provide(Redis, redis)
    (records,) = await c.call(asking(Records))
    assert records.redis is redis


async def test_a_registered_factory_can_need_one():
    c = Container()
    c.register(Records, Recipe(lambda hub: hub, SINGLETON))
    c.recipes[Records].factory.__annotations__["hub"] = Hub
    assert type(await c.resolve(Records)) is Hub


async def test_what_it_opens_is_closed(written):
    module = written.load(
        "acme_app",
        """
        SEEN = []

        class Feed:
            async def __aenter__(self): SEEN.append("opened"); return self
            async def __aexit__(self, *_): SEEN.append("closed")

        def ask(feed: Feed): ...
        """,
    )
    c = Container()
    await c.call(module.ask)
    await c.aclose()
    assert module.SEEN == ["opened", "closed"]


async def test_two_that_need_each_other_are_told_the_loop(written):
    module = written.load(
        "acme_app",
        """
        from __future__ import annotations

        class A:
            def __init__(self, b: B): ...
        class B:
            def __init__(self, a: A): ...

        def ask(a: A): ...
        """,
    )
    with pytest.raises(TypeError, match="A -> B -> A is a cycle"):
        await Container().call(module.ask)


async def test_it_is_a_singleton_so_it_needs_no_shorter_one():
    c = Container()
    c.register(Redis, Recipe(Redis, TRANSIENT))
    with pytest.raises(TypeError, match="Records is a singleton and cannot depend on"):
        await c.call(asking(Records))


class Greets(Protocol):
    def greet(self) -> str: ...


class Greeter(Greets):
    def greet(self) -> str:
        return "hello"


async def test_one_that_fills_a_protocol_has_no_parameters():
    """Python gives it ``*args, **kwargs``, which are not its author's."""
    ((greeter,),) = [await Container().call(asking(Greeter))]
    assert greeter.greet() == "hello"


# -- what kind of class ----------------------------------------------------------------


class Abstract(abc.ABC):
    @abc.abstractmethod
    def do(self) -> None: ...


class Section(BaseModel): ...


@checked_dataclass
class Checked: ...


class Color(enum.Enum):
    RED = 1


class Empty(enum.Enum): ...


class Broken(Exception): ...


class Slug(str): ...


class Number(int): ...


class Table(dict): ...


class Row(typing.TypedDict): ...


class Point(typing.NamedTuple): ...


@pytest.mark.parametrize(
    ("made", "says"),
    [
        (Greets, "Greets is a protocol"),
        (Abstract, "Abstract is abstract"),
        (Section, "Section is a pydantic model"),
        (Checked, "Checked is a pydantic model"),
        (Color, "Color is an enum"),
        (Empty, "Empty is an enum"),
        (Broken, "Broken is an exception"),
        (Slug, "Slug is a plain value"),
        (Number, "Number is a plain value"),
        (Table, "Table is a plain value"),
        (Row, "Row is a plain value"),
        (Point, "Point is a plain value"),
    ],
)
async def test_what_is_no_plain_class_is_refused_and_says_why(made, says):
    said = await refused(asking(made))
    assert "needs 'it', which has no registered type and no default" in said
    assert f"{says}. Register what gives it with @provide" in said
    c = Container(app=HERE)
    assert not c.knows(made) and not c.needs_of(asking(made))
    with pytest.raises(LookupError, match=says):
        await c.resolve(made)


@pytest.mark.parametrize(
    "value", [str, int, dict, object, list[int], Any, "Hub | Mail"]
)
async def test_a_builtin_is_refused_as_it_was(value):
    said = await refused(asking(value))
    assert said.endswith("needs 'it', which has no registered type and no default")


# -- a need with a default, or that may be None ----------------------------------------


async def test_a_need_with_a_default_is_left_at_it():
    c = Container()
    assert await c.call(asking(Hub, None)) == [None] == c.build_now(asking(Hub, None))
    assert not c.needs_of(asking(Hub, None)) and not c.built


async def test_a_need_that_may_be_none_builds_nothing():
    c = Container(app=HERE)
    assert await c.call(asking(Hub | None)) == [None]
    assert await c.resolve(Hub | None) is None
    assert not c.needs_of(asking(Hub | None)) and not c.built


async def test_a_label_builds_nothing():
    labelled = Annotated[Hub, Label("cache")]
    with pytest.raises(LookupError, match="Hub labelled 'cache' is not registered"):
        await Container(app=HERE).call(asking(labelled))


# -- its own parameters ----------------------------------------------------------------


class Host:
    def __init__(self, host: str) -> None: ...


class Every:
    def __init__(self, hub: Hub, interval: int = 30) -> None: ...


class Untyped:
    def __init__(self, hub) -> None: ...


class Options:
    def __init__(self, hub: Hub, **options: Any) -> None: ...


class Rest:
    def __init__(self, *rest: Hub) -> None: ...


class Defaulted:
    def __init__(self, hub: Hub = None) -> None: ...  # type: ignore[assignment]


class Maybe:
    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis


class OnHost:
    def __init__(self, hub: Hub, host: Host) -> None: ...


class Labelled:
    def __init__(self, hub: Annotated[Hub, Label("main")]) -> None: ...


class Unreadable:
    def __init__(self, it: Nowhere) -> None: ...  # noqa: F821


@dataclass
class Card:
    name: str
    size: int = 1


@pytest.mark.parametrize(
    ("made", "says"),
    [
        (Host, "nothing fills 'host: str' of Host. Register Host with @provide"),
        (Every, "nothing fills 'interval: int' of Every. Register Every with"),
        (Untyped, "nothing fills 'hub' of Untyped. Register Untyped with"),
        (Options, "nothing fills '**options: Any' of Options. Register Options"),
        (Rest, "nothing fills '*rest: Hub' of Rest. Register Rest with"),
        (Defaulted, "nothing fills 'hub: Hub' of Defaulted. Register Defaulted"),
        (Maybe, "nothing fills 'redis: "),
        (OnHost, "nothing fills 'host: str' of Host. Register Host with"),
        (Labelled, "of Labelled. Register Labelled with @provide"),
        (Card, "nothing fills 'name: str' of Card. Register Card with"),
        (Unreadable, "name 'Nowhere' is not defined"),
    ],
)
async def test_a_parameter_that_nothing_fills_is_named(made, says):
    said = await refused(asking(made))
    assert f"{made.__name__} isn't built by itself: " in said and says in said
    c = Container(app=HERE)
    assert not c.knows(made) and not c.needs_of(asking(made))
    assert not c.built
    with pytest.raises(LookupError) as failed:
        await c.resolve(made)
    assert says in str(failed.value)


async def test_a_parameter_with_a_default_is_no_matter_when_something_fills_it():
    c, redis = Container(), Redis("example.com")
    c.provide(Hub, "hub")
    c.provide(Redis, redis)
    assert type((await c.call(asking(Defaulted)))[0]) is Defaulted
    assert (await c.call(asking(Maybe)))[0].redis is redis


async def test_what_takes_the_rest_is_never_filled():
    def rest(*hubs: Hub, **more: Hub) -> Any:
        return hubs, more

    c = Container()
    assert await c.call(rest) == ((), {}) == c.build_now(rest)
    c.register(Hub, Recipe(Hub, SINGLETON))
    assert await c.call(rest) == ((), {}) and not c.needs_of(rest)


async def test_what_is_registered_later_is_counted():
    c = Container()
    await refused(asking(Records), c)
    c.overrides[Redis] = "fake"
    assert (await c.call(asking(Records)))[0].redis == "fake"


# -- the package -----------------------------------------------------------------------

THING = "class Thing: ...\n"
ASKS = """
    from {} import Thing

    def ask(thing: Thing): return thing

    class Asks:
        def __init__(self, thing: Thing): self.thing = thing
    """


def namespace(written, *names: str) -> None:
    """Takes the ``__init__.py`` of each away, so that distributions can share it."""
    for name in names:
        (written.root / name.replace(".", "/") / "__init__.py").unlink()


@pytest.mark.parametrize(
    ("asker", "thing"),
    [
        ("acme.one.deep.down", "acme.one.things"),
        ("acme.one.asks", "acme.one.deep.down"),
        ("acme.one", "acme.one.things"),
    ],
)
async def test_a_package_is_the_topmost_that_no_namespace_is(written, asker, thing):
    written.write(thing, THING)
    if asker == "acme.one":
        source = ASKS.format(thing).replace("\n    ", "\n")
        (written.root / "acme/one/__init__.py").write_text(source)
    else:
        written.write(asker, ASKS.format(thing))
    namespace(written, "acme")
    module = __import__(asker, fromlist=["ask"])
    c = Container()
    built = await c.call(module.ask)
    assert type(built) is module.Thing
    assert (await c.call(asking_of(module, module.Asks))).thing is built


def asking_of(module: Any, wanted: Any) -> Any:
    """A function of the file ``module`` that asks for ``wanted``."""
    space = module.__dict__ | {"wanted": wanted}
    exec("def ask(it: wanted): return it", space)
    return space["ask"]


async def test_two_packages_of_one_namespace_are_two(written):
    written.write("acme.one.things", THING)
    written.write("acme.two.asks", ASKS.format("acme.one.things"))
    namespace(written, "acme")
    module = __import__("acme.two.asks", fromlist=["ask"])
    for asker in (module.ask, asking_of(module, module.Asks)):
        said = await refused(asker)
        assert "Thing is in acme.one, and " in said
        assert " of acme.two asks for it" in said
        assert "Register Thing with @provide" in said
    assert not Container().needs_of(module.ask)


async def test_a_namespace_can_be_in_a_namespace(written):
    written.write("acme.team.one.things", THING)
    written.write("acme.team.two.asks", ASKS.format("acme.team.one.things"))
    namespace(written, "acme", "acme.team")
    module = __import__("acme.team.two.asks", fromlist=["ask"])
    assert "Thing is in acme.team.one" in await refused(module.ask)


async def test_a_package_that_only_starts_alike_is_another(written):
    written.write("acme.things", THING)
    written.write("acme_extra.asks", ASKS.format("acme.things"))
    module = __import__("acme_extra.asks", fromlist=["ask"])
    assert "Thing is in acme, and" in await refused(module.ask)


async def test_who_asks_counts_and_not_who_asked_first(written):
    """The same class, built already, is refused to a package that isn't its own."""
    written.write("acme_one.things", ASKS.format("acme_one.other"))
    written.write("acme_one.other", THING)
    written.write("acme_two", ASKS.format("acme_one.other"))
    one = __import__("acme_one.things", fromlist=["ask"])
    two = __import__("acme_two")
    c = Container()
    built = await c.call(one.ask)
    await refused(two.ask, c)
    c.register(one.Thing, Recipe(one.Thing, SINGLETON))
    assert await c.call(two.ask) is built


async def test_a_package_asks_by_what_it_inherits(written):
    """The signature is the library's, and so is the class that it names."""
    written.write("acme_lib.base", ASKS.format("acme_lib.things"))
    written.write("acme_lib.things", THING)
    mine = written.load(
        "acme_app",
        """
        from acme_lib.base import Asks

        class Mine(Asks): ...
        def ask(mine: Mine): return mine
        """,
    )
    assert type((await Container().call(mine.ask)).thing).__name__ == "Thing"


# -- asked for directly ----------------------------------------------------------------


async def test_the_apps_package_asks_when_nobody_is_named(written):
    written.write("acme_app.things", THING)
    written.write("acme_lib.things", THING)
    mine = __import__("acme_app.things", fromlist=["Thing"]).Thing
    theirs = __import__("acme_lib.things", fromlist=["Thing"]).Thing
    c = Container(app="acme_app")
    assert c.knows(mine) and not c.knows(theirs)
    assert c.lifetime_of(mine) == SINGLETON
    assert type(await c.resolve(mine)) is mine
    assert await c.resolve_outside_call(mine) is await c.resolve(mine)
    with pytest.raises(LookupError) as failed:
        await c.resolve(theirs)
    said = str(failed.value)
    assert "Thing is not registered with this container" in said
    assert "Thing is in acme_lib, and the app, which asks for it, is acme_app" in said


async def test_a_container_that_knows_no_app_refuses_it():
    with pytest.raises(LookupError) as failed:
        await Container().resolve(Hub)
    said = str(failed.value)
    assert "Hub is not registered with this container" in said
    assert "Container(app=...)" in said
    assert not Container().knows(Hub)


async def test_an_asker_can_be_named():
    c = Container()
    hub = await c.resolve(Hub, asker=refused)
    assert type(hub) is Hub and c.knows(Hub, asker=refused)


async def test_main_is_the_apps(written):
    written.write("acme_app.things", THING)
    app = __import__("acme_app.things", fromlist=["Thing"])
    space = {"__name__": "__main__", "Thing": app.Thing}
    exec("class Own: ...\ndef ask(own: Own, thing: Thing): return thing", space)
    c = Container(app="acme_app")
    assert type(await c.call(space["ask"])) is app.Thing
    assert type(await c.resolve(space["Own"])) is space["Own"]
    assert "Thing is in acme_app" in await refused(space["ask"])


# -- one that is registered ------------------------------------------------------------


async def test_what_is_registered_is_never_built_this_way(written):
    module = written.load(
        "acme_app",
        """
        from kubed.core import provide

        class Hub: ...

        @provide
        def hub() -> Hub:
            made = Hub()
            made.registered = True
            return made

        def ask(hub: Hub): return hub
        """,
    )
    assert (await Container().call(module.ask)).registered


@pytest.mark.parametrize("on", ["file", "container"])
async def test_one_that_stands_for_something_else_is_not_built_twice(written, on):
    module = written.load(
        "acme_app",
        f"""
        from kubed.core import provide

        class Store: ...

        {"@provide(symbol=Store)" if on == "file" else ""}
        class Files(Store): ...

        def ask(files: Files): return files
        """,
    )
    c = Container()
    if on == "container":
        c.register(module.Store, Recipe(module.Files, SINGLETON))
    said = await refused(module.ask, c)
    assert "Files is registered as Store. Ask for that" in said


@pytest.mark.parametrize("app", ["acme_app", "acme_other"])
async def test_one_that_is_registered_after_it_was_built_is_too_late(written, app):
    module = written.load("acme_lib", "class Hub: ...\ndef ask(hub: Hub): return hub\n")
    c = Container(app=app)
    await c.call(module.ask)
    written.load(
        "acme_app",
        """
        from acme_lib import Hub
        from kubed.core import provide

        @provide
        def another() -> Hub: return Hub()
        """,
    )
    with pytest.raises(RuntimeError) as failed:
        await c.call(module.ask)
    said = str(failed.value)
    assert "Hub is built already, from acme_lib.Hub" in said
    assert "acme_app.another" in said and "too late" in said


async def test_the_container_refuses_another_once_it_is_built():
    c = Container()
    (hub,) = await c.call(asking(Hub))
    for key in (Hub, Annotated[Hub, Label("second")]):  # the type alone would mean it
        with pytest.raises(RuntimeError, match="Hub is built already"):
            c.register(key, Recipe(lambda: Hub(), SINGLETON))
    with pytest.raises(RuntimeError, match="Hub is built already"):
        c.provide(Hub, "another")
    assert await c.call(asking(Hub)) == [hub]


async def test_registering_it_as_what_it_was_built_as_changes_nothing():
    c = Container()
    (hub,) = await c.call(asking(Hub))
    c.register(Hub, Recipe(Hub, SINGLETON))
    assert await c.resolve(Hub) is hub
    with pytest.raises(RuntimeError, match="Hub is built already"):
        c.register(Hub, Recipe(Hub, TRANSIENT))


async def test_what_a_session_is_kept_by_has_to_be_registered():
    """One that is built by itself would be the same for everyone."""
    c = Container(app=HERE)
    c.register(Desk, Recipe(Desk, SESSION, by=Hub))
    with pytest.raises(LookupError, match="Hub is not registered"):
        await c.resolve(Desk)


async def test_a_group_builds_its_own_with_the_groups_lifetime(written):
    from kubed.core import Group, Implementations

    module = written.load("acme_app", "class Fake: ...\ndef ask(f: Fake): return f\n")
    for lifetime in ("transient", "singleton"):
        c = Container(app="acme_app")
        group = Group("fakes.example.com", lifetime=lifetime)
        with group.add("fake", module.Fake):
            made = Implementations(group, c)
            if lifetime == "singleton":  # as the plain class that it was before
                assert await c.call(module.ask) is await made.load("fake")
            one, two = await made.load("fake"), await made.load("fake")
        assert (one is two) == (lifetime == "singleton")


def test_nothing_is_built_and_pydantic_is_not_loaded_to_look():
    code = (
        "import sys\nfrom kubed.core import Container\n"
        "class Hub: ...\n"
        "def show(name: str, hub: Hub): ...\n"
        "c = Container()\n"
        "assert c.needs_of(show) == {'hub': Hub} and not c.built\n"
        "assert 'pydantic' not in sys.modules\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr


# -- a need that may be None, in a plain class ------------------------------------------


class Tracer(Protocol):
    def trace(self) -> None: ...


class Traced:
    def __init__(self, hub: Hub, tracer: Tracer | None = None) -> None:
        self.hub, self.tracer = hub, tracer


class Dated:
    def __init__(self, hub: Hub, since: datetime | None = None) -> None: ...


@dataclass
class Filter:
    tracer: Tracer | None = None


async def test_it_is_built_with_an_optional_module_and_without():
    """Taking a module away must not break an app that can do without it (RULE-24)."""
    without = await Container().call(asking(Traced))
    assert isinstance(without[0].hub, Hub) and without[0].tracer is None
    c = Container()
    c.provide(Tracer, "a tracer")
    assert (await c.call(asking(Traced)))[0].tracer == "a tracer"


async def test_a_value_that_may_be_left_out_is_no_module():
    assert "nothing fills 'since: " in await refused(asking(Dated))


async def test_one_that_can_do_without_everything_may_be_somebodys_data():
    assert "nothing fills 'tracer: " in await refused(asking(Filter))
