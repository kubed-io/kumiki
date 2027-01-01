"""``@tool``, ``@resource`` and ``@prompt``: they record a function, and load neither
FastMCP nor pydantic."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar, overload

from kubed.core import place_of, record

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class McpTool:
    """What a client calls by ``name``.

    It is in the container under that name, as in ``container.names(McpTool)``. So a
    plugin's counts where that is loaded, the app's own replaces it, and
    ``remove(McpTool, "forecast")`` or ``move`` are as for anything else.
    """

    name: str
    function: Callable[..., Any]
    # FastMCP's own, such as title and annotations.
    options: dict[str, Any]


@dataclass(frozen=True)
class McpResource:
    """What a client reads by ``uri``, which can have parameters in it. It is in the
    container under that, as in ``remove(McpResource, "forecast://{region}")``."""

    uri: str
    function: Callable[..., Any]
    options: dict[str, Any]


@dataclass(frozen=True)
class McpPrompt:
    """What a client asks for by ``name``, to hand it to a model. It is in the container
    under that name."""

    name: str
    function: Callable[..., Any]
    options: dict[str, Any]


@overload
def tool(function: F, /) -> F: ...
@overload
def tool(name: str | None = None, /, **options: Any) -> Callable[[F], F]: ...
def tool(given: Any = None, /, **options: Any) -> Any:
    """Registers a function as a tool, which has its name unless another is given.

        @mcp.tool
        async def forecast(region: str, forecasts: Forecasts) -> str: ...

    What the container provides is filled in, and is no part of the schema. Every other
    parameter is an argument, as FastMCP reads it. ``options`` are those of FastMCP's
    ``server.tool``. The function is returned unchanged.
    """
    return _named(McpTool, given, options)


@overload
def prompt(function: F, /) -> F: ...
@overload
def prompt(name: str | None = None, /, **options: Any) -> Callable[[F], F]: ...
def prompt(given: Any = None, /, **options: Any) -> Any:
    """Registers a function as a prompt, in the way that ``@tool`` does. ``options`` are
    those of FastMCP's ``server.prompt``."""
    return _named(McpPrompt, given, options)


def resource(uri: str, /, **options: Any) -> Callable[[F], F]:
    """Registers a function as what is read at ``uri``. Each ``{name}`` in that is a
    parameter of the function. ``options`` are those of FastMCP's ``server.resource``,
    where ``name`` is what a person sees."""
    if not isinstance(uri, str):
        raise TypeError('@resource needs a URI, as in @resource("forecast://{region}")')

    def made(function: F) -> F:
        _record(McpResource(uri, function, options), uri, function)
        return function

    return made


def _named(kind: type[McpTool | McpPrompt], given: Any, options: dict[str, Any]) -> Any:
    name = options.pop("name", None)
    if isinstance(given, str):
        if name is not None:
            raise TypeError(f"it has two names: {given!r} and {name!r}")
        name = given

    def made(function: F) -> F:
        label = name or getattr(function, "__name__", "")
        if label == "<lambda>":
            raise TypeError(
                "a lambda needs a name, as in tool('double')(lambda x: ...)"
            )
        _record(kind(label, function, options), label, function)
        return function

    return made if given is None or isinstance(given, str) else made(given)


def _record(thing: object, label: str, function: Any) -> None:
    if isinstance(function, type):
        raise TypeError(f"{place_of(function)} is a class, and no function")
    record(thing, label, function)
