"""FastMCP's half of the sign-in: it is told who was found, and refuses nobody else.

The guard of ``kubed.http`` has checked that already, for the API and for this alike, so
nothing is checked a second time. FastMCP still gives the 401, since with an issuer that
says where to sign in.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastmcp.server.auth import AccessToken, RemoteAuthProvider, TokenVerifier
from starlette.authentication import AuthCredentials
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

from kubed.core.principal import NOBODY, WHO, Principal
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.routes import build_resource_metadata_url

_SENT = b"authorization", b"Bearer -"


class ByTheGuard(TokenVerifier):
    """What ``app.mcp(auth=...)`` takes."""

    async def verify_token(self, token: str) -> None:
        """Nobody gets in by what FastMCP finds itself."""
        return

    def page(self, path: str) -> str | None:
        """Where a client of the MCP at ``path`` reads how to sign in."""
        return None

    def get_middleware(self) -> list[Any]:
        return _middleware()


class WithAPage(RemoteAuthProvider):
    """The same, and its 401 says where the page is that names the issuer (RFC 9728).

    The scopes are only said. To have FastMCP check them would refuse the admin's token,
    which has none."""

    def __init__(
        self, issuer: str, public_url: str, scopes: Sequence[str], name: str
    ) -> None:
        its: Any = [issuer]  # a text, since pydantic's own URL would get a slash
        self._asked = [*scopes]
        super().__init__(
            ByTheGuard(),
            its,
            public_url,
            challenge_scopes=self._asked,
            resource_name=name,
        )

    @property
    def scopes_supported(self) -> Any:
        """None at all leaves it to the client, which an empty list doesn't."""
        return self._asked or None

    def page(self, path: str) -> str:
        url: Any = self._get_resource_url(path)
        return str(build_resource_metadata_url(url))

    def get_middleware(self) -> list[Any]:
        return _middleware()


def _middleware() -> list[Any]:
    return [Middleware(_Told), Middleware(AuthContextMiddleware)]


class _Told:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        who: Principal = scope.get(WHO, NOBODY)
        # Whatever somebody else has put there says nothing here.
        scope = {k: each for k, each in scope.items() if k not in ("user", "auth")}
        if who is not NOBODY:
            user = AuthenticatedUser(_token_of(who))
            scope |= {"user": user, "auth": AuthCredentials(user.scopes)}
            # FastMCP refuses whoever sent no bearer token, and another header may have
            # said who asks.
            others = [each for each in scope["headers"] if each[0] != _SENT[0]]
            scope["headers"] = [*others, _SENT]
        await self.app(scope, receive, send)


def _token_of(who: Principal) -> AccessToken:
    """What ``get_access_token()`` of FastMCP gives in a tool. Its sessions are told
    apart by the client and the subject."""
    return AccessToken(
        token="",
        client_id=f"{who.kind}:{who.subject}",
        subject=who.subject,
        scopes=sorted(who.scopes),
        claims=dict(who.claims),
    )
