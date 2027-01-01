"""Endpoints on FastAPI's own app, with what they need filled in by the container."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Annotated

import httpx2
import pytest
from fastapi import Depends
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import StreamingResponse

from kubed.core import SINGLETON, TRANSIENT, Container, Label, Recipe
from kubed.core.registry import registry
from kubed.http import api, make_app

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
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


@pytest.fixture
def container() -> Container:
    c = Container()
    c.register(Agents, Recipe(Agents, SINGLETON))
    return c


def _client(container: Container) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=make_app(container))
    return httpx2.AsyncClient(transport=transport, base_url="http://example.com")


async def test_a_need_is_filled_in_and_the_rest_comes_from_the_request(container):
    @api.get("/agents/{name}")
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
    @api.post("/agents", status_code=201)
    async def add(card: Card, agents: Agents) -> Card:
        return card

    async with _client(container) as http:
        good = await http.post("/agents", json={"name": "bob", "status": "all"})
        bad = await http.post("/agents", json={"name": "bob"})

    assert (good.status_code, bad.status_code) == (201, 422)


async def test_making_the_app_builds_nothing(container):
    @api.get("/agents")
    async def agents(agents: Agents) -> None: ...

    make_app(container)
    assert Agents not in container.built


async def test_an_endpoint_that_is_not_async_is_filled_in_too(container):
    @api.get("/plain")
    def plain(agents: Agents) -> str:
        return type(agents).__name__

    async with _client(container) as http:
        assert (await http.get("/plain")).json() == "Agents"


async def test_a_label_is_asked_for_as_anywhere_else(container):
    container.register(Annotated[str, Label("motto")], Recipe(lambda: "hi", SINGLETON))

    @api.get("/motto")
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

    @api.get("/stream")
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
    @api.get("/cards")
    async def cards(agents: Agents) -> AsyncIterator[Card]:
        yield await agents.card("bob", "all")
        yield await agents.card("eve", "all")

    @api.get("/names")
    def names(agents: Agents) -> Iterator[Card]:
        yield Card(name="bob", status="all")

    async with _client(container) as http:
        assert len((await http.get("/cards")).text.split()) == 2
        assert '"bob"' in (await http.get("/names")).text


async def test_the_raw_request_is_there_for_whoever_names_it(container):
    @api.get("/raw")
    async def raw(request: Request, agents: Agents) -> str:
        return request.headers["x-who"]

    async with _client(container) as http:
        assert (await http.get("/raw", headers={"x-who": "bob"})).json() == "bob"


def test_two_on_one_method_and_path_are_refused_by_name(container):
    @api.get("/same")
    async def one() -> None: ...

    @api.get("/same")
    async def two() -> None: ...

    with pytest.raises(
        LookupError, match=r"fills Endpoint labelled 'GET /same'.*one.*two"
    ):
        make_app(container)


def test_a_type_that_nothing_provides_names_the_endpoint():
    @api.get("/agents")
    async def lost(client: Client) -> None: ...

    with pytest.raises(Exception) as failed:
        make_app(Container())
    assert "GET /agents" in "".join(failed.value.__notes__)


class Client:
    """Isn't built by itself: nothing gives it a host."""

    def __init__(self, host: str) -> None: ...


class Roster:
    """Nobody registers it, and it is built (RULE-32)."""

    def __init__(self, agents: Agents) -> None:
        self.agents = agents


@dataclass
class Note:
    text: str
    urgent: bool = False


async def test_a_class_that_nobody_registered_is_a_need_and_a_body_is_a_body():
    """A model and a dataclass of plain values stay the request's."""

    @api.post("/cards")
    async def cards(card: Card, roster: Roster) -> Card:
        return await roster.agents.card(card.name, "added")

    @api.post("/notes")
    async def notes(note: Note, roster: Roster) -> str:
        return f"{note.text} {note.urgent} {type(roster).__name__}"

    @api.post("/both")
    async def both(request: Request, card: Card, note: Note, roster: Roster) -> str:
        return f"{request.method} {card.name} {note.text} {type(roster).__name__}"

    container = Container()
    card = {"name": "bob", "status": "all"}
    async with _client(container) as http:
        made = await http.post("/cards", json=card)
        note = await http.post("/notes", json={"text": "hi", "urgent": True})
        two = await http.post("/both", json={"card": card, "note": {"text": "hi"}})
        wrong = await http.post("/notes", json={"urgent": True})
        document = (await http.get("/openapi.json")).json()

    assert made.json() == {"name": "bob", "status": "added"}
    assert note.json() == "hi True Roster"
    assert two.json() == "POST bob hi Roster"
    assert wrong.status_code == 422
    assert Roster in container.built
    assert not {"Roster", "Agents"} & set(document["components"]["schemas"])


def named(who: str) -> Roster:
    roster = Roster(Agents())
    roster.who = who
    return roster


async def test_what_is_marked_as_the_requests_stays_fastapis():
    """FastAPI builds it by the function that it was given, or reads it."""

    @api.get("/who")
    async def who(roster: Annotated[Roster, Depends(named)], agents: Agents) -> str:
        return roster.who

    async with _client(Container()) as http:
        assert (await http.get("/who", params={"who": "bob"})).json() == "bob"


async def test_a_need_that_may_be_none_is_filled_when_it_can_be(container):
    @api.get("/maybe")
    async def maybe(agents: Agents | None = None, name: str | None = None) -> str:
        return f"{type(agents).__name__} {name}"

    async with _client(container) as http:
        assert (await http.get("/maybe", params={"name": "bob"})).json() == "Agents bob"


def test_registering_an_endpoint_loads_no_fastapi_and_no_pydantic():
    code = (
        "import sys\nfrom kubed.http import api\n"
        "@api.get('/x')\nasync def x(): ...\n"
        "assert not {'fastapi', 'starlette', 'pydantic'} & set(sys.modules), sys.modules.keys()"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
