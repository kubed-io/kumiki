"""One server of FastMCP with all that an app has for it, whatever it is served on."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated

from kubed.core import Label, name_of
from kubed.core.errors import Miswired

from ..tools.records import McpPrompt, McpResource, McpTool
from ..tools.server import put_in
from .assembling import Assembling
from .folders import Folders
from .parts import McpInstructions, McpMiddleware

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from kubed.core import Container


async def assembled(container: Container, server: FastMCP) -> bool:
    """Fills ``server`` and tells ``Assembling``. It says whether there is anything in
    it to ask for: a hook may have had nothing to put in."""
    # FastMCP sets a level of its own when it is imported, over the one of the settings.
    logging.getLogger("fastmcp").setLevel(logging.NOTSET)
    theirs = len(server.providers)
    put_in(container, server)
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
    await container.tell(Assembling(server, folders))
    await folders.get_ready()
    if any(container.names(kind) for kind in (McpTool, McpResource, McpPrompt)):
        return True
    own = server.local_provider
    return len(server.providers) > theirs or any(
        [
            await own.list_tools(),
            await own.list_resources(),
            await own.list_resource_templates(),
            await own.list_prompts(),
        ]
    )


def _in_order(container: Container) -> list[str]:
    """The middlewares, the outermost first: the app's, and then the modules'."""
    own = container.meanings.apps_own(McpMiddleware)
    names = container.names(McpMiddleware)
    return sorted(names, key=lambda n: Annotated[McpMiddleware, Label(n)] not in own)
