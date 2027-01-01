"""``Assembling``: the moment when something can still be put in the MCP server."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp import FastMCP


@dataclass(frozen=True)
class Assembling:
    """FastMCP's own server has every tool, resource and prompt, its middlewares and its
    instructions, and doesn't answer yet. It is told once for a server, over HTTP and on
    standard input alike.

        @hook(mcp.Assembling)
        def more(it: mcp.Assembling, apps: Property[Apps]):
            for each in apps.tools:
                it.server.add_tool(made_of(each))

    It is for what is known only when the app runs, and for what FastMCP can do and no
    decorator has. What is known while the code is written has one.
    """

    server: FastMCP
