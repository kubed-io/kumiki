"""What a request meets before any route of the app: who asks, or from where."""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from kubed.core import Setting
from kubed.core.errors import Misconfigured

from ..auth.sign_in import SignIn, auth_of, is_blank
from .foreign import Foreign, is_local

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

    from .assembling import Assembling

log = logging.getLogger("kubed.http")

_HOW = (
    "set AUTH_TOKEN or OIDC_ISSUER to have it checked who asks, or AUTH_ENABLED=false "
    "when it is meant"
)


async def door(
    container: Container, made: Assembling, local: bool | None = None
) -> Callable[[ASGIApp], ASGIApp]:
    """What goes around the routes alone, so that every middleware of the app has its
    turn first: one for CORS can answer, and lets a page read a refusal. ``local`` is
    whether only this machine gets to the app, and None when that isn't known."""
    signs_in = container.knows(SignIn)  # an app that doesn't load the module has none
    sign_in = await container.get(SignIn) if signs_in else None
    if sign_in is not None:
        from ..auth.document import says_who_may
        from ..auth.guard import Guard

        says_who_may(made.app, sign_in)
        log.info("sign-in: %s", ", ".join(sign_in.kinds))
        router = made.app.router
        return partial(Guard, sign_in=sign_in, router=router, statuses=made.statuses)
    has_settings = "server" in container.names(Setting)
    its_own = await container.get(Setting, "server") if has_settings else None
    settings: Any = its_own.value if its_own is not None else None
    url = getattr(settings, "public_url", None)
    origins = getattr(settings, "allowed_origins", ())
    if signs_in:
        meant = (await auth_of(container)).enabled is False
        if not meant:
            _may_be_open(settings, url, origins, local, made.app.routes)
        log.info("sign-in: off%s", ", as it is meant" if meant else "")
    its = [url] if url else []
    hosts = [
        *getattr(settings, "allowed_hosts", ()),
        *(urlsplit(u).netloc for u in its),
    ]
    return partial(Foreign, hosts=hosts, origins=[*origins, *its], local=local)


def _may_be_open(
    settings: Any, url: str | None, origins: Any, local: Any, routes: Any
) -> None:
    """Nobody has said that it is meant. So it ends the start where it can't be, and
    warns where a container with no config at all would be the same."""
    if url and not is_local(urlsplit(url).netloc):
        raise Misconfigured(
            f"the app is reached as {url}, and whoever asks there is an admin: {_HOW}"
        )
    if "*" in origins:
        raise Misconfigured(
            "server.allowed_origins lets any page ask, and whoever asks is an admin: "
            f"{_HOW}"
        )
    if is_blank("AUTH_TOKEN"):
        log.warning("AUTH_TOKEN is there and blank, so nobody is checked")
    if local is False and not all(map(_is_for_all, routes)):
        said = "whoever reaches %s:%s is an admin: %s"
        log.warning(said, settings.host, settings.port, _HOW)


def _is_for_all(route: Any) -> bool:
    """Whether ``route`` would answer whoever asks with a sign-in too, so that it makes
    no difference that there is none."""
    from ..auth.guard import is_open

    return is_open(route)


def let_pages_in(app: FastAPI, settings: Any) -> None:
    """Has the pages of ``server.allowed_origins`` read what they are answered."""
    if origins := getattr(settings, "allowed_origins", ()):
        # No cookie signs anybody in, so a browser needs to send none.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[*origins],
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["WWW-Authenticate"],
        )


class LaterDoor:
    """The door of an app that somebody serves by himself. What says who gets in can
    only be read once there is an event loop, so it is when the app starts, or with its
    first request. An error goes on, and nothing is answered."""

    def __init__(self, app: ASGIApp, container: Container, made: Assembling) -> None:
        self.app, self.container, self.made = app, container, made
        self.door: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.door is None:
            self.door = (await door(self.container, self.made))(self.app)
        await self.door(scope, receive, send)
