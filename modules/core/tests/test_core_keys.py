"""A top-level key of the config is a thing in the container, by its name."""

from __future__ import annotations

import asyncio
import typing
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, NewType, Protocol

import pytest
from app_ends import again

from kubed.core import App, Config, Container, Label, Property, config, key
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate
from kubed.core.logs.key import OURS
from kubed.core.registry import registry
from kubed.core.registry.keys import fits

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from kubed.core import (
    App, Command, CommandStarting, Config, Container, Field, Host, Label, KubedModule, Modules,
    Property, after, before, command, commands, config, hook, key, move, provide,
    remove, traits, worker, wrap, Run, Workers,
)
SEEN = []
"""
RABBIT = """
class Plug(KubedModule): ...
@config("rabbitmq")
class RabbitConfig(Config):
    url: str = "amqp://localhost"
    size: int = 5
class Connection:
    def __init__(self, url): self.url = url
@provide
def connection(rabbitmq: Property[RabbitConfig]) -> Iterator[Connection]:
    yield Connection(rabbitmq.url)
"""
PAGE = """
key("description", str, "nothing yet", doc="What it is.")
class Page:
    def __init__(self, description: Property[str]): self.description = description
"""


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch):
    """Nor is there the core's own key, so that all the keys are those of the test."""
    others = [each for each in registry.CLASSIFIERS if each is not OURS]
    monkeypatch.setattr(registry, "CLASSIFIERS", others)
    for name in ("CONFIG_FILE", "DESCRIPTION", "RABBITMQ_URL", "BROKER_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def make(written):
    """An app whose file has ``source``, with these modules loaded after it."""

    def make(source: str = "", name: str = "acme", **modules: str) -> tuple[App, Any]:
        module = written.load(f"{name}.main", HEAD + source)
        app = App(name, file=f"{name}.main", autoload=False)
        for each, its in modules.items():
            app.load(written.load(each, HEAD + its).Plug)
        return app, module

    return make


async def value(app: App, name: str) -> Any:
    return await app.container.get(Property, name)


# --- Declaring and asking ---------------------------------------------------------


async def test_the_parameters_name_is_the_key(make):
    app, module = make(PAGE)
    assert (await app.container.get(module.Page)).description == "nothing yet"


async def test_a_modules_class_is_a_key_with_keys_in_it(make, monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "amqp://example.com")
    app, _ = make(plug=RABBIT)
    import plug

    assert (await app.container.get(plug.Connection)).url == "amqp://example.com"
    found = await app.container.get(Property[plug.RabbitConfig], "rabbitmq")
    assert found == plug.RabbitConfig(url="amqp://example.com")


async def test_all_keys_together_are_the_whole_config(make):
    app, _ = make(PAGE + "key('broken', int, 'x')", plug=RABBIT)
    assert app.container.names(Property) == ["rabbitmq", "description", "broken"]
    assert app.container.built == {}  # listing reads nothing
    assert await value(app, "description") == "nothing yet"  # a neighbour is no matter
    with pytest.raises(Misconfigured, match=r"^broken \(default\): Input should be"):
        await value(app, "broken")


async def test_another_name_for_the_parameter(make):
    app, module = make(
        PAGE
        + """
def both(text: Annotated[Property[str], Label("description")],
         may: Annotated[Property[str] | None, Label("description")]): return text, may
@dataclass
class Card:
    description: Property[str]
"""
    )
    assert await app.container.call(module.both) == ("nothing yet",) * 2
    assert (await app.container.get(module.Card)).description == "nothing yet"


async def test_a_name_that_no_key_has(make):
    app, module = make(
        PAGE
        + """
class Typo:
    def __init__(self, descripton: Property[str]): ...
def has_default(descripton: Property[str] = "x"): ...
def may(descripton: Property[str] | None, other: Property[str | None]):
    return descripton, other
"""
    )
    said = (
        "nothing provides the config key 'descripton': the keys are 'description'. "
        "Typo asks for it"
    )
    with pytest.raises(Missing) as failed:
        await app.container.get(module.Typo)
    assert str(failed.value) == said
    with pytest.raises(Missing, match="has_default asks for it"):
        await app.container.call(module.has_default)
    with pytest.raises(Missing, match="the app asks for it"):
        await app.container.get(Property[str], "descripton")
    assert await app.container.call(module.may) == (None, None)


async def test_with_no_key_at_all(make):
    app, module = make(
        "class A:\n    def __init__(self, x: Property[str]): ...\n"
        "def may(x: Property[str] | None): return x\n"
    )
    with pytest.raises(Missing, match=r"no config key at all. A asks for 'x'"):
        await app.container.get(module.A)
    with pytest.raises(Missing, match="the config key 'x' is not registered"):
        await value(app, "x")
    assert await app.container.call(module.may) is None
    assert app.container.names(Property) == []


async def test_a_type_that_is_not_what_was_asked_for(make):
    app, module = make(
        """
class Base(Config):
    url: str = "x"
@config("rabbit")
class Rabbit(Base): ...
key("port", int, 1)
key("maybe", str | None, None)
def wrong(port: Property[str]): ...
def base(rabbit: Property[Base]): return rabbit
def sure(maybe: Property[str]): ...
def unsure(maybe: Property[str | None]): return maybe
def also(maybe: Property[str] | None): return maybe
"""
    )
    box = app.container
    with pytest.raises(Miswired) as failed:
        await box.call(module.wrong)
    said = str(failed.value)
    assert said.startswith(
        "the config key 'port' is int, and wrong asks for str. It is"
    )
    assert "acme.main.key('port') (" in said and "main.py:17)" in said
    assert type(await box.call(module.base)) is module.Rabbit
    with pytest.raises(Miswired, match="sure asks for str"):
        await box.call(module.sure)
    assert await box.call(module.unsure) is None
    assert await box.call(module.also) is None
    with pytest.raises(Miswired, match="the app asks for str"):
        await box.get(Property[str], "port")


async def test_asking_by_the_class_says_how_to_ask(make):
    app, module = make(
        RABBIT.replace("class Plug(KubedModule): ...", "")
        + "class Old:\n    def __init__(self, settings: RabbitConfig): ...\n"
    )
    with pytest.raises(Missing, match=r"Ask for it as rabbitmq: Property\[RabbitC"):
        await app.container.get(module.Old)


async def test_everybody_gets_the_same_value(make):
    app, _ = make("key('tags', list[str], ['a'])")
    found = await asyncio.gather(*(value(app, "tags") for _ in range(5)))
    assert all(each is found[0] for each in found)

    def now(tags: Property[list[str]]): return tags  # fmt: skip

    now.__annotations__["tags"] = Property[list[str]]
    assert app.container.build_now(now) is found[0]


class Url(Protocol):
    url: str


class One(Config): ...


class Two(One): ...


UserId = NewType("UserId", str)
T = typing.TypeVar("T")


@pytest.mark.parametrize(
    ("has", "wanted", "good"),
    [
        (str, str, True),
        (Two, One, True),
        (One, Two, False),
        (One, Url, True),
        (str, Any, True),
        (str, str | None, True),
        (str | None, str, False),
        (typing.Optional[int], int | None, True),  # noqa: UP045
        (list[str], list, True),
        (list, list[str], True),
        (list[str], list[int], False),
        (list[str], Sequence[str], True),
        (tuple[str, ...], Sequence[str], True),
        (dict[str, Two], Mapping[str, One], True),
        (dict[str, One], dict[str, Two], False),
        (Literal["a", "b"], str, True),
        (Literal["a"], Literal["a", "b"], True),
        (Literal["a", "b"], Literal["a"], False),
        (str, Literal["a"], False),
        (Annotated[int, "x"], int, True),
        (UserId, str, True),
        (str, T, True),
        (list[Two], list["Two"], True),
        (int, str, False),
        (bool, int, True),
    ],
)
def test_what_fits(has, wanted, good):
    assert fits(has, wanted) is good


# --- What is wrong where it is written ----------------------------------------------


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("key('two words', str)", "can't be a config key"),
        ("key('path', str)", "its default name would be PATH"),
        ("key('a', App)", "isn't one that"),
        ("key('version', str)", "--version is the app's own"),
        ("key('help', str)", "--help is the app's own"),
        ("config()(Config)", "missing 1 required"),
        ("config(Config)", "needs the name of its key"),
        ("@config('a')\nclass A: ...", "marks a pydantic BaseModel"),
        ("def f(): key('a', str)\nf()", "'a' is declared in f"),
        ("class A:\n    key('a', str)", "'a' is declared in A"),
        ("remove(Property)", "only ever asked for by its name"),
        ("move(Property, 'a', None)", "only ever asked for by its name"),
    ],
)
def test_a_wrong_declaration_is_said_at_import(written, line, said):
    with pytest.raises((TypeError, ValueError), match=said):
        written.load("acme.main", HEAD + line)


# --- Layers, and changing what is there -----------------------------------------------


async def test_a_modules_key_counts_once_it_is_loaded(make, written):
    app, module = make("def ask(rabbitmq: Property[object]): return rabbitmq")
    plug = written.load("plug", HEAD + RABBIT)
    with pytest.raises(Missing, match=r"plug.key\('rabbitmq'\).*and isn't loaded"):
        await app.container.call(module.ask)
    app.load(plug.Plug)
    assert await app.container.call(module.ask) == plug.RabbitConfig()


async def test_the_apps_goes_before_a_modules(make):
    app, _ = make(
        "key('name', str, 'app')",
        plug="class Plug(KubedModule): ...\nkey('name', str, 'plug')",
    )
    assert await value(app, "name") == "app"
    assert app.container.names(Property) == ["name"]


async def test_two_modules_with_one_key_trouble_only_who_asks(make):
    plug = "class Plug(KubedModule): ...\nkey('name', str, 'x')\n"
    app, _ = make(PAGE, one=plug, two=plug)
    assert await value(app, "description") == "nothing yet"
    with pytest.raises(Missing, match=r"more than one module.*one.key.*two.key"):
        await value(app, "name")


async def test_remove(make):
    app, _ = make("remove(Property, 'rabbitmq')\n" + PAGE, plug=RABBIT)
    import plug

    assert app.container.names(Property) == ["description"]
    with pytest.raises(
        Missing, match=r"the app removed it, in acme.main.*connection asks"
    ):
        await app.container.get(plug.Connection)


async def test_move_changes_the_name_and_what_follows_from_it(make, monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "old")
    monkeypatch.setenv("BROKER_URL", "new")
    app, _ = make("move(Property, 'rabbitmq', 'broker')", plug=RABBIT)
    import plug

    assert app.container.names(Property) == ["broker"]
    assert (await app.container.get(plug.Connection)).url == "new"
    assert await value(app, "rabbitmq") is await value(app, "broker")


async def test_one_container_removes_and_moves(make, monkeypatch):
    monkeypatch.setenv("BROKER_URL", "new")
    app, _ = make(PAGE, plug=RABBIT)
    app.container.move(Property, "rabbitmq", "broker")
    app.container.remove(Property, "description")
    assert app.container.names(Property) == ["broker"]
    assert (await value(app, "rabbitmq")).url == "new"
    with pytest.raises(TooLate):
        app.container.remove(Property, "broker")


async def test_a_stated_name_stays_when_it_is_moved(make, monkeypatch):
    monkeypatch.setenv("OWN", "x")
    app, _ = make(
        "move(Property, 'a', 'b')",
        plug="class Plug(KubedModule): ...\nkey('a', str, '', env='OWN')",
    )
    assert await value(app, "b") == "x"


async def test_a_move_to_a_name_that_cannot_be(make):
    app, _ = make(
        PAGE + "move(Property, 'rabbitmq', 'config')",
        plug=RABBIT.replace("url", "file"),
    )
    assert await value(app, "description") == "nothing yet"
    with pytest.raises(
        Miswired, match=r"can't be moved there, in acme.main.*CONFIG_FILE"
    ):
        await value(app, "config")


async def test_code_sets_one_and_wins(make, monkeypatch):
    monkeypatch.setenv("DESCRIPTION", "env")
    app, module = make(PAGE)
    app.container.provide(Annotated[Property, Label("description")], "code")
    app.container.provide(Annotated[Property[int], Label("new")], 3)
    assert (await app.container.get(module.Page)).description == "code"
    assert app.container.names(Property) == ["description", "new"]
    assert await value(app, "new") == 3


async def test_code_is_too_late_once_it_was_read(make):
    app, _ = make(PAGE)
    await value(app, "description")
    with pytest.raises(TooLate):
        app.container.provide(Annotated[Property, Label("description")], "code")


async def test_a_key_can_be_wrapped_or_made_by_a_function(make):
    app, _ = make(
        PAGE
        + """
TEXT = Annotated[Property[str], Label("description")]
@wrap
def louder(description: TEXT) -> TEXT: return description.upper()
@provide
def made() -> Annotated[Property[int], Label("made")]: return 4
"""
    )
    assert await value(app, "description") == "NOTHING YET"
    assert await value(app, "made") == 4


async def test_a_container_with_no_app(written):
    written.load("loose", HEAD + PAGE)
    assert await Container().get(Property, "description") == "nothing yet"


def test_names_of_core():
    import kubed.config

    assert Config is kubed.config.Config
    assert config is not kubed.config.config and callable(key)


# --- Clashes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("declared", "said"),
    [
        ("key('a', str, '', env='X')\nkey('b', str, '', env='X')", "env var X: 'a', f"),
        (
            "key('a', str, '', arg='--x')\nkey('b', str, '', arg='--x')",
            "flag --x: 'a', f",
        ),
        (
            "key('a', bool, False)\nkey('b', str, '', arg='--no-a')",
            "flag --no-a: 'a', f",
        ),
        ("key('a_b', str, '')\n@config('a')\nclass A(Config): b: str = ''", "A_B"),
    ],
)
async def test_two_keys_with_one_name_trouble_whoever_uses_either(make, declared, said):
    app, _ = make(declared + "\n" + PAGE)
    assert await value(app, "description") == "nothing yet"
    for name in app.container.names(Property)[:2]:
        with pytest.raises(Miswired, match=said) as failed:
            await value(app, name)
        assert str(failed.value).count("acme.main.key(") == 2


# --- Everywhere that a need can be ----------------------------------------------------


def test_wherever_there_are_needs(make, capsys):
    app, module = make(
        PAGE
        + """
class Loud:
    def __init__(self, of: Host[Page], description: Property[str]): self.text = description
    def shout(self): return self.text.upper()
@traits(Loud)
class Poster:
    def __init__(self, description: Property[str]): ...
@before()
def first(description: Property[str]): SEEN.append(("hook", description))
@command
def show(poster: Poster, description: Property[str]): return f"{poster.shout()} {description}"
@commands
class Site:
    def __init__(self, description: Property[str]): self.description = description
    @command
    def title(self, description: Property[str]): return self.description + description
""",
        plug="""
from acme.main import SEEN
class Plug(KubedModule):
    @provide
    def size(self, description: Property[str]) -> Annotated[int, Label("size")]: return len(description)
    @after()
    def last(self, description: Property[str]): SEEN.append(("module", description))
""",
    )
    assert app.run("show") == 0
    other = again(app)
    assert other.run("site", "title", "--description", "x") == 0
    assert capsys.readouterr().out == "NOTHING YET nothing yet\nxx\n"
    assert module.SEEN == [
        ("hook", "nothing yet"),
        ("module", "nothing yet"),
        ("hook", "x"),
        ("module", "x"),
    ]
    assert asyncio.run(app.container.get(int, "size")) == 11


def test_in_a_worker_and_in_how_often(make):
    app, module = make(
        """
key("pause", float, 0.01)
def often(pause: Property[float]): return pause
@worker(every=often)
def work(app: Run, pause: Property[float]):
    SEEN.append(pause)
    app.stop()
@command
async def go(workers: Workers): await workers.run()
"""
    )
    assert app.run("go", "--pause", "0.02") == 0
    assert module.SEEN == [0.02]


async def test_a_name_in_quotes(written):
    module = written.load(
        "loose",
        """
from kubed.core import Config, Property, config
class A:
    def __init__(self, later: Property["Later"], also: "Property[Later] | None"): self.later = later
@config("later")
class Later(Config): ...
""",
    )
    made = await Container(app="loose").get(module.A)
    assert type(made.later) is module.Later
