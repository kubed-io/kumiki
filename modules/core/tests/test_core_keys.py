"""A top-level key of the config is a thing in the container, by its name."""

from __future__ import annotations

import asyncio
import typing
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, NewType, Protocol

import pytest
from app_ends import OURS, again

from kubed.core import App, Container, Label, Setting, setting
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate
from kubed.core.registry import registry
from kubed.core.settings.fits import fits

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from kubed.core import (
    App, Command, CommandStarting, Container, Field, Host, KubedModule, Label,
    Modules, Run, Setting, Workers, after, before, command, commands, hook, move,
    provide, remove, setting, traits, worker, wrap,
)
SEEN = []
"""
RABBIT = """
class Plug(KubedModule): ...
@setting("rabbitmq")
class RabbitConfig:
    url: str = setting(default="amqp://localhost")
    size: int = setting(default=5)
class Connection:
    def __init__(self, url): self.url = url
@provide
def connection(rabbitmq: RabbitConfig) -> Connection:
    return Connection(rabbitmq.url)
"""
PAGE = """
setting("description", str, default="nothing yet", doc="What it is.")
class Page:
    def __init__(self, description: Setting[str]): self.description = description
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
    return (await app.container.get(Setting, name)).value


# --- Declaring and asking ---------------------------------------------------------


async def test_the_parameters_name_is_the_key(make):
    app, module = make(PAGE)
    assert (await app.container.get(module.Page)).description == "nothing yet"


async def test_a_modules_class_is_a_key_with_keys_in_it(make, monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "amqp://example.com")
    app, _ = make(plug=RABBIT)
    import plug

    assert (await app.container.get(plug.Connection)).url == "amqp://example.com"
    found = await app.container.get(Setting[plug.RabbitConfig], "rabbitmq")
    assert found.value is await app.container.get(plug.RabbitConfig)
    assert (found.value.url, found.value.size) == ("amqp://example.com", 5)


async def test_all_keys_together_are_the_whole_config(make):
    app, _ = make(PAGE + "setting('broken', int, default='x')", plug=RABBIT)
    assert app.container.names(Setting) == ["rabbitmq", "description", "broken"]
    assert app.container.built == {}  # listing reads nothing
    assert await value(app, "description") == "nothing yet"  # a neighbour is no matter
    with pytest.raises(Misconfigured, match=r"^broken \(default\): Input should be"):
        await value(app, "broken")


async def test_another_name_for_the_parameter(make):
    app, module = make(
        PAGE
        + """
def both(text: Annotated[Setting[str], Label("description")],
         may: Annotated[Setting[str] | None, Label("description")]): return text, may
@dataclass
class Card:
    description: Setting[str]
"""
    )
    assert await app.container.call(module.both) == ("nothing yet",) * 2
    assert (await app.container.get(module.Card)).description == "nothing yet"


async def test_a_name_that_no_key_has(make):
    app, module = make(
        PAGE
        + """
class Typo:
    def __init__(self, descripton: Setting[str]): ...
def has_default(descripton: Setting[str] = "x"): ...
def may(descripton: Setting[str] | None, other: Setting[str | None] | None):
    return descripton, other
"""
    )
    said = (
        "nothing provides the setting 'descripton': the settings are 'description'. "
        "Typo asks for it"
    )
    with pytest.raises(Missing) as failed:
        await app.container.get(module.Typo)
    assert str(failed.value) == said
    with pytest.raises(Missing, match="has_default asks for it"):
        await app.container.call(module.has_default)
    with pytest.raises(Missing, match="the app asks for it"):
        await app.container.get(Setting[str], "descripton")
    assert await app.container.call(module.may) == (None, None)


async def test_with_no_key_at_all(make):
    app, module = make(
        "class A:\n    def __init__(self, x: Setting[str]): ...\n"
        "def may(x: Setting[str] | None): return x\n"
    )
    with pytest.raises(Missing, match=r"no setting at all. A asks for 'x'"):
        await app.container.get(module.A)
    with pytest.raises(Missing, match="the setting 'x' is not registered"):
        await value(app, "x")
    assert await app.container.call(module.may) is None
    assert app.container.names(Setting) == []


async def test_a_type_that_is_not_what_was_asked_for(make):
    app, module = make(
        """
@setting
class Base:
    url: str = setting(default="x")
@setting("rabbit")
class Rabbit(Base): ...
setting("port", int, default=1)
setting("maybe", str | None, default=None)
def wrong(port: Setting[str]): ...
def base(rabbit: Setting[Base]): return rabbit.value
def sure(maybe: Setting[str]): ...
def unsure(maybe: Setting[str | None]): return maybe.value
def also(maybe: Setting[str | None] | None): return maybe.value
"""
    )
    box = app.container
    with pytest.raises(Miswired) as failed:
        await box.call(module.wrong)
    said = str(failed.value)
    assert said.startswith("the setting 'port' is int, and wrong asks for str. It is")
    assert "acme.main.setting('port') (" in said and "main.py:18)" in said
    assert type(await box.call(module.base)) is module.Rabbit
    with pytest.raises(Miswired, match="sure asks for str"):
        await box.call(module.sure)
    assert await box.call(module.unsure) is None
    assert await box.call(module.also) is None
    with pytest.raises(Miswired, match="the app asks for str"):
        await box.get(Setting[str], "port")


async def test_a_class_is_asked_for_by_itself(make):
    app, module = make(
        RABBIT.replace("class Plug(KubedModule): ...", "")
        + """
class Mine:
    def __init__(self, settings: RabbitConfig): self.settings = settings
"""
    )
    mine = await app.container.get(module.Mine)
    assert mine.settings is await value(app, "rabbitmq")


async def test_everybody_gets_the_same_value(make):
    app, _ = make("setting('tags', list[str], default=['a'])")
    found = await asyncio.gather(*(value(app, "tags") for _ in range(5)))
    assert all(each is found[0] for each in found)

    def now(tags: Setting[list[str]]): return tags  # fmt: skip

    now.__annotations__["tags"] = Setting[list[str]]
    assert app.container.build_now(now).value is found[0]


class Url(Protocol):
    url: str


@setting
class One: ...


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
        ("setting('two words', str)", "can't be a setting"),
        ("setting('path', str)", "its default name would be PATH"),
        ("setting('version', str)", "--version is the app's own"),
        ("setting('help', str)", "--help is the app's own"),
        ("setting('host', str, arg='-h --host')", "-h --host is the app's own"),
        ("setting(3)", "takes a name, a class or a function"),
        ("def f(): setting('a', str)\nf()", "and is in f. There it is config.register"),
        (
            "class A:\n    setting('a', str)",
            "is in the class A, where a setting has the name",
        ),
        ("remove(Setting)", "only ever asked for by its name"),
        ("move(Setting, 'a', None)", "only ever asked for by its name"),
    ],
)
def test_a_wrong_declaration_is_said_at_import(written, line, said):
    with pytest.raises((TypeError, ValueError), match=said):
        written.load("acme.main", HEAD + line)


# --- Layers, and changing what is there -----------------------------------------------


async def test_a_modules_key_counts_once_it_is_loaded(make, written):
    app, module = make("def ask(rabbitmq: Setting[object]): return rabbitmq")
    plug = written.load("plug", HEAD + RABBIT)
    with pytest.raises(Missing, match=r"plug.setting\('rabbitmq'\).*and isn't loaded"):
        await app.container.call(module.ask)
    app.load(plug.Plug)
    assert type((await app.container.call(module.ask)).value) is plug.RabbitConfig


async def test_the_apps_goes_before_a_modules(make):
    app, _ = make(
        "setting('name', str, default='app')",
        plug="class Plug(KubedModule): ...\nsetting('name', str, default='plug')",
    )
    assert await value(app, "name") == "app"
    assert app.container.names(Setting) == ["name"]


async def test_two_modules_with_one_key_trouble_only_who_asks(make):
    plug = "class Plug(KubedModule): ...\nsetting('name', str, default='x')\n"
    app, _ = make(PAGE, one=plug, two=plug)
    assert await value(app, "description") == "nothing yet"
    with pytest.raises(
        Missing, match=r"more than one module.*one.setting.*two.setting"
    ):
        await value(app, "name")


async def test_remove(make):
    app, _ = make("remove(Setting, 'rabbitmq')\n" + PAGE, plug=RABBIT)
    import plug

    assert app.container.names(Setting) == ["description"]
    with pytest.raises(
        Missing, match=r"the app removed it, in acme.main.*connection asks"
    ):
        await app.container.get(plug.Connection)


async def test_move_changes_the_name_and_what_follows_from_it(make, monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "old")
    monkeypatch.setenv("BROKER_URL", "new")
    app, _ = make("move(Setting, 'rabbitmq', 'broker')", plug=RABBIT)
    import plug

    assert app.container.names(Setting) == ["broker"]
    assert (await app.container.get(plug.Connection)).url == "new"
    assert await value(app, "rabbitmq") is await value(app, "broker")


async def test_one_container_removes_and_moves(make, monkeypatch):
    monkeypatch.setenv("BROKER_URL", "new")
    app, _ = make(PAGE, plug=RABBIT)
    app.container.move(Setting, "rabbitmq", "broker")
    app.container.remove(Setting, "description")
    assert app.container.names(Setting) == ["broker"]
    assert (await value(app, "rabbitmq")).url == "new"
    with pytest.raises(TooLate):
        app.container.remove(Setting, "broker")


async def test_a_stated_name_stays_when_it_is_moved(make, monkeypatch):
    monkeypatch.setenv("OWN", "x")
    app, _ = make(
        "move(Setting, 'a', 'b')",
        plug="class Plug(KubedModule): ...\nsetting('a', str, default='', env='OWN')",
    )
    assert await value(app, "b") == "x"


async def test_a_move_to_a_name_that_cannot_be(make):
    app, _ = make(
        PAGE + "move(Setting, 'rabbitmq', 'config')",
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
    app.container.provide(Annotated[Setting, Label("description")], "code")
    app.container.provide(Annotated[Setting[int], Label("new")], 3)
    assert (await app.container.get(module.Page)).description == "code"
    assert app.container.names(Setting) == ["description", "new"]
    assert await value(app, "new") == 3


async def test_code_is_too_late_once_it_was_read(make):
    app, _ = make(PAGE)
    await value(app, "description")
    with pytest.raises(TooLate):
        app.container.provide(Annotated[Setting, Label("description")], "code")


async def test_a_key_can_be_wrapped_or_made_by_a_function(make):
    app, _ = make(
        PAGE
        + """
TEXT = Annotated[Setting[str], Label("description")]
@wrap
def louder(description: TEXT) -> TEXT: return description.value.upper()
@provide
def made() -> Annotated[Setting[int], Label("made")]: return 4
"""
    )
    assert await value(app, "description") == "NOTHING YET"
    assert await value(app, "made") == 4


async def test_a_container_with_no_app(written):
    written.load("loose", HEAD + PAGE)
    assert await Container().get(Setting, "description") == "nothing yet"


# --- Clashes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("declared", "said"),
    [
        (
            "setting('a', str, default='', env='X')\nsetting('b', str, default='', env='X')",
            "env var X: 'a', f",
        ),
        (
            "setting('a', str, default='', arg='--x')\nsetting('b', str, default='', arg='--x')",
            "flag --x: 'a', f",
        ),
        (
            "setting('a', bool, default=False)\nsetting('b', str, default='', arg='--no-a')",
            "flag --no-a: 'a', f",
        ),
        (
            "setting('a_b', str, default='')\n@setting('a')\nclass A: b: str = setting(default='')",
            "A_B",
        ),
    ],
)
async def test_two_keys_with_one_name_trouble_whoever_uses_either(make, declared, said):
    app, _ = make(declared + "\n" + PAGE)
    assert await value(app, "description") == "nothing yet"
    for name in app.container.names(Setting)[:2]:
        with pytest.raises(Miswired, match=said) as failed:
            await value(app, name)
        assert str(failed.value).count("acme.main.setting(") == 2


# --- Everywhere that a need can be ----------------------------------------------------


def test_wherever_there_are_needs(make, capsys):
    app, module = make(
        PAGE
        + """
class Loud:
    def __init__(self, of: Host[Page], description: Setting[str]): self.text = description.value
    def shout(self): return self.text.upper()
@traits(Loud)
class Poster:
    def __init__(self, description: Setting[str]): ...
@before()
def first(description: Setting[str]): SEEN.append(("hook", description.value))
@command
def show(poster: Poster, description: Setting[str]): return f"{poster.shout()} {description}"
@commands
class Site:
    def __init__(self, description: Setting[str]): self.description = description
    @command
    def title(self, description: Setting[str]): return f"{self.description}{description}"
""",
        plug="""
from acme.main import SEEN
class Plug(KubedModule):
    @provide
    def size(self, description: Setting[str]) -> Annotated[int, Label("size")]: return len(description)
    @after()
    def last(self, description: Setting[str]): SEEN.append(("module", description.value))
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
setting("pause", float, default=0.01)
def often(pause: Setting[float]): return pause
@worker(every=often)
def work(app: Run, pause: Setting[float]):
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
from kubed.core import Setting, setting
class A:
    def __init__(self, later: Setting["Later"], also: "Later | None"): self.later = later
@setting("later")
class Later: ...
""",
    )
    made = await Container(app="loose").get(module.A)
    assert type(made.later.value) is module.Later
