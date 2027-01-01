"""MCP inside the app of ``kubed-http``: FastAPI's own ``app.mcp()``, at ``/mcp``."""

from __future__ import annotations

import logging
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
from .signed import ByTheGuard, WithAPage

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container
    from kubed.http.auth import SignIn

log = logging.getLogger("kubed.mcp")

PATH = "/mcp"


async def put_inside(
    container: Container,
    app: FastAPI,
    public_url: str | None,
    allowed_hosts: Sequence[str] = (),
    allowed_origins: Sequence[str] = (),
    *,
    sign_in: SignIn | None = None,
) -> Stop | None:
    """Puts MCP in ``app``, and gives what ends the streams that a client listens on,
    once it is told that the app stops. None when there was nothing to put in.
    ``sign_in`` is that of the app, whose guard says who asks."""
    quiet("mcp.server.streamable_http_manager", at_debug=True)  # it has no sessions
    router = app.router
    routes, lifespan = [*router.routes], router.lifespan_context
    auth = _told_by(sign_in, public_url, app.title) if sign_in else None
    given: dict[str, Any] = {} if auth is None else {"auth": auth}
    with _reached_as(public_url, allowed_hosts, allowed_origins):
        try:
            server = app.mcp(PATH, **given)
        except ValueError as error:  # the app has an endpoint there
            raise Miswired(f"MCP is served at {PATH}: {error}") from error
    its = router.routes[len(routes) :]
    for each in its:
        if auth is not None and getattr(each, "path", "") == PATH:
            refuses_itself(each, auth.page(PATH))
    served = await assembled(container, server, checked=auth is not None)
    # It goes first, as an exact path does: the app can have one that takes the rest.
    router.routes[:] = [*its, *routes] if served else routes
    router._mark_routes_changed()
    if not served:
        router.lifespan_context = lifespan
        return None
    if sign_in and sign_in.issuer and not public_url:
        log.warning(
            "an MCP client isn't told where to sign in, since the app doesn't know its "
            "own address: set PUBLIC_URL to the one that the client has, without %s",
            PATH,
        )
    stop = Stop()
    app.add_middleware(_EndListens, stop=stop)
    return stop


def _told_by(
    sign_in: SignIn, public_url: str | None, name: str
) -> ByTheGuard | WithAPage:
    if sign_in.issuer and public_url:
        return WithAPage(sign_in.issuer, public_url, sign_in.scopes, name)
    return ByTheGuard()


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
