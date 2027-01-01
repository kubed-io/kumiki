"""``@middleware`` and ``@instructions``: what a server has beside what a client asks
for. They record something for the container, and load no FastMCP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from kubed.core import Label, name_of, provide

C = TypeVar("C", bound=type)
F = TypeVar("F", bound=Callable[..., Any])


class McpMiddleware:
    """What each middleware is in the container under, with the name of its class as the
    label, as in ``remove(McpMiddleware, "Audit")``."""


class McpInstructions(str):
    """What the server's instructions are in the container under."""


def middleware(cls: C) -> C:
    """Registers a class as a middleware of the MCP server, such as one that extends
    FastMCP's ``Middleware``.

        @mcp.middleware
        class Audit(Middleware):
            def __init__(self, log: AuditLog): ...

    The container makes one for the server and fills in what it needs. In a module the
    first one is the outermost, as FastMCP has it, and a plugin's are inside the app's.
    An error that it raises is answered as one of a tool is.
    """
    if not isinstance(cls, type):
        raise TypeError(f"@middleware takes a class, and not {name_of(cls)}")
    return provide(symbol=Annotated[McpMiddleware, Label(cls.__name__)])(cls)


def instructions(function: F) -> F:
    """Registers a function that writes the instructions of the MCP server: the text
    that a client hands to its model before it asks for anything.

        @mcp.instructions
        def about(region: Property[str]) -> str:
            return f"Forecasts for {region}. Ask for one before you plan."

    It is called once, before the server answers, and the container fills in what it
    needs. The app's own goes before a plugin's.
    """
    if isinstance(function, type):
        raise TypeError(f"@instructions takes a function, and not {name_of(function)}")
    return provide(symbol=McpInstructions)(function)
