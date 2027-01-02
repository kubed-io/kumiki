"""The OpenAPI document of an app that checks who asks: what is closed in it."""

from __future__ import annotations

import pytest
from an_issuer import issuer_fixture  # noqa: F401
from openapi_spec_validator import validate

pytestmark = pytest.mark.unit

TOKEN = "0123456789abcdef0123456789abcdef"

ALL = """
from typing import Any
from fastapi import Security
from fastapi.security import APIKeyHeader

@api.get("/me")
async def me(): ...
@api.get("/open")
@public
async def opened(): ...
@api.post("/open")
@requires("editor", "writer")
async def closed(): ...
@api.delete("/wipe/{n:int}")
@requires(admin=True)
async def wipe(n: int): ...
@api.get("/own", responses={401: {"description": "mine"}})
async def own(key: Annotated[str, Security(APIKeyHeader(name="X-Key"))]): ...

inner = APIRouter()
@inner.get("/one")
async def one(): ...
@inner.get("/two")
@requires("editor")
async def two(): ...
outer = APIRouter()
outer.include_router(inner, prefix="/inner")
@outer.get("/three")
async def three(): ...

@hook("http:assembling")
def more(http: Assembling):
    http.app.include_router(outer, prefix="/closed")
    http.app.include_router(public(APIRouter(routes=[*inner.routes])), prefix="/public")
"""

CLOSED = ["/me", "/own", "/closed/inner/one", "/closed/inner/two", "/closed/three", "/public/two"]  # fmt: skip


def _document(http):
    document = http.get("/openapi.json").json()
    validate(document)
    assert http.get("/openapi.json").json() == document  # also the second time
    return document


def test_each_that_is_closed_says_so(app_of, served):
    app, _ = app_of(ALL)
    with served(app, "--auth-token", TOKEN) as http:
        document = _document(http)
        paths = document["paths"]
        for path in CLOSED:
            its = paths[path]["get"]
            assert all("bearer" in each for each in its["security"]), path
            assert "401" in its["responses"]
            assert http.get(path).status_code == 401, path
        for path in ("/open", "/public/one"):
            its = paths[path]["get"]
            assert "security" not in its and "401" not in its["responses"], path
            assert http.get(path).status_code == 200, path
    schemes = document["components"]["securitySchemes"]
    assert schemes["bearer"] == {"type": "http", "scheme": "bearer"}
    said = paths["/open"]["post"]["responses"]["403"]
    assert said["description"] == "It needs one of the roles editor, writer."
    assert "application/problem+json" in said["content"]
    said = paths["/wipe/{n}"]["delete"]["responses"]["403"]["description"]
    assert said == "It needs an admin."
    assert "403" in paths["/public/two"]["get"]["responses"]
    assert "403" not in paths["/me"]["get"]["responses"]
    own = paths["/own"]["get"]
    assert own["security"] == [{"bearer": [], "APIKeyHeader": []}]
    assert own["responses"]["401"]["description"] == "mine"


def test_it_says_nothing_while_nobody_is_checked(app_of, served):
    app, _ = app_of(ALL)
    with served(app) as http:
        document = _document(http)
    assert "bearer" not in document["components"]["securitySchemes"]
    assert "security" not in document["paths"]["/me"]["get"]
    assert "401" not in document["paths"]["/me"]["get"]["responses"]


@pytest.mark.parametrize(
    ("words", "schemes"),
    [
        ([], {"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}),
        (
            ["--oidc-header", "X-Gate-Jwt", "--auth-token", TOKEN],
            {
                "bearer": {"type": "http", "scheme": "bearer"},
                "jwt": {"type": "apiKey", "in": "header", "name": "X-Gate-Jwt"},
            },
        ),
    ],
)
def test_it_says_how_with_an_issuer(app_of, served, issuer, words, schemes):
    app, _ = app_of('@api.get("/me")\nasync def me(): ...')
    with served(app, *issuer.words, *words) as http:
        document = _document(http)
    assert document["components"]["securitySchemes"] == schemes
    its = document["paths"]["/me"]["get"]["security"]
    assert its == [{name: []} for name in schemes]
    assert issuer.asked == []


def test_an_app_with_a_way_of_its_own_says_that_it_is_closed(app_of, served):
    app, _ = app_of(
        """
        @api.sign_in
        def who(asked): return None
        @api.get("/me")
        async def me(): ...
        """
    )
    with served(app) as http:
        its = _document(http)["paths"]["/me"]["get"]
    assert "401" in its["responses"] and "security" not in its


def test_a_route_that_comes_later_is_said_too(app_of, served):
    app, _ = app_of(
        """
        @hook("http:assembling")
        def more(http: Assembling):
            http.app.openapi()
            http.app.add_api_route("/late", lambda: "in")
        """
    )
    with served(app, "--auth-token", TOKEN) as http:
        its = _document(http)["paths"]["/late"]["get"]
    assert its["security"] == [{"bearer": []}]
