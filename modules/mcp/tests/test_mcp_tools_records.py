"""``@mcp.tool`` and the others: what they record, whose it is, and what is a mistake."""

from __future__ import annotations

import functools
import subprocess
import sys

import pytest
from fastmcp import Client, FastMCP

from kubed import mcp
from kubed.core import App, Container, KubedError
from kubed.core.registry import registry
from kubed.mcp import McpPrompt, McpResource, McpTool, put_in

pytestmark = pytest.mark.unit

MODULE = """
from kubed import mcp
from kubed.core import KubedModule
@mcp.tool
def shared() -> str: return "the module's"
@mcp.tool
async def alone() -> str: return "alone"
@mcp.resource("user://{name}")
def user(name: str) -> str: return f"the module's {name}"
@mcp.resource("user://me/{part}")
def me(part: str) -> str: return f"my {part}"
@mcp.prompt
def plan() -> str: return "the module's"
class Plug(KubedModule): ...
"""
APP = """
from kubed import mcp
@mcp.tool
def shared() -> str: return "the app's"
@mcp.resource("user://{who}/{part}")
def part(who: str, part: str) -> str: return f"the {part} of {who}"
"""


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


@pytest.fixture
def make(written):
    """The container of an app of ``source``, with the module if it is loaded."""
    plug = written.load("plug.module", MODULE).Plug

    def make(source: str = "", *, loaded: bool = True) -> Container:
        written.load("acme.main", APP + source)
        app = App("acme", file="acme.main", version="1", autoload=False)
        if loaded:
            app.load(plug)
        return app.container

    return make


async def tools(container: Container) -> dict[str, str]:
    """What each tool says."""
    async with Client(put_in(container, FastMCP("t"))) as client:
        names = [each.name for each in await client.list_tools()]
        return {name: (await client.call_tool(name)).data for name in names}


async def test_a_modules_count_where_it_is_loaded_and_the_apps_go_first(make):
    assert await tools(make(loaded=False)) == {"shared": "the app's"}
    assert await tools(make()) == {"alone": "alone", "shared": "the app's"}


async def test_one_is_removed_and_one_is_moved(make):
    container = make()
    container.move(McpTool, "alone", "moved")
    container.remove(McpTool, "shared")
    container.remove(McpPrompt, "plan")
    container.move(McpResource, "user://{name}", "person://{name}")
    async with Client(put_in(container, FastMCP("t"))) as client:
        assert [each.name for each in await client.list_tools()] == ["moved"]
        assert (await client.call_tool("moved")).data == "alone"
        assert await client.list_prompts() == []
        (read,) = await client.read_resource("person://bob")
    assert read.text == "the module's bob"


async def test_what_is_in_a_server_can_not_be_removed_any_more(make):
    container = make()
    put_in(container, FastMCP("t"))
    with pytest.raises(KubedError, match=r"built already, from plug\.module\.alone"):
        container.remove(McpTool, "alone")


async def test_a_more_exact_uri_goes_first_in_whatever_file_it_is(make):
    """The app's is ``user://{who}/{part}``, and the module's ``user://me/{part}``."""
    async with Client(put_in(make(), FastMCP("t"))) as client:
        (mine,) = await client.read_resource("user://me/card")
        (bobs,) = await client.read_resource("user://bob/card")
    assert (mine.text, bobs.text) == ("my card", "the card of bob")


async def test_the_apps_goes_first_when_a_parameter_has_another_name(make):
    container = make(
        "@mcp.resource('user://{who}')\ndef ours(who: str) -> str: return 'ours'"
    )
    async with Client(put_in(container, FastMCP("t"))) as client:
        (read,) = await client.read_resource("user://bob")
        listed = [each.uri_template for each in await client.list_resource_templates()]
    assert read.text == "ours"
    assert sorted(listed) == [
        "user://me/{part}",
        "user://{who}",
        "user://{who}/{part}",
    ]


async def test_two_apps_in_one_process_have_their_own(make, written):
    first = make()
    written.load("other.main", "from kubed import mcp\n@mcp.tool\ndef b() -> str: ...")
    other = App("other", file="other.main", autoload=False).container
    one, two = put_in(first, FastMCP("1")), put_in(other, FastMCP("2"))
    assert [each.name for each in await one.list_tools()] == ["alone", "shared"]
    assert [each.name for each in await two.list_tools()] == ["b"]


def test_one_has_the_name_that_it_is_given_and_the_options_of_fastmcp():
    @mcp.tool("first")
    def a(): ...

    @mcp.tool(name="second", title="Second", tags={"x"})
    def b(): ...

    @mcp.prompt(title="Third")
    def c(): ...

    mcp.tool("fourth")(lambda: 1)
    container = Container()
    assert container.names(McpTool) == ["first", "second", "fourth"]
    second = container.records(McpTool)[1].thing
    assert second == McpTool("second", b, {"title": "Second", "tags": {"x"}})
    (third,) = container.records(McpPrompt)
    assert third.thing.options == {"title": "Third"}


class Hub:
    """Isn't built by itself: nothing gives it an address."""

    def __init__(self, url: str) -> None: ...


class Db: ...


def _hub(hub: Hub) -> str: ...


def _star(*names: str) -> str: ...


def _only(db: Db, /, region: str) -> str: ...


def _fine() -> str: ...


@pytest.mark.parametrize(
    ("put", "said"),
    [
        (lambda: mcp.tool(_hub), "Hub"),
        (lambda: mcp.tool(_star), "args are not supported"),
        (lambda: mcp.tool(_only), "'db' is filled by its name"),
        (lambda: mcp.tool(titel="x")(_fine), "titel"),
        (lambda: mcp.tool(timeout=1, run_in_thread=False)(_fine), "can't end"),
        (lambda: mcp.prompt(_star), "args are not supported"),
        (lambda: mcp.resource("a://{x}")(_fine), "must be a subset"),
        (lambda: mcp.resource("a://x")(_hub), "Hub|at least one parameter"),
    ],
)
def test_a_mistake_names_where_the_function_was_written(put, said):
    put()
    server = FastMCP("t")
    with pytest.raises(Exception, match=said) as failed:
        put_in(Container(), server)
    (note,) = failed.value.__notes__
    assert "test_mcp_tools_records.py:" in note
    assert note.startswith(("in the tool _", "in the resource a", "in the prompt _"))


def test_two_of_one_name_or_one_uri_are_refused_with_both_places():
    mcp.tool("same")(_hub)
    mcp.tool("same")(_star)
    with pytest.raises(LookupError, match=r"McpTool labelled 'same'.*_hub.*_star"):
        put_in(Container(), FastMCP("t"))
    registry.CLASSIFIERS.clear()
    mcp.resource("a://{x}/b")(_hub)
    mcp.resource("a://{y}/b")(_star)
    with pytest.raises(KubedError, match=r"are one URI: .*_hub.*_star"):
        put_in(Container(), FastMCP("t"))


@pytest.mark.parametrize(
    ("put", "said"),
    [
        (lambda: mcp.tool("a", name="b"), "two names"),
        (lambda: mcp.tool(Hub), "is a class"),
        (lambda: mcp.tool(lambda: 1), "a lambda needs a name"),
        (lambda: mcp.tool(functools.partial(_fine)), "is made of a function"),
        (lambda: mcp.resource(_fine), "needs a URI"),
    ],
)
def test_what_is_no_function_is_refused_where_it_is_written(put, said):
    with pytest.raises(TypeError, match=said):
        put()


def test_registering_loads_no_fastmcp_and_no_pydantic():
    code = (
        "import sys\nfrom kubed import mcp\n"
        "@mcp.tool\n@mcp.prompt\n@mcp.resource('a://x')\nasync def x(): ...\n"
        "bad = {'fastmcp', 'mcp', 'pydantic', 'pydantic_core'} & set(sys.modules)\n"
        "assert not bad, bad"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
