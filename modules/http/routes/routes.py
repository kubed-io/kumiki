"""What a route is declared with, and the record of the declared ones."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from pydantic import BaseModel

__all__ = [
    "Error",
    "NamedSchema",
    "Param",
    "Route",
    "Routes",
    "Shape",
    "check_route",
]

_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")


class NamedSchema(NamedTuple):
    """A schema given by a name, which is looked up when the document is built."""

    name: str


# A pydantic type (``list[M]`` counts), a raw JSON schema, or one looked up by name.
Shape = type | dict[str, Any] | NamedSchema


@dataclass(frozen=True)
class Param:
    """A query or header parameter of a route.

    ``schema`` is what a ``body`` takes: a model class, a type pydantic can describe or
    a JSON Schema dict.
    """

    name: str
    in_: str = "query"
    schema: Shape = str
    required: bool = False
    description: str | None = None


@dataclass(frozen=True)
class Route:
    """One declared route."""

    methods: tuple[str, ...]
    path: str
    endpoint: Callable[..., Any]
    body: Shape | None = None
    body_required: bool = True
    response: Shape | None = None
    responses: Mapping[int, tuple[str, Shape | None]] = field(default_factory=dict)
    errors: Mapping[int, str] = field(default_factory=dict)
    parameters: tuple[Param, ...] = ()
    tags: tuple[str, ...] = ()
    public: bool = False
    include_in_schema: bool = True
    mcp_tool: str | None = None
    mcp_resource: str | None = None
    media_type: str = "application/json"
    # The built-in routes answer YAML or a schema; ``mcp.route`` describes JSON answers.
    response_media_type: str = "application/json"


class Routes:
    """A server's declared routes and registered models, in declaration order."""

    def __init__(self) -> None:
        self.routes: list[Route] = []
        self.models: list[type[BaseModel]] = []
        # Counts every change to what the document is built from, the servers included,
        # so a built document knows when it is stale.
        self.version = 0

    def add(self, route: Route) -> None:
        self.routes.append(route)
        self.version += 1

    def schema(self, model: type[BaseModel]) -> None:
        self.models.append(model)
        self.version += 1


class Error(BaseModel):
    """The body of an answer a route's ``errors`` describe."""

    # What a document calls this class when another model shares its name, so not this
    # module's own.
    __module__ = "kubed.mcp.openapi"

    error: str
    detail: str | None = None


def check_route(
    routes: Routes,
    method: str | Sequence[str],
    path: str,
    parameters: Sequence[Param] = (),
) -> tuple[str, ...]:
    """The methods in upper case, of a route that ``routes`` can take.

    Raises ``ValueError`` for a method that isn't one, a route declared already, and a
    parameter that is badly placed or given twice. It records nothing.
    """
    given = [method] if isinstance(method, str) else list(method)
    if not given:
        raise ValueError("route needs at least one method")
    methods = tuple(m.upper() for m in given)
    for m in methods:
        if m not in _METHODS:
            raise ValueError(f"route method '{m}' is not one of {', '.join(_METHODS)}")
    seen: set[str] = set()
    for m in methods:
        if m in seen:
            raise ValueError(f"route {m} {path} is declared twice")
        seen.add(m)
    in_path = set(re.findall(r"{(\w+)(?::\w+)?}", path))
    named: set[tuple[str, str]] = set()
    for param in parameters:
        if param.in_ not in ("query", "header"):
            raise ValueError(
                f"parameter '{param.name}' is in '{param.in_}', not query or header"
            )
        if (param.in_, param.name) in named:
            raise ValueError(f"parameter {param.in_} '{param.name}' is declared twice")
        named.add((param.in_, param.name))
        if param.name in in_path:
            raise ValueError(f"parameter '{param.name}' is also a path parameter")
    held = {(m, r.path) for r in routes.routes for m in r.methods}
    for m in methods:
        if (m, path) in held:
            raise ValueError(f"route {m} {path} is declared twice")
    return methods
