"""The OpenAPI document of declared routes, built with no server."""

from __future__ import annotations

import json
from typing import Any

import pytest
import yaml
from openapi_spec_validator import validate
from pydantic import BaseModel, create_model

from kubed.http import (
    NamedSchema,
    Route,
    Routes,
    as_json,
    as_yaml,
    build_document,
    check_route,
)
from kubed.http.answers import (
    ComponentFailed,
    HealthConfig,
    Readiness,
    Ready,
    Started,
    health_model,
)

pytestmark = pytest.mark.unit


class Saved(BaseModel):
    name: str


async def save_flow(request: Any) -> None:
    """Save a flow."""


async def _tool(name: str) -> tuple[dict[str, Any], None] | None:
    given = {"type": "object", "properties": {"css": {"type": "string"}}}
    return (given, None) if name == "click" else None


async def _built(routes: Routes) -> dict[str, Any]:
    doc = await build_document(
        routes,
        title="t",
        version="1.2.3",
        description="Flows.",
        license="MIT",
        servers=[{"url": "https://example.com"}],
        security={"bearer": {"type": "http", "scheme": "bearer"}},
        tool=_tool,
    )
    validate(doc)
    return doc


def _routes(**fields: Any) -> Routes:
    routes = Routes()
    methods = check_route(routes, "put", "/flows/{name}")
    routes.add(Route(methods, "/flows/{name}", save_flow, **fields))
    return routes


def test_a_declaration_is_checked_against_the_declared_routes() -> None:
    assert check_route(Routes(), ["get", "post"], "/x") == ("GET", "POST")
    with pytest.raises(
        ValueError, match=r"route PUT /flows/\{name\} is declared twice"
    ):
        check_route(_routes(), "PUT", "/flows/{name}")


async def test_a_document_is_built_from_the_routes_and_what_it_is_given() -> None:
    doc = await _built(_routes(body=NamedSchema("click"), response=Saved))
    assert doc["info"] == {
        "title": "t",
        "version": "1.2.3",
        "description": "Flows.",
        "license": {"name": "MIT", "identifier": "MIT"},
    }
    assert doc["servers"] == [{"url": "https://example.com"}]
    put = doc["paths"]["/flows/{name}"]["put"]
    assert (put["operationId"], put["summary"]) == ("save_flow", "Save a flow.")
    assert put["security"] == [{"bearer": []}]
    body = put["requestBody"]["content"]["application/json"]["schema"]
    assert body["properties"] == {"css": {"type": "string"}}
    assert "Saved" in doc["components"]["schemas"]
    assert yaml.safe_load(as_yaml(doc)) == json.loads(as_json(doc)) == doc


async def test_a_tool_that_is_not_known_fails_the_build() -> None:
    with pytest.raises(ValueError, match="names tool 'nope', which is not registered"):
        await _built(_routes(body=NamedSchema("nope")))


async def test_an_apps_model_of_the_same_name_changes_no_schemas_name() -> None:
    """Both are then called by their modules, and an app may have committed its document."""
    routes = _routes(errors={404: "No such flow."})
    ours = [Started, Ready, Readiness, HealthConfig, ComponentFailed, health_model({})]
    for model in ours:
        routes.schema(model)
    for name in ("Error", "HealthComponents", *(model.__name__ for model in ours)):
        routes.schema(create_model(name, __module__="app", mine=(int, ...)))
    names = set((await _built(routes))["components"]["schemas"])
    assert {name for name in names if name.startswith("kubed")} == {
        "kubed__mcp__components__Readiness",
        "kubed__mcp__health__ComponentFailed",
        "kubed__mcp__health__Health",
        "kubed__mcp__health__HealthComponents",
        "kubed__mcp__health__HealthConfig",
        "kubed__mcp__health__Ready",
        "kubed__mcp__health__Started",
        "kubed__mcp__openapi__Error",
    }
