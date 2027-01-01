"""A trait gives its methods to a class, which extends nothing for it."""

from __future__ import annotations

import copy
import pickle

import pytest
from app_ends import once

from kubed.core import App, Command, KubedError, trait_of
from kubed.core.errors import Miswired

pytestmark = pytest.mark.unit

TRAITS = """
from __future__ import annotations
import abc
from dataclasses import dataclass
from typing import Annotated, Protocol
from kubed.config import Field
from kubed.core import Host, Stopping, command, commands, hook, provide, trait_of, traits
NAME = Annotated[str, Field(arg="name")]
SEEN = []

class Tenant:
    def __init__(self, name: Annotated[str, Field(arg="--tenant")] = "main"): self.path = name

class Resource(Protocol):
    kind: str
    scope: Tenant

@dataclass
class Readable:
    of: Host[Resource]
    @command
    def list(self): return f"{self.of.scope.path}/{self.of.kind}"
    @command("get", "show")
    async def get(self, name: NAME): return f"{self.of.scope.path}/{self.of.kind}/{name}"

@dataclass
class Deletable:
    of: Host[Resource]
    @command
    def delete(self, name: NAME, force: Annotated[bool, Field(arg="--force")] = False):
        return f"deleted {name}" + "!" * force

class Clock:
    def __init__(self): SEEN.append("clock")
    def now(self): return "noon"

class Audited:
    def __init__(self, of: Host[Resource], clock: Clock, by: Annotated[str, Field(arg="--by")] = "me"):
        self.of, self.clock, self.by, self.times = of, clock, by, 0
    @command
    def audit(self):
        self.times += 1
        return f"{self.of.list()} at {self.clock.now()} by {self.by}, {self.times}"
"""
SERVICE = """
@commands
@traits(Readable, Deletable)
@dataclass
class Service:
    scope: Tenant
    kind = "service"
    @command
    def stop(self): return self.list() + " stopped"

@commands
@traits(Readable, Deletable, Audited)
@dataclass
class Report:
    scope: Tenant
    kind = "report"
    delete = None
    @command
    async def get(self, name: NAME): return await trait_of(self, Readable).get(name) + "?full"
    @command
    def twice(self): return self.audit() + "; " + self.audit()
"""


@pytest.fixture
def make(written):
    def make(source, name="acme"):
        module = written.load(f"{name}.main", TRAITS + source)
        return App("acme", file=f"{name}.main"), module

    return make


@pytest.mark.parametrize(
    ("line", "printed"),
    [
        ("service list", "main/service"),
        ("service get web --tenant t1", "t1/service/web"),
        ("service show web", "main/service/web"),
        ("service delete web --force", "deleted web!"),
        ("service stop", "main/service stopped"),  # its own calls what a trait gave it
        ("report get web", "main/report/web?full"),  # its own goes first, and uses both
        ("report audit --by you", "main/report at noon by you, 1"),
        ("report --by you audit", "main/report at noon by you, 1"),
        ("report twice", "main/report at noon by me, 1; main/report at noon by me, 2"),
    ],
)
def test_a_class_has_what_its_traits_offer(make, capsys, line, printed):
    app, _ = make(SERVICE)
    assert app.run(*line.split()) == 0
    assert capsys.readouterr().out == printed + "\n"


def test_what_is_taken_away_is_no_command(make):
    app, module = make(SERVICE)
    names = app.container.names(Command)
    assert "service delete" in names
    assert "report delete" not in names
    assert module.Report.delete is None


def test_what_a_trait_needs_is_not_built_for_a_class_without_it(make, capsys):
    app, module = make(SERVICE)
    app.run("service", "list")
    assert module.SEEN == []
    app, module = make(SERVICE)
    app.run("report", "audit")
    assert module.SEEN == ["clock"]


async def test_a_class_that_is_no_command_can_have_traits(make):
    app, module = make("""
class Fixed:
    path = "fixed"
class Aged:
    def __init__(self, of: Host[object], clock: Clock): self.clock = clock
    def age(self): return self.clock.now()
@traits(Readable, Aged)
class Thing:
    kind = "thing"
    def __init__(self, scope: Fixed): self.scope = scope
""")
    thing = await app.container.get(module.Thing)
    assert await app.container.get(module.Thing) is thing  # shared, as any plain class
    assert (thing.list(), await thing.get("a"), thing.age()) == (
        "fixed/thing",
        "fixed/thing/a",
        "noon",
    )
    assert app.container.build_now(module.Thing).age() == "noon"
    await app.container.aclose()


def test_a_trait_belongs_to_one_object(make):
    _, module = make(SERVICE)
    one = module.Service(module.Tenant("one"))
    assert module.trait_of(one, module.Readable) is module.trait_of(
        one, module.Readable
    )
    assert one == module.Service(
        one.scope
    )  # the class is as it was: equal by its fields
    other = copy.copy(one)
    other.scope = module.Tenant("other")
    assert (one.list(), other.list()) == ("one/service", "other/service")
    assert copy.deepcopy(other).list() == "other/service"


def test_what_the_class_writes_then_its_traits_then_what_it_inherits(make):
    _, module = make("""
class Base(abc.ABC):
    scope, kind = Tenant("t"), "base"
    @abc.abstractmethod
    def list(self): ...
    def delete(self, name): return "inherited"
@traits(Readable, Deletable)
class Thing(Base): ...
class Below(Thing):
    def list(self): return "below " + super().list()
""")
    assert module.Thing().list() == "t/base"  # it is what the abstract one asked for
    assert module.Thing().delete("a") == "deleted a"
    assert module.Below().list() == "below t/base"


def test_two_that_offer_the_same_are_refused(make):
    both = """
@dataclass
class Listed:
    of: Host[Resource]
    def list(self): ...
@traits(Readable, Listed)
class Thing:{}
"""
    with pytest.raises(TypeError, match="Readable and Listed both offer 'list' to"):
        make(both.format(" ..."))
    make(both.format("\n    def list(self): ..."), "decided")
    make(
        """
class More(Readable):
    def count(self): ...
@traits(Readable, More)
class Thing: ...
""",
        "inherited",
    )  # the same method, by two ways


def test_what_is_no_trait_is_refused(make):
    with pytest.raises(TypeError, match="Clock is no trait"):
        make("@traits(Clock)\nclass Thing: ...")
    with pytest.raises(TypeError, match="@traits is for a class"):
        make("@traits(Readable)\ndef thing(): ...", "function")


async def test_a_trait_says_what_its_host_lacks(make):
    _, module = make("""
@commands
@traits(Readable)
class Thing:
    kind = "thing"
    @property
    def scope(self): raise RuntimeError("asked")
@commands
@traits(Readable)
class Bare: ...
""")
    with pytest.raises(Miswired, match="Bare has no kind and no scope, which Readable"):
        module.Bare().list()
    with pytest.raises(RuntimeError, match="asked"):
        module.Thing().list()  # there, though it fails: finding out calls nothing
    module.trait_of(module.Thing(), module.Readable)


def test_a_trait_of_another_package_asks_for_its_own(written, make, capsys):
    written.write(
        "lib",
        """
from __future__ import annotations
from kubed.core import Host, command
class Store:
    def path(self): return "store"
class Stored:
    def __init__(self, of: Host[object], store: Store): self.store = store
    @command
    def where(self): return self.store.path()
""",
    )
    app, _ = make("""
from lib import Stored
@commands
@traits(Stored)
class Thing: ...
""")
    assert app.run("thing", "where") == 0
    assert capsys.readouterr().out == "store\n"


def test_a_hook_of_a_trait_is_one_of_the_class(make, capsys):
    app, _ = make("""
class Flushed:
    def __init__(self, of: Host[object]): ...
    @hook(Stopping)
    def flush(self): print("flushed")
@commands
@traits(Flushed)
class Thing:
    @command
    def go(self): return "gone"
""")
    once(app, "thing", "go")
    assert capsys.readouterr().out == "gone\nflushed\n"


LOGS = """
from __future__ import annotations
from typing import Annotated
from kubed.config import Field
from kubed.core import Host, KubedModule, command
class Plug(KubedModule): ...
class Lines:
    def of(self, kind, name): return f"{kind} {name}: ready"
@command("service logs")
class Logs:
    def __init__(self, of: Host[object], lines: Lines): self.of, self.lines = of, lines
    def __call__(self, name: Annotated[str, Field(arg="name")]):
        return self.lines.of(self.of.kind, name)
"""


def test_a_module_gives_a_trait_to_a_class_of_the_app(written, make, capsys):
    app, _ = make(SERVICE)
    app.load(written.load("logs_plug", LOGS).Plug)
    app.run("service", "list")
    assert app.run("service", "logs", "web") == 0
    assert capsys.readouterr().out == "main/service\nservice web: ready\n"


DISHES = """
class Dish(Protocol):
    noodles: str

@dataclass
class Pasta:
    of: Host[Dish]
    cooked = False
    def cook_noodles(self): self.cooked = True; SEEN.append(self.of.noodles)

@traits(Pasta)
class Lasagna:
    noodles = "sheets"
    def eat(self): return "eaten"

@traits(Pasta)
class Soup(abc.ABC):
    @abc.abstractmethod
    def eat(self): ...

@provide
class Ramen(Soup):
    noodles = "wheat"
    def eat(self): return "slurped"

class Salad:
    def eat(self): return "crunched"
"""


async def test_what_works_on_a_trait_gets_everything_that_has_it(written, make):
    app, module = make(DISHES)
    plug = written.load(
        "penne_plug",
        """
        from acme.main import Pasta
        from kubed.core import KubedModule, traits
        class Plug(KubedModule): ...
        @traits(Pasta)
        class Penne:
            noodles = "tubes"
        """,
    )
    assert len(await app.container.having(module.Pasta)) == 2  # it isn't loaded yet
    app.load(plug.Plug)
    box = app.container
    for pasta in await box.having(module.Pasta):
        pasta.cook_noodles()
    assert module.SEEN == ["tubes", "wheat", "sheets"]  # a module's come first
    lasagna = await box.get(module.Lasagna)
    assert lasagna.eat() == "eaten"
    assert trait_of(lasagna, module.Pasta).cooked  # it is the one that was worked on
    assert await box.having(module.Readable) == []
    await box.aclose()


async def test_each_of_several_and_what_stands_for_one(make):
    app, module = make(
        DISHES
        + """
from kubed.core import Label
@provide
def one() -> Annotated[Lasagna, Label("one")]: return Lasagna()
@provide
def two() -> Annotated[Lasagna, Label("two")]: return Lasagna()
"""
    )
    box = app.container
    box.overrides[module.Ramen] = object()  # a stand-in without the trait
    assert [each.of.noodles for each in await box.having(module.Pasta)] == [
        "sheets"
    ] * 2
    await box.aclose()


def test_a_trait_and_its_class_share_what_the_interface_names(make):
    _, module = make("""
class Set(Protocol):
    settings: dict
class Pasta:
    def __init__(self, of: Host[Set]): self.of = of
    def cook_noodles(self): self.of.settings["cooked"] = self.of.settings["minutes"]
@traits(Pasta)
class Lasagna:
    def __init__(self): self.settings = {"minutes": 9}
    def eat(self): return self.settings.get("cooked", "raw")
""")
    lasagna = module.Lasagna()
    assert lasagna.eat() == "raw"
    trait_of(lasagna, module.Pasta).cook_noodles()
    assert lasagna.eat() == 9
    lasagna.settings["minutes"] = 12
    trait_of(lasagna, module.Pasta).cook_noodles()
    assert lasagna.eat() == 12


MORE = """
import functools
from kubed.core import Label
class Plain:
    def __init__(self, of: Host[object]): self.of = of
    def who(self): return type(self.of).__name__
"""


async def names(app, trait):
    return [each.who() for each in await app.container.having(trait)]


async def test_what_counts_as_having_a_trait(make):
    app, module = make(
        MORE
        + """
@traits(Plain)
class Base(abc.ABC):
    @abc.abstractmethod
    def eat(self): ...
class Soup(Base):
    def eat(self): ...
@provide
def soup() -> Base: return Soup()       # so there is one Soup, and not two
class Stew(Base):
    def eat(self): ...
class Fresh(Plain): ...
@traits(Fresh)
class Ravioli: ...
@traits(Plain)
class Outer:
    def __init__(self, of: Host[object]): ...   # a trait itself, and no thing
@traits(Plain)
class Row:
    def __init__(self, name: str): ...  # made by hand
@commands
@traits(Plain)
class Paid:
    def __init__(self, card: Annotated[str, Field(arg="--card")]): ...
    @command
    def go(self): ...
@provide(lifetime="transient")
@traits(Plain)
class Plate: ...
@traits(Plain)
class Twice: ...
@provide
def a() -> Annotated[Twice, Label("a")]: return Twice()
@provide
def b() -> Annotated[Twice, Label("b")]: return Twice()
"""
    )
    assert sorted(await names(app, module.Plain)) == [
        "Ravioli",
        "Soup",
        "Stew",
        "Twice",
        "Twice",
    ]
    assert await names(app, module.Fresh) == ["Ravioli"]
    await app.container.aclose()


def test_the_class_decides_what_a_command_is(make, capsys):
    app, _ = make("""
class Shown:
    def __init__(self, of: Host[object]): ...
    @command("get", "show")
    def get(self): return "the trait's"
@commands
@traits(Shown)
class One:
    @command("show")
    def display(self): return "its own"
@commands
@traits(Shown)
class Two:
    def get(self): return "written over"
""")
    app.run("one", "show")
    app.run("one", "get")
    app.run("two", "show")
    assert capsys.readouterr().out == "its own\nthe trait's\nwritten over\n"
    with pytest.raises(TypeError, match="Shown and Other both have a command 'show'"):
        make(
            """
class Shown:
    def __init__(self, of: Host[object]): ...
    @command
    def show(self): ...
class Other:
    def __init__(self, of: Host[object]): ...
    @command("show")
    def view(self): ...
@commands
@traits(Shown, Other)
class One: ...
""",
            "both",
        )


async def test_a_trait_keeps_what_it_has_from_the_start(make):
    app, module = make("""
class Tagged:
    def __init__(self, of: Host[object], clock: Clock, start: int = 0):
        self.tags, self.clock = [], clock
    def tag(self, text): self.tags.append((text, self.clock.now()))
class Counted(Tagged):
    def count(self): return len(self.tags)
@traits(Tagged, Counted)
class Thing:
    def __init__(self): self.tag("made")
""")
    thing = await app.container.get(module.Thing)
    thing.tag("more")
    assert thing.count() == 2  # Counted is the one Tagged that there is
    assert trait_of(thing, module.Tagged).tags[0] == ("made", "noon")
    assert pickle.loads(pickle.dumps(thing)).count() == 2
    with pytest.raises(Miswired, match=r"Counted needs clock, .* made by other code"):
        module.Thing()


def test_every_kind_of_method_is_handed_on(make, capsys):
    app, _ = make(
        MORE
        + """
class Kinds:
    def __init__(self, of: Host[object]): ...
    @command
    @functools.cache
    def cached(self): return "cached"
    @command
    @staticmethod
    def static(name: NAME): return name
    @classmethod
    @command
    def made(cls): return cls.__name__
@commands
@traits(Kinds)
class Thing: ...
"""
    )
    for line in ("cached", "static x", "made"):
        app.run("thing", *line.split())
    assert capsys.readouterr().out.split() == ["cached", "x", "Kinds"]


@pytest.mark.parametrize(
    ("source", "why"),
    [
        ("@traits(Readable)\nclass A: __slots__ = ()", "A .* has __slots__"),
        (
            "class Opened:\n    def __init__(self, of: Host[object]): ...\n"
            "    async def __aenter__(self): ...\n@traits(Opened)\nclass A: ...",
            "Opened .* nothing opens or closes one",
        ),
    ],
)
def test_what_would_fail_later_is_refused(make, source, why):
    with pytest.raises(TypeError, match=why):
        make(source)


def test_an_interface_can_be_generic_or_quoted(make):
    _, module = make("""
from typing import TypeVar
T = TypeVar("T", covariant=True)
class Has(Protocol[T]):
    item: T
class Reads:
    def __init__(self, of: Host["Has[int]"]): self.of = of
    def read(self): return self.of.item
@traits(Reads)
class Good: item = 1
@traits(Reads)
class Bad: ...
""")
    assert module.Good().read() == 1
    with pytest.raises(Miswired, match="Bad has no item, which Reads needs"):
        module.Bad().read()
    with pytest.raises(TypeError, match="Clock has no trait Reads"):
        trait_of(module.Clock(), module.Reads)


@pytest.mark.parametrize(
    ("label", "why"),
    [("logs", "doesn't say whose"), ("servce logs", "'servce' are no class's")],
)
async def test_a_modules_trait_has_to_say_whose_it_is(written, make, label, why):
    app, _ = make(SERVICE)
    with pytest.raises((TypeError, KubedError), match=why):
        app.load(written.load("plug", LOGS.replace("service logs", label)).Plug)
        await app.container.get(Command, label)


def test_a_trait_that_is_a_command_can_be_called(written):
    source = LOGS.replace("def __call__", "def read")
    with pytest.raises(TypeError, match="has no __call__"):
        written.load("plug", source)


def test_what_such_a_trait_needs_of_its_host_may_be_defined_below_it(make, capsys):
    app, _ = make("""
@command("thing logs")
class Logs:
    def __init__(self, of: Host[Has]): self.of = of
    def __call__(self): return self.of.kind
class Has(Protocol):
    kind: str
@commands
class Thing:
    kind = "a thing"
    @command
    def go(self): ...
""")
    assert app.run("thing", "logs") == 0
    assert capsys.readouterr().out == "a thing\n"
