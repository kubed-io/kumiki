"""What a request meets before any route of the app."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware

from .foreign import Foreign, is_local

if TYPE_CHECKING:
    from socket import socket

    from fastapi import FastAPI


def put_before(app: FastAPI, settings: Any, sockets: list[socket]) -> None:
    """Puts the check innermost, around the routes alone, so that every middleware of
    the app has its turn first: one for CORS can answer, and lets the page read a
    refusal."""
    url = getattr(settings, "public_url", None)
    origins = getattr(settings, "allowed_origins", ())
    its = [url] if url else []
    local = all(is_local(each.getsockname()[0]) for each in sockets)
    hosts = [
        *getattr(settings, "allowed_hosts", ()),
        *(urlsplit(u).netloc for u in its),
    ]
    app.user_middleware.append(
        Middleware(Foreign, hosts=hosts, origins=[*origins, *its], local=local)
    )
    if origins:
        # No cookie signs anybody in, so a browser needs to send none.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[*origins],
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["WWW-Authenticate"],
        )
