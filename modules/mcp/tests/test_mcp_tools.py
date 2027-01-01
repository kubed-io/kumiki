"""Tools, resources and prompts in a FastMCP server, asked by FastMCP's own client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any

import httpx2
import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.dependencies import CurrentContext, Depends
from fastmcp.server.context import Context
from pydantic import BaseModel, Field

from kubed import mcp
from kubed.core import SINGLETON, TRANSIENT, App, Container, Label, Recipe
from kubed.core.registry import registry
from kubed.http import api, make_app
from kubed.mcp import put_in
from kubed.mcp.problems import edge

pytestmark = pytest.mark.unit


class Forecasts:
    """Nobody registers it, and it is built."""

    def of(self, region: str) -> str:
        return f"rain in the {region}"


class Work:
    """Lives for one request."""

    def __init__(self, number: int) -> None:
        self.number, self.end = number, ""


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


@pytest.fixture
def made() -> list[Work]:
    return []


@pytest.fixture
def container(made) -> Container:
    @asynccontextmanager
    async def work() -> AsyncIterator[Work]:
        made.append(Work(len(made)))
        mine = made[-1]
        try:
            yield mine
            mine.end = "closed"
        except BaseException as error:
            mine.end = type(error).__name__
            raise
        finally:
            await asyncio.sleep(0)  # as closing a connection does
            mine.end += ", all of it"

    container = Container()
    container.register(Work, Recipe(work, TRANSIENT))
    return container


def asked(container: Container, **options: Any) -> Client:
    return Client(put_in(container, FastMCP("t")), **options)


async def test_a_need_is_filled_and_the_rest_comes_from_the_client():
    @mcp.tool
    async def forecast(region: str, forecasts: Forecasts, days: int = 1) -> str:
        """The forecast for a region."""
        return f"{forecasts.of(region)} for {days}"

    @mcp.resource("forecast://{region}", mime_type="text/markdown")
    def page(region: str, forecasts: Forecasts) -> str:
        return f"# {forecasts.of(region)}"

    @mcp.resource("forecast://all")
    def every(forecasts: Forecasts) -> str:
        return forecasts.of("world")

    @mcp.prompt
    def plan(region: str, forecasts: Forecasts) -> str:
        """Plans a day outside."""
        return f"There is {forecasts.of(region)}. Plan my day."

    container = Container()
    async with asked(container) as client:
        assert not container.built
        (tool,) = await client.list_tools()
        (prompt,) = await client.list_prompts()
        answer = await client.call_tool("forecast", {"region": "north", "days": 2})
        (read,) = await client.read_resource("forecast://north")
        (fixed,) = await client.read_resource("forecast://all")
        said = await client.get_prompt("plan", {"region": "north"})
    assert tool.description == "The forecast for a region."
    assert list(tool.input_schema["properties"]) == ["region", "days"]
    assert [each.name for each in prompt.arguments] == ["region"]
    assert answer.data == "rain in the north for 2"
    assert (read.text, read.mime_type) == ("# rain in the north", "text/markdown")
    assert fixed.text == "rain in the world"
    assert said.messages[0].content.text.startswith("There is rain in the north")


async def test_what_fastmcp_fills_is_its_own():
    def who(ctx: Annotated[Context, CurrentContext()]) -> str:
        return f"{type(ctx).__name__} of who"

    @mcp.tool
    async def mine(
        ctx: Context,
        forecasts: Forecasts,
        given: Annotated[Forecasts, Depends(lambda: "by Depends")],
        who: str = Depends(who),
        maybe: Context | None = None,
    ) -> list[str]:
        return [type(ctx).__name__, str(given), who, type(maybe).__name__]

    async with asked(Container()) as client:
        (tool,) = await client.list_tools()
        answer = await client.call_tool("mine")
    assert not tool.input_schema.get("properties")
    assert answer.data == ["Context", "by Depends", "Context of who", "Context"]


@dataclass
class Note:
    text: str


class Card(BaseModel):
    name: str


async def test_a_model_is_an_argument_and_so_is_what_is_marked_as_one(container):
    container.register(
        Annotated[bytes, Label("motto")], Recipe(lambda: b"hi", SINGLETON)
    )
    container.register(Card, Recipe(lambda: Card(name="ours"), SINGLETON))

    @mcp.tool
    async def add(
        note: Note,
        motto: Annotated[bytes, Label("motto")],
        ours: Card,
        card: Annotated[Card, Field(description="Whose")],
    ) -> str:
        return f"{note.text} {motto.decode()} {ours.name} {card.name}"

    async with asked(container) as client:
        (tool,) = await client.list_tools()
        given = {"note": {"text": "a"}, "card": {"name": "bob"}}
        assert (await client.call_tool("add", given)).data == "a hi ours bob"
    assert set(tool.input_schema["properties"]) == {"note", "card"}


async def test_a_key_of_the_config_is_a_need(written):
    written.load(
        "acme.main",
        """
        from kubed import mcp
        from kubed.core import Setting, setting
        setting("greeting", str, default="hello")
        @mcp.tool
        async def greet(name: str, greeting: Setting[str]) -> str:
            return f"{greeting} {name}"
        """,
    )
    app = App("acme", file="acme.main", autoload=False)
    async with asked(app.container) as client:
        assert (await client.call_tool("greet", {"name": "bob"})).data == "hello bob"


async def test_a_function_of_every_kind_is_called_as_fastmcp_calls_it(container, made):
    """A generator is read to its end before what it uses is closed."""

    @mcp.tool
    def plain(work: Work) -> str:
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()  # it is in a thread
        return work.end

    @mcp.tool(run_in_thread=False)
    def inline(work: Work) -> str:
        asyncio.get_running_loop()
        return work.end

    @mcp.tool
    async def streamed(work: Work) -> AsyncIterator[str]:
        for _ in range(2):
            await asyncio.sleep(0)
            yield work.end

    @mcp.tool
    def listed(work: Work) -> Iterator[str]:
        yield work.end
        yield work.end

    @mcp.tool
    def wrapped(work: Work) -> Any:
        async def inner() -> str:
            return work.end

        return inner()

    async with asked(container) as client:
        for name in ("plain", "inline", "wrapped"):
            assert (await client.call_tool(name)).content[0].text == ""
        for name in ("streamed", "listed"):
            assert (await client.call_tool(name)).content[0].text == '["",""]'
    assert [each.end for each in made] == ["closed, all of it"] * 5


async def test_one_request_is_one_call_and_two_share_nothing(container, made):
    @mcp.tool
    async def work(one: Work, two: Work, ctx: Context) -> list[int]:
        await asyncio.sleep(0)
        inner = await ctx.fastmcp.call_tool("inner", {})
        return [one.number, two.number, inner.structured_content["result"]]

    @mcp.tool
    async def inner(three: Work) -> int:
        return three.number

    async with asked(container) as client:
        answers = await asyncio.gather(*[client.call_tool("work") for _ in range(20)])
    assert sorted(each.data for each in answers) == [[n, n, n] for n in range(20)]
    assert {each.end for each in made} == {"closed, all of it"}


async def test_a_call_that_is_open_around_the_client_is_not_the_requests(
    container, made
):
    @mcp.tool
    async def work(work: Work) -> int:
        return work.number

    async with asked(container) as client, container.in_call():
        mine = await container.resolve(Work)
        answers = [(await client.call_tool("work")).data for _ in range(2)]
    assert (mine.number, answers) == (0, [1, 2])


async def test_what_is_called_with_no_request_has_a_call_of_its_own(container, made):
    @mcp.tool
    async def work(work: Work) -> int:
        return work.number

    server = put_in(container, FastMCP("t"))
    await server.call_tool("work")
    await (await server.get_tool("work")).run({})
    assert [each.end for each in made] == ["closed, all of it"] * 2


async def test_what_is_open_hears_of_the_error_as_it_was_raised(container, made):
    @mcp.tool
    async def fails(work: Work) -> None:
        raise LookupError

    async with asked(container) as client:
        await client.call_tool("fails", raise_on_error=False)
    assert made[0].end == "LookupError, all of it"


async def test_a_cancelled_request_still_closes_what_it_used(container, made):
    began = asyncio.Event()

    @mcp.tool
    async def waits(work: Work) -> None:
        began.set()
        await asyncio.sleep(60)

    async with asked(container) as client:
        call = asyncio.create_task(client.call_tool("waits"))
        await began.wait()
        call.cancel()
        await asyncio.wait([call])
        async with asyncio.timeout(5):
            while "all of it" not in made[0].end:
                await asyncio.sleep(0.01)
        assert made[0].end == "CancelledError, all of it"
        assert await client.list_tools()


async def test_what_never_closes_does_not_hold_a_cancelled_request(monkeypatch, caplog):
    monkeypatch.setattr(edge, "_TO_CLOSE", 0.05)
    began = asyncio.Event()

    @asynccontextmanager
    async def stuck() -> AsyncIterator[Work]:
        try:
            yield Work(0)
        finally:
            await asyncio.sleep(60)

    container = Container()
    container.register(Work, Recipe(stuck, TRANSIENT))

    @mcp.tool
    async def waits(work: Work) -> None:
        began.set()
        await asyncio.sleep(60)

    async with asyncio.timeout(10), asked(container) as client:
        call = asyncio.create_task(client.call_tool("waits"))
        await began.wait()
        call.cancel()
        await asyncio.wait([call])
        while not caplog.records:
            await asyncio.sleep(0.01)
    said = [each.getMessage() for each in caplog.records if each.name == "kubed.mcp"]
    assert said == ["the tool waits: closing what it used took too long"]


# --- Over HTTP ------------------------------------------------------------------------


def over_http(app: Any, **options: Any) -> Client:
    def factory(**given: Any) -> httpx2.AsyncClient:
        given["transport"] = httpx2.ASGITransport(app=app)
        return httpx2.AsyncClient(**given)

    url = "http://localhost/mcp"
    transport = StreamableHttpTransport(url, httpx_client_factory=factory)
    return Client(transport, **options)


async def test_one_function_is_an_endpoint_and_a_tool(container, made):
    @api.get("/forecasts/{region}")
    @mcp.tool
    async def forecast(region: str, forecasts: Forecasts, work: Work) -> str:
        return f"{forecasts.of(region)}{work.end}"

    app = make_app(container)
    put_in(container, app.mcp())
    async with app.router.lifespan_context(app), over_http(app) as client:
        called = (await client.call_tool("forecast", {"region": "north"})).data
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost"
        ) as web:
            got = (await web.get("/forecasts/north")).json()
    assert called == got == "rain in the north"
    assert [each.end for each in made] == ["closed, all of it"] * 2


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_it_is_a_part_of_the_call_that_its_http_request_has_open(
    mode, container, made
):
    """Also in a session, whose first request is over when the next one comes."""
    seen: list[int] = []

    @mcp.tool
    async def work(work: Work) -> int:
        await asyncio.sleep(0.01)
        return work.number

    server = put_in(container, FastMCP("t")).http_app(path="/mcp")

    async def app(scope: Any, receive: Any, send: Any) -> None:
        async with container.in_call():
            number = (await container.resolve(Work)).number
            seen.append(number)
            await server(scope, receive, send)
            assert made[number].end == "" or mode == "legacy"

    async with server.lifespan(server), over_http(app, mode=mode) as client:
        answers = await asyncio.gather(*[client.call_tool("work") for _ in range(5)])
    numbers = {each.data for each in answers}
    assert len(numbers) == 5
    assert numbers <= set(seen)
    assert len(made) == len(seen)
