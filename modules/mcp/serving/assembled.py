"""One server of FastMCP with all that an app has for it, whatever it is served on."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated, Any

from kubed.core import Hooks, Label, name_of, place_of
from kubed.core.errors import Miswired
from kubed.core.registry.access import access_of

from ..tools.kinds import Prompt, Resource, Template, Tool
from ..tools.server import put_in
from .assembling import Assembling
from .folders import Folders
from .parts import McpInstructions, McpMiddleware

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from kubed.core import Container


async def assembled(
    container: Container, server: FastMCP, *, checked: bool = False
) -> bool:
    """Fills ``server`` and calls the hooks ``mcp:assembling``. It says
    whether there is anything in it to ask for: a hook may have had nothing to put in.
    ``checked`` is that of ``put_in``."""
    # FastMCP sets a level of its own when it is imported, over the one of the settings.
    logging.getLogger("fastmcp").setLevel(logging.NOTSET)
    theirs = len(server.providers)
    put_in(container, server, checked=checked)
    folders = await container.get(Folders)
    folders.begin(server)
    for name in _in_order(container):
        each = await container.get(McpMiddleware, name)
        if not callable(each):
            raise Miswired(f"{name_of(type(each))} is no middleware of FastMCP's")
        server.add_middleware(each)  # type: ignore[arg-type]
    if container.knows(McpInstructions):
        said = await container.get(McpInstructions)
        if callable(said):
            folders.content.instructions = said
        else:
            server.instructions = said
    await folders.put_in()
    hooks = await container.get(Hooks)
    await hooks.run("mcp:assembling", Assembling(server, folders))
    await folders.get_ready()
    own = server.local_provider
    there = [
        *await own.list_tools(),
        *await own.list_resources(),
        *await own.list_resource_templates(),
        *await own.list_prompts(),
    ]
    for each in there:
        _check_marks(each)
    return bool(there) or len(server.providers) > theirs


def _check_marks(component: Any) -> None:
    """FastMCP calls what it was given itself, and knows no mark. So one that a hook
    gave it would be for everybody."""
    function = getattr(component, "fn", None)
    if isinstance(component, (Tool, Resource, Template, Prompt)):
        return
    if access_of(function) is not None:
        raise Miswired(
            f"{component.name} was given to FastMCP by a hook, which doesn't hear "
            f"@requires or @public: {place_of(function)}. Register it with @mcp.tool, "
            "@mcp.resource or @mcp.prompt"
        )


def _in_order(container: Container) -> list[str]:
    """The middlewares, the outermost first: the app's, and then the modules'."""
    own = container.meanings.apps_own(McpMiddleware)
    names = container.names(McpMiddleware)
    return sorted(names, key=lambda n: Annotated[McpMiddleware, Label(n)] not in own)
