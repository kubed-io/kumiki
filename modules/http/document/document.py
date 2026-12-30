"""The OpenAPI 3.1 document of the routes that a server declared."""

from __future__ import annotations

import copy
import inspect
import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import yaml
from pydantic import TypeAdapter

from ..routes import Error, NamedSchema, Route, Routes

__all__ = ["ToolSchemas", "as_json", "as_yaml", "build_document"]

# A tool's schemas: its arguments', then its result's, None when it declares none.
ToolSchemas = tuple[dict[str, Any] | None, dict[str, Any] | None]

_CONVERTERS: dict[str, dict[str, Any]] = {
    "str": {"type": "string"},
    "path": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "uuid": {"type": "string", "format": "uuid"},
}
_TEMPLATE = re.compile(r"{(\w+)(?::(\w+))?}")
_ORDER = ("get", "put", "post", "delete", "options", "patch")
_COMPONENTS = "#/components/schemas/"


def _untitled(node: Any) -> Any:
    """``node`` minus its ``title`` strings, which FastMCP strips and pydantic keeps."""
    if isinstance(node, dict):
        return {
            k: _untitled(v)
            for k, v in node.items()
            if not (k == "title" and isinstance(v, str))
        }
    if isinstance(node, list):
        return [_untitled(v) for v in node]
    return node


def _repoint(node: Any) -> Any:
    """A copy of ``node`` whose ``#/$defs/`` references are component references."""
    if isinstance(node, dict):
        return {
            k: (
                _COMPONENTS + v.removeprefix("#/$defs/")
                if k == "$ref" and isinstance(v, str) and v.startswith("#/$defs/")
                else _repoint(v)
            )
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_repoint(v) for v in node]
    return node


def _refs(node: Any) -> set[str]:
    if isinstance(node, dict):
        found = {node["$ref"]} if isinstance(node.get("$ref"), str) else set()
        for value in node.values():
            found |= _refs(value)
        return found
    if isinstance(node, list):
        return set().union(*(_refs(v) for v in node)) if node else set()
    return set()


def _docstring(fn: Callable[..., Any]) -> tuple[str | None, str | None]:
    """The first line of ``fn``'s docstring and the rest of it."""
    text = inspect.getdoc(fn)
    if not text:
        return None, None
    first, _, rest = text.partition("\n")
    return first.strip() or None, rest.strip() or None


async def build_document(
    registry: Routes,
    *,
    title: str,
    version: str | None,
    description: str | None,
    license: str | None,
    servers: Sequence[Mapping[str, Any]],
    security: Mapping[str, Mapping[str, Any]],
    tool: Callable[[str], Awaitable[ToolSchemas | None]],
) -> dict[str, Any]:
    """The document of ``registry``'s routes and models.

    ``license`` is an SPDX expression and ``security`` the security schemes, by name.
    ``tool`` looks up the schemas of the tool a route names, and gives None for a tool
    it doesn't know, which is a ``ValueError``.
    """
    routes = [r for r in registry.routes if r.include_in_schema]
    inputs: list[tuple[int, str, TypeAdapter[Any]]] = []
    raw: dict[int, dict[str, Any]] = {}
    slots = 0

    async def schemas_of(route: Route, name: str) -> ToolSchemas:
        found = await tool(name)
        if found is None:
            raise ValueError(
                f"route {route.methods[0]} {route.path} names tool '{name}', "
                "which is not registered"
            )
        return found

    async def slot(route: Route | None, shape: Any, mode: str, output: bool) -> int:
        nonlocal slots
        slots += 1
        if isinstance(shape, NamedSchema) and route is not None:
            given, answered = await schemas_of(route, shape.name)
            schema = answered if output else given
            raw[slots] = copy.deepcopy(schema) if schema else {}
        elif isinstance(shape, dict):
            raw[slots] = copy.deepcopy(shape)
        else:
            inputs.append((slots, mode, TypeAdapter(shape)))
        return slots

    plans = []
    for route in routes:
        if route.mcp_tool is not None:
            await schemas_of(route, route.mcp_tool)
        plan: dict[str, Any] = {
            "route": route,
            "body": None
            if route.body is None
            else await slot(route, route.body, "validation", False),
            "response": None
            if route.response is None
            else await slot(route, route.response, "serialization", True),
            "responses": {
                code: (
                    text,
                    None
                    if shape is None
                    else await slot(route, shape, "serialization", True),
                )
                for code, (text, shape) in route.responses.items()
            },
            "parameters": [
                (param, await slot(route, param.schema, "validation", False))
                for param in route.parameters
            ],
        }
        plans.append(plan)
    error = await slot(None, Error, "serialization", True)
    for model in registry.models:
        await slot(None, model, "serialization", True)

    keyed, defs = TypeAdapter.json_schemas(inputs, ref_template=_COMPONENTS + "{model}")
    schemas: dict[str, dict[str, Any]] = dict(defs.get("$defs", {}))
    shape_of = {key: schema for (key, _), schema in keyed.items()}

    def lift(schema: dict[str, Any]) -> dict[str, Any]:
        schema = dict(schema)
        for name, sub in schema.pop("$defs", {}).items():
            sub = _repoint(sub)
            if name in schemas and _untitled(schemas[name]) != _untitled(sub):
                raise ValueError(f"schema {name} is defined twice")
            schemas.setdefault(name, sub)
        return _repoint(schema)

    for key in sorted(raw):
        shape_of[key] = lift(raw[key])

    info: dict[str, Any] = {"title": title, "version": version}
    if description:
        info["description"] = description
    if license:
        info["license"] = {"name": license, "identifier": license}
    doc: dict[str, Any] = {"openapi": "3.1.0", "info": info}
    if servers:
        doc["servers"] = copy.deepcopy(servers)

    paths: dict[str, dict[str, Any]] = {}
    ids: dict[str, tuple[str, str]] = {}
    for plan in plans:
        route: Route = plan["route"]
        written = _TEMPLATE.sub(lambda m: "{" + m.group(1) + "}", route.path)
        summary, details = _docstring(route.endpoint)
        for method in route.methods:
            op_id = route.endpoint.__name__
            if len(route.methods) > 1:
                op_id = f"{op_id}_{method.lower()}"
            if op_id in ids:
                before = ids[op_id]
                raise ValueError(
                    f"operationId {op_id} is used twice: by {before[0]} "
                    f"{before[1]} "
                    f"and {method} {route.path}"
                )
            ids[op_id] = (method, route.path)
            op: dict[str, Any] = {"operationId": op_id}
            if summary:
                op["summary"] = summary
            if details:
                op["description"] = details
            if route.tags:
                op["tags"] = list(route.tags)
            if route.mcp_tool is not None:
                op["x-mcp-tool"] = route.mcp_tool
            if route.mcp_resource is not None:
                op["x-mcp-resource"] = route.mcp_resource
            params = [
                {
                    "name": name,
                    "in": "path",
                    "required": True,
                    "schema": dict(_CONVERTERS.get(conv or "str", _CONVERTERS["str"])),
                }
                for name, conv in _TEMPLATE.findall(route.path)
            ]
            for param, key in plan["parameters"]:
                entry: dict[str, Any] = {
                    "name": param.name,
                    "in": param.in_,
                    "required": param.required,
                }
                if param.description:
                    entry["description"] = param.description
                entry["schema"] = shape_of[key]
                params.append(entry)
            if params:
                op["parameters"] = params
            if plan["body"] is not None:
                op["requestBody"] = {
                    "required": route.body_required,
                    "content": {route.media_type: {"schema": shape_of[plan["body"]]}},
                }
            responses: dict[int, dict[str, Any]] = {}
            if plan["response"] is not None or not route.responses:
                responses[200] = {"description": summary or "OK"}
                if plan["response"] is not None:
                    responses[200]["content"] = {
                        route.response_media_type: {
                            "schema": shape_of[plan["response"]]
                        }
                    }
            for code, (text, key) in plan["responses"].items():
                responses[code] = {"description": text}
                if key is not None:
                    responses[code]["content"] = {_JSON: {"schema": shape_of[key]}}
            for code, text in route.errors.items():
                responses[code] = {
                    "description": text,
                    "content": {_JSON: {"schema": shape_of[error]}},
                }
            op["responses"] = {str(c): responses[c] for c in sorted(responses)}
            if security:
                op["security"] = (
                    [] if route.public else [{name: []} for name in security]
                )
            paths.setdefault(written, {})[method.lower()] = op
    doc["paths"] = {
        path: {m: item[m] for m in _ORDER if m in item}
        for path, item in sorted(paths.items())
    }
    components: dict[str, Any] = {"schemas": dict(sorted(schemas.items()))}
    if security:
        components["securitySchemes"] = security
    else:
        doc["security"] = []
    doc["components"] = components
    for ref in sorted(_refs(doc)):
        if ref.startswith(_COMPONENTS):
            name = ref.removeprefix(_COMPONENTS)
            if name not in schemas:
                raise ValueError(f"schema {name} is referenced but not defined")
    return doc


_JSON = "application/json"


def as_yaml(doc: dict[str, Any]) -> str:
    """The document as YAML, in the order it was built."""
    return yaml.safe_dump(doc, sort_keys=False, width=100, allow_unicode=True)


def as_json(doc: dict[str, Any]) -> str:
    """The document as JSON, with a trailing newline."""
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
