"""A method that is a command, a tool and an endpoint at once."""

from __future__ import annotations

import fastmcp
import httpx2
import pytest

from kubed.core import App
from kubed.http import make_app
from kubed.mcp import put_in

pytestmark = pytest.mark.unit

SOURCE = """
from kubed import mcp
from kubed.core import Host, command, service, traits
from kubed.http import api
from fastmcp import Context
class Db: name = "db"
class Report:
    def __init__(self, of: Host[object]): self.of = of
    @mcp.tool
    async def report(self, n: int, ctx: Context) -> str:
        return f"{n} of {type(self.of).__name__}"
@service
@traits(Report)
class Flow:
    def __init__(self, db: Db): self.db = db
    @command
    @mcp.tool
    @api.get("/show/{name}")
    async def show(self, name: str, db: Db, more: int = 1) -> str:
        "Shows it."
        return f"{name} {more} {self.db is db}"
    @mcp.resource("flow://{name}")
    def read(self, name: str) -> str: return f"{name} of {self.db.name}"
    @mcp.prompt
    def ask(self, what: str) -> str: return f"{what} of {self.db.name}"
"""


@pytest.fixture
def app(written) -> App:
    written.load("acme.main", SOURCE)
    return App("acme", file="acme.main", version="1", autoload=False)


async def test_all_that_a_client_can_ask_for_can_be_a_method(app):
    async with fastmcp.Client(put_in(app.container, fastmcp.FastMCP("t"))) as client:
        tools = {each.name: each for each in await client.list_tools()}
        assert list(tools["show"].input_schema["properties"]) == ["name", "more"]
        assert list(tools["report"].input_schema["properties"]) == ["n"]
        assert tools["show"].description == "Shows it."
        assert (await client.call_tool("show", {"name": "a"})).data == "a 1 True"
        assert (await client.call_tool("report", {"n": 3})).data == "3 of Flow"
        assert (await client.read_resource("flow://x"))[0].text == "x of db"
        asked = await client.get_prompt("ask", {"what": "y"})
        assert asked.messages[0].content.text == "y of db"


async def test_the_same_method_is_an_endpoint(app):
    transport = httpx2.ASGITransport(app=make_app(app.container))
    async with httpx2.AsyncClient(transport=transport, base_url="http://t") as http:
        assert (await http.get("/show/b?more=2")).json() == "b 2 True"


def test_the_same_method_is_a_command(app, capsys):
    assert app.run("show", name="c") == 0
    assert capsys.readouterr().out == "c 1 True\n"
