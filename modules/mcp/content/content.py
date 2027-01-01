"""Plugin folders, resource libraries and delivery, put on a FastMCP server.

It takes the server and a container and knows nothing of ``QuickMCP``, which calls it as
any other app can.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastmcp import FastMCP

from kubed.core import TRANSIENT, Container, Recipe

from .. import logs  # noqa: F401 - masks the URLs that the loggers of these can quote
from ..components.builtins import DeliverySettings
from ..delivery.client import Client, current
from ..delivery.delivery import (
    _RESOLVERS,
    Instructions,
    _header_prefix,
    _Resolver,
    _ResolveScope,
)
from ..delivery.gateway import _TakeThePrefix
from ..delivery.handshake import _Describe, _instructions_for
from ..delivery.show import _Show
from ..plugins.pin import _PinScope
from ..plugins.plugins import Plugins
from ..resources.libraries import _LIBRARIES, Libraries
from ..resources.seam import _open_the_seam, _ReadScopes
from ..serving.shutdown import _Stop


@dataclass(eq=False)
class Content:
    """What ``add_content`` put on a server: plugins and libraries are added to it, also
    while it serves.

    ``resolver`` finds what each request asks of the delivery. ``instructions`` is a
    function that writes the server's instructions for a request (DLV-11), or None for
    those it was built with.
    """

    plugins: Plugins
    libraries: Libraries
    resolver: _Resolver
    instructions: Instructions | None = None


def add_content(
    server: FastMCP,
    container: Container,
    *,
    delivery: DeliverySettings | None = None,
    header_prefix: str | None = None,
    stop: _Stop | None = None,
    on_core: bool = False,
) -> Content:
    """Has ``server`` serve plugins and resource libraries, each request by its delivery
    inputs, and returns what they are added to. Call it once for a server.

    ``container`` builds the libraries and the loaders, and gives ``Client``.
    ``delivery`` is the config's defaults for the inputs, and ``header_prefix`` names
    the server's own headers (DLV-16). ``stop`` ends the reads that wait (RES-21):
    without one they last as long as they asked to.

    ``on_core`` is for an app on ``kubed.core``, whose ``Edge`` opens the call of each
    request and has the one table of errors. Then a library's errors go through that, no
    call is opened here, nothing is registered, and no entry-point group is read.

    Without it the libraries installed for the server's name are imported here, so a
    broken one raises.

    Its middleware goes ahead of what the server has: what must be around it, such as
    the scope of a call, is put in front afterwards.
    """
    plugins = Plugins(server, container, installed=not on_core)
    libraries = Libraries(
        server, container, plugins, server.name, stop=stop, on_core=on_core
    )
    _LIBRARIES[server] = libraries
    resolver = _Resolver(_header_prefix(header_prefix), delivery)
    _RESOLVERS[server] = resolver
    if not on_core:
        container.register(Client, Recipe(current, TRANSIENT))
    content = Content(plugins, libraries, resolver)
    server.middleware[0:0] = [
        # The inputs resolve once per request, outside the pin, so the build key's
        # prefix is the one this request resolved.
        _ResolveScope(resolver),
        # Inside the resolution, outside everything that reads plugins.
        _PinScope(plugins),
        # Inside the pin, so the prefix it takes off is the one the pinned build
        # writes; outside ReadTheIndex and every provider, so none sees a prefix.
        _TakeThePrefix(),
        # Outside every middleware the server adds, so it adds back what any filter
        # took out of tools/list (DLV-22).
        _Show(server),
    ]
    # The same, for a resources/read alone, before FastMCP looks its address up: the
    # middleware above shares what it finds open (APP-19).
    calls = None if on_core else container
    _open_the_seam(server, _ReadScopes(calls, resolver, plugins, server))
    # Inside the resolution, so the handshake echoes and is written for this request's;
    # appended, as no other middleware needs to see it first.
    server.add_middleware(_Describe(lambda: content.instructions, plugins))
    plugins.set_instructions(
        lambda resolved: _instructions_for(
            content.instructions, server.instructions, resolved
        )
    )
    if not on_core:
        libraries.load_installed()
    return content
