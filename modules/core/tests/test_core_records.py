"""``record`` and ``container.records``: a library's things of a type of its own."""

from __future__ import annotations

from typing import Annotated

import pytest

from kubed.core import App, Container, KubedError, Label, Property, Setting

pytestmark = pytest.mark.unit

LIBRARY = """
from dataclasses import dataclass
from typing import Any
from kubed.core import record
@dataclass(frozen=True)
class Tool:
    name: str
    function: Any
def tool(function):
    record(Tool(function.__name__, function), function.__name__, function)
    return function
"""
MODULE = """
from kubed.core import KubedModule
from toolkit import tool
@tool
def shared(): return "the module's"
@tool
async def alone(): ...
class Plug(KubedModule): ...
"""
APP = """
from kubed.core import move, remove
from toolkit import Tool, tool
class Needed:
    def __init__(self): raise AssertionError("it was built")
@tool
def shared(needed: Needed): return "the app's"
"""


@pytest.fixture
def make(written):
    """An app of ``source``, with what ``Tool`` is, and the module if it is loaded."""
    tool = written.load("toolkit", LIBRARY).Tool
    plug = written.load("plug.module", MODULE).Plug

    def make(source: str = "", *, loaded: bool = True):
        written.load("acme.main", APP + source)
        app = App("acme", file="acme.main", version="1", autoload=False)
        if loaded:
            app.load(plug)
        return app.container, tool

    return make


def listed(container, kind):
    return [(each.label, each.apps) for each in container.records(kind)]


def test_they_are_listed_with_whose_they_are_and_nothing_is_built(make):
    container, tool = make()
    assert listed(container, tool) == [("alone", False), ("shared", True)]
    shared = container.records(tool)[1].thing
    assert shared.function.__module__ == "acme.main"  # it goes before the module's
    assert not container.built


def test_a_modules_count_where_it_is_loaded(make):
    container, tool = make(loaded=False)
    assert listed(container, tool) == [("shared", True)]


async def test_it_is_got_as_anything_else_is(make):
    container, tool = make()
    (_, alone, _), _ = container.records(tool)
    assert await container.get(tool, "alone") is alone


def test_what_is_removed_and_moved_is_listed_as_it_is_now(make):
    container, tool = make("remove(Tool, 'alone')\nmove(Tool, 'shared', 'ours')")
    # The module's has another name by now, and so the app's own replaces nothing.
    assert listed(container, tool) == [("ours", True), ("shared", True)]

    container.move(tool, "shared", "again")  # to list them doesn't hold them
    container.provide(Annotated[tool, Label("own")], tool("own", None))
    labels = [label for label, _ in listed(container, tool)]
    assert labels == ["ours", "again", "own"]


def test_what_the_app_moves_is_its_own_there(make):
    container, tool = make("move(Tool, 'alone', 'put')")
    assert ("put", True) in listed(container, tool)


def test_whoever_uses_them_is_not_left_with_one_that_is_gone(make):
    container, tool = make()
    container.records(tool, use=True)
    with pytest.raises(KubedError, match=r"built already, from plug\.module\.alone \("):
        container.remove(tool, "alone")


def test_a_wrapper_is_around_it(make):
    container, tool = make(
        """
from typing import Annotated
from kubed.core import Label, wrap
Shared = Annotated[Tool, Label("shared")]
@wrap
def louder(tool: Shared) -> Shared: return Tool("louder", tool.function)
"""
    )
    assert [each.thing.name for each in container.records(tool)] == ["alone", "louder"]


def test_an_error_names_where_each_was_written(make):
    container, tool = make("@tool\ndef shared(): ...")
    with pytest.raises(KubedError, match=r"twice: .*main\.py:6\).*main\.py:8\)"):
        container.records(tool)


async def test_a_class_that_is_recorded_is_still_built_by_itself(make):
    container, tool = make(
        "class Part: ...\n@tool\nclass Agent:\n"
        "    def __init__(self, part: Part): self.part = part"
    )
    agent = next(e.thing for e in container.records(tool) if e.label == "Agent")
    assert type(await container.get(agent.function)) is agent.function
    container.remove(tool, "Agent")


def test_it_is_made_of_a_function_that_has_a_place(make):
    with pytest.raises(TypeError, match=r"acme\.main\.A\.a .*is a method, and list"):
        make(
            "from kubed.core import record\nclass A:\n    def a(self): ...\n"
            "    record([a], 'a', a)"
        )
    with pytest.raises(TypeError, match="Tool is made of a function or a class"):
        make("from kubed.core import record\nrecord(Tool('a', 1), 'a', 1)")


# --- A key whose class is loaded later ------------------------------------------------

LATER = """
from kubed.core import Setting, later
def load():
    from kubed.core import Config, Field
    class Broker(Config):
        url: str = Field("none", env="BROKER_URL", arg="--broker-url")
    return Broker
IT = Setting("broker.url", str, "BROKER_URL", "--broker-url", "Where it is.", "none")
"""


async def test_a_key_is_declared_later(written):
    written.load("acme.main", LATER + "later('broker', (IT,), load)")
    container = App("acme", file="acme.main", autoload=False).container
    assert (await container.get(Property, "broker")).url == "none"
    with pytest.raises(KubedError, match=r"built already, from acme\.main\.key\("):
        container.remove(Property, "broker")


def test_a_key_is_not_declared_in_a_function(written):
    source = LATER + "def declare(): later('broker', (IT,), load)\ndeclare()"
    with pytest.raises(TypeError, match="later is for the top of a file"):
        written.load("acme.main", source)
    assert Setting("a", str, "A", "--a", "", None).required is False


def test_a_container_with_none_of_them_lists_none():
    class Nothing: ...

    assert Container().records(Nothing) == []
