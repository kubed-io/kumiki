"""Hooks before and after a command. An app that wants phases makes commands of them."""

from __future__ import annotations

import pytest

from kubed.core import App, Command, Invalid, KubedError
from kubed.core.errors import Missing

pytestmark = pytest.mark.unit

MAIN = """
from collections.abc import AsyncIterator
from typing import Annotated
from kubed.config import Field
from kubed.core import (
    App, Arguments, Command, CommandEnded, CommandStarting, Container, KubedError, Label,
    KubedModule, Modules, after, before, command, commands, provide,
)
SEEN = []
NAME = Annotated[str, Field(arg="name")]
class Db: ...
@provide
async def db() -> AsyncIterator[Db]:
    SEEN.append("opened")
    yield Db()
    SEEN.append("closed")
@command
def start(db: Db): SEEN.append("start")
@command
def tidy(): SEEN.append("tidy")
@commands
class Service:
    def __init__(self, db: Db, tenant: Annotated[str, Field(arg="--tenant")] = "t"): ...
    @command("delete", "rm")
    def delete(self, name: NAME): SEEN.append(f"delete {name}")
"""


@pytest.fixture
def make(written):
    def make(source=""):
        module = written.load("acme.main", MAIN + source)
        return App("acme", file="acme.main"), module

    return make


def test_before_and_after_go_around_and_nothing_is_built_before_them(make):
    app, module = make("""
@before("start")
def one(): SEEN.append("before")
@after("start")
def two(): SEEN.append("after")
""")
    app.run("start")
    assert module.SEEN == ["before", "opened", "start", "after", "closed"]
    module.SEEN.clear()
    app.run("tidy")  # which nobody named
    assert module.SEEN == ["tidy"]


@pytest.mark.parametrize(
    ("named", "called"),
    [
        ('"start"', ["start"]),
        ("start", ["start"]),
        ('"start", tidy', ["start", "tidy"]),
        ("", ["start", "tidy", "service delete", "service rm"]),
        ("Service.delete", ["service delete", "service rm"]),
        ('"service rm"', ["service rm"]),
        ('"strat"', []),
    ],
)
def test_which_command_it_is_for(make, named, called):
    app, module = make(f"""
@before({named})
def told(at: CommandStarting): SEEN.append(at)
""")
    for line in ("start", "tidy", "service delete a", "service rm a"):
        app.run(*line.split())
    told = [each.command for each in module.SEEN if not isinstance(each, str)]
    assert told == called  # and a word that only leads on, as service, is no command


@pytest.mark.parametrize(
    "line", ["start --nonsense", "service delete", "service delete a b", "strat"]
)
def test_a_mistake_in_the_line_calls_and_builds_nothing(make, line):
    app, module = make("""
@before()
def one(): SEEN.append("before")
@after()
def two(): SEEN.append("after")
""")
    with pytest.raises((Invalid, Missing)):
        app.run(*line.split())
    assert module.SEEN == []


def test_after_is_told_why_it_failed(make):
    app, module = make("""
@command
def broken(): raise KubedError("no")
@after(broken)
def told(ended: CommandEnded): SEEN.append(str(ended.error))
""")
    with pytest.raises(KubedError, match="no"):
        app.run("broken")
    assert module.SEEN == ["no"]


def test_when_the_one_before_fails_it_does_not_run(make):
    app, module = make("""
@before("start")
def guard(): raise KubedError("not today")
@after("start")
def told(ended: CommandEnded): SEEN.append(str(known(ended.error)[0]))
from kubed.core import known
""")
    with pytest.raises(KubedError, match="not today"):
        app.run("start")
    assert module.SEEN == ["not today"]


def test_an_app_makes_its_own_phases(make):
    app, module = make("""
class Extra(KubedModule):
    def on_load(self): SEEN.append("loaded")
@command
def init(modules: Modules): modules.load(Extra)
@before("init")
def early(): SEEN.append("before init")
""")
    assert app.run("init") == 0
    assert app.run("start") == 0
    assert module.Extra in app.modules.loaded  # what is loaded stays from run to run
    assert module.SEEN == ["before init", "loaded", "opened", "start", "closed"]


def test_one_before_can_bring_what_the_command_needs(make, written):
    app, module = make("""
class Tool: ...
class Brings(KubedModule):
    @provide
    def tool(self) -> Tool: return Tool()
@command
def use(tool: Tool): SEEN.append(type(tool).__name__)
@before(use)
def bring(modules: Modules): modules.load(Brings)
""")
    assert app.run("use") == 0
    assert module.SEEN == ["Tool"]


def test_a_command_that_another_one_calls_has_its_hooks(make):
    app, module = make("""
@command
async def both(first: Annotated[Command, Label("tidy")], box: Container):
    await first()
    await (await box.get(Command, "service delete"))("web")
@before()
def told(at: CommandStarting): SEEN.append(at.command)
""")
    app.run("both")
    names = ["both", "tidy", "tidy", "service delete"]
    assert [each for each in module.SEEN if each in names] == names


def test_the_methods_of_a_module_can_be_hooks(make):
    app, module = make("""
class Watch(KubedModule):
    @before("start")
    def one(self): SEEN.append("before")
    @after()
    async def two(self, ended: CommandEnded): SEEN.append(ended.command)
""")
    app.run("start")
    assert "before" not in module.SEEN  # it isn't loaded
    module.SEEN.clear()
    app.load(module.Watch)
    app.run("start")
    app.run("tidy")
    assert [
        *("before", "opened", "start", "start", "closed"),
        *("tidy", "tidy"),
    ] == module.SEEN


def test_what_is_no_command_is_said_at_once(make):
    with pytest.raises(TypeError, match=r"\bplain .* is no command"):
        make("def plain(): ...\n@before(plain)\ndef told(): ...")
    with pytest.raises(TypeError, match="yields"):
        make("@after('start')\ndef told(): yield")


def test_the_cores_own_command_has_them_too(make):
    app, module = make("""
@before("serve")
def warm(db: Db, app: App): SEEN.append("warm"); app.stop()
""")
    app.run("serve")
    assert module.SEEN[:2] == ["opened", "warm"]
    assert module.SEEN[-1] == "closed"


async def test_a_command_builds_its_class_when_it_is_called(make):
    app, module = make()
    box = app.container
    delete = await box.get(Command, "service delete")
    assert module.SEEN == []
    await delete("a")
    await delete(name="b")
    assert module.SEEN == ["opened", "delete a", "delete b"]
    with pytest.raises(TypeError, match="takes 1 arguments"):
        await delete("a", "b")
    await box.aclose()
