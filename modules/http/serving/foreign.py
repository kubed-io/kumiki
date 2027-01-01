"""``Foreign``: what a page from elsewhere may not ask while nobody is checked.

A browser lets any page send a request to an app on the same machine or in the same
network, and there it is the admin. What it can't do is to lie in two headers: where the
page is from, and which host it asks. A name that somebody else owns can be made to lead
to this machine, and then that name is the ``Host``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from fnmatch import fnmatchcase
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket

from ..problems.problem import problem

log = logging.getLogger("kubed.http")

_PORTS = {"http": 80, "https": 443}


class Foreign:
    """Refuses a request from a page that isn't the app's own, nor of ``origins``, and
    one for a host that isn't known when only this machine can ask. ``hosts`` are known
    beside the local ones. ``local`` is whether only this machine can, and with None
    it is what each connection came in by."""

    def __init__(
        self,
        app: ASGIApp,
        hosts: Iterable[str] = (),
        origins: Iterable[str] = (),
        local: bool | None = None,
    ) -> None:
        self.app, self.local = app, local
        self.hosts = [_split(each)[0] for each in hosts]
        self.origins = {origin_of(each) for each in origins}
        self.any_origin = "*" in origins
        self._said = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and (
            refused := self._refused(HTTPConnection(scope))
        ):
            await refuse(problem(*refused), scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _refused(self, asked: HTTPConnection) -> tuple[int, str] | None:
        hosts = asked.headers.getlist("host")
        local = self.local
        if local is None:
            local = is_local((asked.scope.get("server") or ("",))[0])
        if local and not (len(hosts) == 1 and self._known(hosts[0])):
            self._say("host")
            return 421, "the app isn't known by that host name"
        for origin in asked.headers.getlist("origin"):
            if not self._its_own(origin, hosts):
                self._say("origin")
                return 403, "a page from elsewhere may not ask this"
        return None

    def _known(self, host: str) -> bool:
        name = _split(host)[0]
        return is_local(name) or any(fnmatchcase(name, each) for each in self.hosts)

    def _its_own(self, origin: str, hosts: list[str]) -> bool:
        """The host of the page and the one that is asked are the same, or both are
        this machine: what else runs here can ask in any case. The scheme may differ,
        since what speaks TLS for the app can stand in front of it."""
        if self.any_origin:
            return True
        if (page := origin_of(origin)) is None or len(hosts) != 1:
            return False  # "null" is a page that says nothing
        if page in self.origins:
            return True
        scheme, _, its = page.partition("://")
        (name, port), (host, asked) = _split(its), _split(hosts[0])
        usual = _PORTS[scheme]
        return (is_local(name) and is_local(host)) or (
            (name, port or usual) == (host, asked or usual)
        )

    def _say(self, what: str) -> None:
        """Once, so that whoever runs the app learns how to let one in. What was sent
        isn't said, since anybody can write it."""
        level = logging.DEBUG if self._said else logging.WARNING
        self._said = True
        log.log(
            level,
            "a request was refused: its %s is foreign. ALLOWED_HOSTS and PUBLIC_URL "
            "say by which names the app is asked, and ALLOWED_ORIGINS which pages may",
            what,
        )


async def refuse(answer: Response, scope: Scope, receive: Receive, send: Send) -> None:
    """Gives ``answer`` in place of what was asked, a websocket's handshake too."""
    if scope["type"] == "http":
        await answer(scope, receive, send)
        return
    socket = WebSocket(scope, receive, send)
    if "websocket.http.response" in (scope.get("extensions") or {}):
        await socket.send_denial_response(answer)
    else:
        await socket.close(1008)


def is_local(host: str) -> bool:
    """Whether ``host`` is this machine alone, as ``localhost`` and ``127.0.0.1``."""
    name = _split(host)[0]
    if name == "localhost":
        return True
    try:
        return ip_address(name).is_loopback
    except ValueError:
        return False


def origin_of(url: str) -> str | None:
    """Where the page at ``url`` is from, as a browser writes it in ``Origin``: with no
    path, nor a port that is the usual one. None when that is no address."""
    try:
        parts = urlsplit(url.strip().lower())
        name, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not name or parts.scheme not in _PORTS or "@" in parts.netloc:
        return None
    host = f"[{name}]" if ":" in name else name
    at = "" if port in (None, _PORTS[parts.scheme]) else f":{port}"
    return f"{parts.scheme}://{host}{at}"


def _split(host: str) -> tuple[str, int | None]:
    """The name in a ``Host``, and its port if it has one."""
    host = host.strip().lower()
    if host.startswith("["):
        name, _, port = host[1:].partition("]")
        port = port.removeprefix(":")
    elif host.count(":") == 1:
        name, _, port = host.partition(":")
    else:
        name, port = host, ""
    return name, int(port) if port.isascii() and port.isdigit() else None
