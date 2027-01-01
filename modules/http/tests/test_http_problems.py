"""What an error is over HTTP (RULE-60, RULE-61), and what the document says of it."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from http.client import responses

import httpx2
import pytest
from fastapi import HTTPException
from openapi_spec_validator import validate
from pydantic import BaseModel
from starlette.responses import JSONResponse, StreamingResponse

from kubed.core import (
    SESSION,
    SINGLETON,
    Conflict,
    Container,
    Denied,
    Invalid,
    KubedError,
    NotFound,
    Recipe,
    SetupError,
    Unavailable,
)
from kubed.core.registry import registry
from kubed.http import api, make_app

pytestmark = pytest.mark.unit

KINDS = {
    Invalid: 422,
    Denied: 403,
    NotFound: 404,
    Conflict: 409,
    Unavailable: 503,
    KubedError: 500,
}


class Shared: ...


class Card(BaseModel):
    name: str
    password: int


class RouterGone(Unavailable):
    code = "router_gone"


@pytest.fixture(autouse=True)
def registered(monkeypatch):
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


@asynccontextmanager
async def asked(container=None, raises=False, **options):
    app = make_app(container or Container(), **options)
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=raises)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://example.com"
    ) as http:
        yield http


async def answer(error, container=None, **options):
    """The answer of an endpoint that raises ``error``."""

    @api.get("/fails")
    async def fails():
        raise error

    async with asked(container, **options) as http:
        return await http.get("/fails")


@pytest.mark.parametrize("kind", KINDS)
async def test_each_kind_has_its_status_and_no_detail(kind, caplog):
    caplog.set_level(logging.DEBUG, "kubed.http")
    got = await answer(kind("bob isn't there", detail="db.example.com"))
    assert got.headers["content-type"] == "application/problem+json"
    status = KINDS[kind]
    assert got.json() == {
        "title": responses[status],
        "status": status,
        "detail": "bob isn't there",
        "code": kind.code,
    }
    (line,) = caplog.records
    assert line.levelno == (logging.ERROR if status >= 500 else logging.DEBUG)
    assert line.exc_info[1].detail == "db.example.com"


async def test_a_kind_of_an_apps_own_is_answered_as_the_nearest_above_it():
    got = (await answer(RouterGone("no answer"))).json()
    assert (got["status"], got["code"]) == (503, "router_gone")


async def test_an_error_without_a_message_does_not_say_its_class():
    assert "detail" not in (await answer(RouterGone())).json()


async def test_a_class_can_have_its_refusal_logged(caplog):
    class Refused(Denied):
        log_level = logging.ERROR

    assert (await answer(Refused("no"))).status_code == 403
    assert [each.levelname for each in caplog.records] == ["ERROR"]


@pytest.mark.parametrize(
    "error", [SetupError("the key 'x' is missing"), ValueError("hunter2")]
)
async def test_nothing_is_said_of_a_wrong_setup_or_a_bug(error):
    got = await answer(error)
    assert got.json() == {"title": "Internal Server Error", "status": 500}


async def test_a_bug_goes_on_to_whoever_watches():
    with pytest.raises(ValueError, match="hunter2"):
        await answer(ValueError("hunter2"), raises=True)


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        ([NotFound("a"), NotFound("b")], (404, "a; b")),
        ([NotFound("a"), Unavailable("b")], (503, None)),
        ([NotFound("a"), Conflict("b")], (500, None)),
        ([NotFound("a"), ValueError("b")], (500, None)),
    ],
)
async def test_several_at_once(errors, expected, caplog):
    got = await answer(ExceptionGroup("both", errors))
    assert (got.status_code, got.json().get("detail")) == expected
    logged = bool([each for each in caplog.records if each.name == "kubed.http"])
    assert logged == (got.status_code >= 500 and ValueError not in map(type, errors))


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (NotFound("no secret 'x'"), 503),
        (Invalid("x"), 503),
        (SetupError("x"), 503),
        (HTTPException(404, "no secret 'x'"), 500),
        (KeyError("x"), 500),
    ],
)
async def test_what_is_shared_is_never_the_fault_of_who_asked(error, status):
    def shared():
        raise error

    container = Container()
    container.register(Shared, Recipe(shared, SINGLETON))

    @api.get("/agents/{name}")
    async def agent(name: str, shared: Shared): ...

    async with asked(container) as http:
        for _ in range(2):  # the second one is no other
            got = await http.get("/agents/bob")
            assert got.json() == {
                "title": responses[status],
                "status": status,
            }


async def test_a_session_can_be_about_who_asked():
    def session():
        raise HTTPException(401, "sign in")

    container = Container()
    container.provide(str, "bob")
    container.register(Shared, Recipe(session, SESSION, by=str))

    @api.get("/mine")
    async def mine(shared: Shared): ...

    async with asked(container) as http:
        assert (await http.get("/mine")).status_code == 401


async def test_fastapis_own_errors_have_the_same_form():
    @api.post("/cards/{number}")
    async def add(number: int, card: Card): ...

    @api.get("/private")
    async def private():
        raise HTTPException(401, "sign in", headers={"WWW-Authenticate": "Bearer"})

    @api.get("/theirs")
    async def theirs():
        raise HTTPException(409, {"have": 1})

    async with asked() as http:
        wrong = await http.post("/cards/x", json={"name": "a", "password": "hunter2"})
        nowhere = await http.get("/nowhere")
        private = await http.get("/private")
        theirs = await http.get("/theirs")
    got = wrong.json()
    assert (got["status"], got["code"]) == (422, "invalid")
    assert [each["loc"] for each in got["errors"]] == [
        ["path", "number"],
        ["body", "password"],
    ]
    assert got["detail"].startswith("path.number: Input should be")
    assert "hunter2" not in wrong.text
    assert nowhere.json() == {
        "title": "Not Found",
        "status": 404,
        "detail": "Not Found",
    }
    assert private.headers["www-authenticate"] == "Bearer"
    assert private.json()["detail"] == "sign in"
    assert theirs.json() == {"detail": {"have": 1}}


@pytest.mark.parametrize(("status", "lines"), [(503, 1), (404, 0)])
async def test_one_of_fastapis_is_logged_when_it_is_the_servers_fault(
    status, lines, caplog
):
    await answer(HTTPException(status, "the disk is full"))
    said = [each.getMessage() for each in caplog.records if each.name == "kubed.http"]
    assert said == [f"GET /fails was answered with {status}: the disk is full"] * lines


async def test_a_limit_of_the_body_is_still_answered_by_starlette():
    @api.post("/cards")
    async def add(card: Card): ...

    async with asked(max_body_size=5) as http:
        got = await http.post("/cards", json={"name": "a", "password": 1})
    assert got.status_code == 413


@pytest.mark.parametrize("kind", [NotFound, ValueError])
async def test_an_app_can_answer_for_itself(kind):
    def mine(request, error):
        return JSONResponse({"mine": str(error)}, 418)

    handlers = {NotFound: mine, Exception: mine}
    got = await answer(kind("x"), exception_handlers=handlers)
    assert (got.status_code, got.json()) == (418, {"mine": "x"})


async def test_an_error_in_the_middle_of_an_answer_is_raised_and_not_answered():
    @api.get("/stream")
    async def stream():
        async def parts():
            yield "begun"
            raise NotFound("the rest")

        return StreamingResponse(parts())

    async with asked(raises=True) as http:
        with pytest.raises(NotFound):
            await http.get("/stream")


async def test_the_document_says_so():
    @api.post("/cards/{number}", responses={404: {"description": "No such card"}})
    async def add(number: int, card: Card) -> Card: ...

    async with asked() as http:
        document = (await http.get("/openapi.json")).json()
        again = (await http.get("/openapi.json")).json()
    assert document == again
    validate(document)
    answers = document["paths"]["/cards/{number}"]["post"]["responses"]
    assert set(answers) == {"200", "404", "default"}  # no 422 of another form
    assert answers["default"]["content"] == {
        "application/problem+json": {
            "schema": {"$ref": "#/components/schemas/ProblemDetails"}
        }
    }
    schemas = document["components"]["schemas"]
    assert set(schemas) == {"Card", "InvalidPart", "ProblemDetails"}
    assert "code" in schemas["ProblemDetails"]["properties"]
