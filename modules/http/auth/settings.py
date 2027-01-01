"""The settings of the keys ``auth`` and ``oidc``, those of the classes in
``section.py``. They are said again for the reason that ``serving/settings.py`` has.
"""

from __future__ import annotations

import re
from typing import Any, TypeGuard
from urllib.parse import urlsplit

from kubed.core import Setting, later


def _setting(path: str, kind: Any, doc: str, default: Any, how: str = "value") -> Any:
    name = path.replace(".", "_")
    flag = f"--{name.replace('_', '-')}"
    return Setting(path, kind, name.upper(), flag, doc, default, how)


AUTH = (
    _setting(
        *("auth.enabled", bool | None),
        "Whether it is checked who asks the server. Unset, it is once auth.token or "
        "oidc.issuer is set. With true, the app doesn't start without one of them, and "
        "with false it is open to whoever reaches it, and that is meant.",
        *(None, "switch"),
    ),
    _setting(
        *("auth.token", str | None),
        "Whoever sends this as a bearer token is the admin. 16 characters or more, as "
        "openssl rand -hex 32 makes them.",
        None,
    ),
    _setting(
        *("auth.previous_token", str | None),
        "The token before this one, which still works while clients change.",
        None,
    ),
)

OIDC = (
    _setting(
        *("oidc.issuer", str | None),
        "Who signs the JWTs, such as https://sso.example.com/realms/main. It is what "
        "their iss says, letter by letter.",
        None,
    ),
    _setting(
        *("oidc.audience", list[str]),
        "Whom a JWT has to be for: one of these is in its aud. An issuer needs it.",
        [],
    ),
    _setting(
        *("oidc.jwks_uri", str | None),
        "Where the issuer's keys are, when its metadata don't say.",
        None,
    ),
    _setting(
        *("oidc.scopes", list[str]),
        "The scopes that a JWT needs, all of them. An MCP client is told to ask for "
        "them.",
        [],
    ),
    _setting(
        *("oidc.roles", list[str]),
        "The roles of which one is needed to get in. With none, everybody gets in whom "
        "the issuer signs for.",
        [],
    ),
    _setting(
        *("oidc.admin_roles", list[str]),
        "The roles of which one makes an admin.",
        [],
    ),
    _setting(
        *("oidc.roles_claim", str),
        "The claim that has the roles. A dot leads into it: realm_access.roles.",
        "roles",
    ),
    _setting(
        *("oidc.header", str),
        "The header that the JWT comes in, when a gateway has one of its own for it.",
        "Authorization",
    ),
)


def why_not(token: str) -> str | None:
    """What is wrong with a token, without any of it."""
    if not re.fullmatch(r"[!-~]+", token):
        return "it has to be letters, digits and signs, with no space"
    if len(token) < 16:
        return "it has to have 16 characters or more: openssl rand -hex 32 makes one"
    return None


def is_url(given: Any) -> TypeGuard[str]:
    """Whether it is an address to ask by HTTP. There is no password in it, since it is
    in the log."""
    if not isinstance(given, str) or not re.fullmatch(r"https?://[!-~]+", given):
        return False
    try:
        parts = urlsplit(given)
        port = parts.port
    except ValueError:
        return False
    return bool(parts.hostname) and port != 0 and "@" not in parts.netloc


def _auth() -> type:
    from .section import AuthSettings

    return AuthSettings


def _oidc() -> type:
    from .section import OidcSettings

    return OidcSettings


later("auth", AUTH, _auth)
later("oidc", OIDC, _oidc)
