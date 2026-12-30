"""Sign-in: who is calling, and the components that check it.

FastMCP's own classes are imported on first use, so importing this loads no FastMCP.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import auth as _auth
from .auth import (
    AuthSettings,
    OidcAuth,
    OidcSettings,
    Principal,
    TokenAuth,
    principal,
)

if TYPE_CHECKING:
    from .auth import (
        AccessToken,
        AuthProvider,
        JWTVerifier,
        MultiAuth,
        TokenVerifier,
        get_access_token,
    )

__all__ = [
    "AccessToken",
    "AuthProvider",
    "AuthSettings",
    "JWTVerifier",
    "MultiAuth",
    "OidcAuth",
    "OidcSettings",
    "Principal",
    "TokenAuth",
    "TokenVerifier",
    "get_access_token",
    "principal",
]


# Hidden from type checkers, so an unknown name stays an error to them.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        if name not in __all__:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(_auth, name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
