"""Endpoints on FastAPI's own app, with what they need filled in by the container."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any

import httpx2
import pytest
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import StreamingResponse

from kubed.core import SINGLETON, TRANSIENT, Container, Label, Recipe
from kubed.http import get, make_app, post
from kubed.http.endpoints import endpoints

pytestmark = pytest.mark.unit


class Card(BaseModel):
    name: str
    status: str


class Agents:
    async def card(self, name: str, status: str) -> Card:
        return Card(name=name, status=status)


class Work:
    """Lives for one request."""

    def __init__(self) -> None:
        self.open = True


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    monkeypatch.setattr(endpoints, "ENDPOINTS", [])
    return endpoints.ENDPOINTS


@pytest.fixture
def container() -> Container:
    c = Container()
    c.register(Agents, Recipe(Agents, SINGLETON))
    return c


def _client(container: Container) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=make_app(container))
    return httpx2.AsyncClient(transport=transport, base_url="http://example.com")


async def test_a_need_is_filled_in_and_the_rest_comes_from_the_request(container):
    @get("/agents/{name}")
    async def agent(name: str, agents: Agents, status: str = "all") -> Card:
        """One agent's card."""
        return await agents.card(name, status)

    async with _client(container) as http:
        answer = await http.get("/agents/bob", params={"status": "online"})
        document = (await http.get("/openapi.json")).json()

    assert answer.json() == {"name": "bob", "status": "online"}
    described = document["paths"]["/agents/{name}"]["get"]
    assert [p["name"] for p in described["parameters"]] == ["name", "status"]
    assert described["description"] == "One agent's card."


async def test_a_wrong_body_is_refused_before_anything_is_built(container):
    @post("/agents", status_code=201)
    async def add(card: Card, agents: Agents) -> Card:
        return card

    async with _client(container) as http:
        good = await http.post("/agents", json={"name": "bob", "status": "all"})
        bad = await http.post("/agents", json={"name": "bob"})

    assert (good.status_code, bad.status_code) == (201, 422)


async def test_making_the_app_builds_nothing(container):
    @get("/agents")
    async def agents(agents: Agents) -> None: ...

    make_app(container)
    assert Agents not in container.built


async def test_an_endpoint_that_is_not_async_is_filled_in_too(container):
    @get("/plain")
    def plain(agents: Agents) -> str:
        return type(agents).__name__

    async with _client(container) as http:
        assert (await http.get("/plain")).json() == "Agents"


async def test_a_label_is_asked_for_as_anywhere_else(container):
    container.register(Annotated[str, Label("motto")], Recipe(lambda: "hi", SINGLETON))

    @get("/motto")
    async def motto(motto: Annotated[str, Label("motto")]) -> str:
        return motto

    async with _client(container) as http:
        assert (await http.get("/motto")).json() == "hi"


async def test_what_lives_for_a_request_is_open_until_the_stream_ends(container):
    made: list[Work] = []

    async def work() -> AsyncIterator[Work]:
        made.append(Work())
        yield made[-1]
        made[-1].open = False

    from contextlib import asynccontextmanager

    container.register(Work, Recipe(asynccontextmanager(work), TRANSIENT))

    @get("/stream")
    async def stream(work: Work, again: Work) -> StreamingResponse:
        async def parts() -> AsyncIterator[str]:
            yield f"{work.open} "
            yield f"{work is again}"

        return StreamingResponse(parts())

    async with _client(container) as http:
        answers = [(await http.get("/stream")).text for _ in range(2)]

    assert answers == ["True True", "True True"]
    assert len(made) == 2 and not any(each.open for each in made)


async def test_one_that_yields_streams_what_it_yields(container):
    @get("/cards")
    async def cards(agents: Agents) -> AsyncIterator[Card]:
        yield await agents.card("bob", "all")
        yield await agents.card("eve", "all")

    @get("/names")
    def names(agents: Agents) -> Iterator[Card]:
        yield Card(name="bob", status="all")

    async with _client(container) as http:
        assert len((await http.get("/cards")).text.split()) == 2
        assert '"bob"' in (await http.get("/names")).text


async def test_the_raw_request_is_there_for_whoever_names_it(container):
    @get("/raw")
    async def raw(request: Request, agents: Agents) -> str:
        return request.headers["x-who"]

    async with _client(container) as http:
        assert (await http.get("/raw", headers={"x-who": "bob"})).json() == "bob"


def test_two_on_one_method_and_path_are_refused_by_name(container):
    @get("/same")
    async def one() -> None: ...

    @get("/same")
    async def two() -> None: ...

    with pytest.raises(ValueError, match=r"GET /same is registered twice.*one.*two"):
        make_app(container)


def test_a_type_that_nothing_provides_names_the_endpoint():
    @get("/agents")
    async def lost(agents: Agents) -> None: ...

    with pytest.raises(Exception) as failed:
        make_app(Container())
    assert "GET /agents" in "".join(failed.value.__notes__)


def test_registering_an_endpoint_loads_no_fastapi():
    code = (
        "import sys\nfrom kubed.http import get\n"
        "@get('/x')\nasync def x(): ...\n"
        "assert not {'fastapi', 'starlette'} & set(sys.modules), sys.modules.keys()"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
