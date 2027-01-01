"""MCP inside the app of ``kubed-http``: FastAPI's own ``app.mcp()``, at ``/mcp``."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import fastmcp

from kubed.core import quiet
from kubed.core.errors import Miswired
from kubed.http.auth.guard import refuses_itself
from kubed.server.stop import Stop

from .assembled import assembled
from .shutdown import _EndListens
from .signed import ByTheGuard

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

PATH = "/mcp"


async def put_inside(
    container: Container,
    app: FastAPI,
    public_url: str | None,
    allowed_hosts: Sequence[str] = (),
    allowed_origins: Sequence[str] = (),
    *,
    checked: bool = False,
) -> Stop | None:
    """Puts MCP in ``app``, and gives what ends the streams that a client listens on,
    once it is told that the app stops. None when there was nothing to put in.
    ``checked`` is whether the app's guard says who asks."""
    quiet("mcp.server.streamable_http_manager", at_debug=True)  # it has no sessions
    router = app.router
    routes, lifespan = [*router.routes], router.lifespan_context
    auth: dict[str, Any] = {"auth": ByTheGuard()} if checked else {}
    with _reached_as(public_url, allowed_hosts, allowed_origins):
        try:
            server = app.mcp(PATH, **auth)
        except ValueError as error:  # the app has an endpoint there
            raise Miswired(f"MCP is served at {PATH}: {error}") from error
    its = router.routes[len(routes) :]
    for each in its if checked else ():
        if getattr(each, "path", "") == PATH:
            refuses_itself(each)
    served = await assembled(container, server, checked=checked)
    # It goes first, as an exact path does: the app can have one that takes the rest.
    router.routes[:] = [*its, *routes] if served else routes
    router._mark_routes_changed()
    if not served:
        router.lifespan_context = lifespan
        return None
    stop = Stop()
    app.add_middleware(_EndListens, stop=stop)
    return stop


@contextmanager
def _reached_as(
    public_url: str | None, hosts: Sequence[str], origins: Sequence[str]
) -> Iterator[None]:
    """While ``app.mcp()`` is called, which takes the hosts that it answers from there
    and has no parameter for them, nor for the pages that may ask. A page of the app's
    own, behind a proxy that speaks TLS for it, sends an origin that isn't the one this
    process sees."""
    settings: Any = fastmcp.settings
    was = settings.http_allowed_hosts, settings.http_allowed_origins
    if hosts:
        settings.http_allowed_hosts = [*(was[0] or ()), *hosts]
    if origins:
        settings.http_allowed_origins = [*(was[1] or ()), *origins]
    if public_url:
        url = urlsplit(public_url)
        settings.http_allowed_hosts = [*(was[0] or ()), *hosts, url.hostname]
        origin = f"{url.scheme}://{url.netloc}"
        settings.http_allowed_origins = [*(was[1] or ()), *origins, origin]
    try:
        yield
    finally:
        settings.http_allowed_hosts, settings.http_allowed_origins = was
