"""``Assembling``: the MCP server while something can still be put in it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from ..delivery.delivery import _Resolver
    from ..plugins.plugins import Plugins
    from ..resources.libraries import Libraries
    from .folders import Folders


@dataclass(frozen=True)
class Assembling:
    """What the hooks ``mcp:assembling`` are handed. FastMCP's own server has every
    tool, resource and prompt, its middlewares and its instructions, and doesn't answer
    yet. They are called once for a server, over HTTP and on standard input alike.

        @hook("mcp:assembling")
        def more(it: mcp.Assembling, apps: Apps):
            for each in apps.tools:
                it.server.add_tool(made_of(each))

    It is for what is known only when the app runs, and for what FastMCP can do and no
    decorator has. What is known while the code is written has one.

    ``plugins``, ``libraries`` and ``delivery`` are put in the server when a hook first
    uses them, so look at one only if there is something to put in it.
    """

    server: FastMCP
    _folders: Folders = field(default=None, repr=False)  # type: ignore[assignment]

    @property
    def plugins(self) -> Plugins:
        """The folders for coding agents: ``it.plugins.add(folder)``. Who uses it at all
        has said that there can be some later, which the need ``mcp.Plugins`` is for."""
        return self._folders.plugins

    @property
    def libraries(self) -> Libraries:
        """The resource libraries: ``it.libraries.add(flows)``, with an object."""
        return self._folders.libraries

    @property
    def delivery(self) -> _Resolver:
        """How a request says what it wants to be given. With
        ``it.delivery.header_prefix = "Acme"`` the header ``Acme-Via`` is read before
        ``X-MCP-Via``. ``default`` is a function from a client's info to its defaults,
        and ``clients`` are those that are known by name. What an operator sets is the
        key ``delivery`` of the config."""
        return self._folders.delivery
