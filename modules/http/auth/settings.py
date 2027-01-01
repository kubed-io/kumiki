"""The settings of the keys ``auth`` and ``oidc``, those of the classes in
``section.py``. They are said again for the reason that ``serving/settings.py`` has.
"""

from __future__ import annotations

import re
from typing import Any

from kubed.core import Setting, later

# Until the sign-in with an issuer is built. An app that sets one of these would be open
# to everybody if it weren't told, so they are heard, and it doesn't start.
NOT_YET = "Not there yet: an app that sets it doesn't start."


def _setting(path: str, kind: Any, doc: str, default: Any, how: str = "value") -> Any:
    name = path.replace(".", "_")
    flag = f"--{name.replace('_', '-')}"
    return Setting(path, kind, name.upper(), flag, doc, default, how)


AUTH = (
    _setting(
        *("auth.enabled", bool | None),
        "Whether it is checked who asks the server. Unset, it is once auth.token is "
        "set. With true, the app doesn't start without one, and with false it is open "
        "to whoever reaches it, and that is meant.",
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
    _setting("oidc.issuer", str | None, f"Who signs the JWTs. {NOT_YET}", None),
    _setting(
        *("oidc.audience", list[str]),
        f"Whom a JWT has to be for, one of these. {NOT_YET}",
        [],
    ),
    _setting(
        *("oidc.jwks_uri", str | None), f"Where the issuer's keys are. {NOT_YET}", None
    ),
    _setting("oidc.scopes", list[str], f"The scopes that a JWT needs. {NOT_YET}", []),
    _setting(
        *("oidc.roles", list[str]),
        f"The roles of which one is needed to get in. {NOT_YET}",
        [],
    ),
    _setting(
        "oidc.admin_roles", list[str], f"The roles that make an admin. {NOT_YET}", []
    ),
    _setting(
        *("oidc.roles_claim", str | None),
        f"The claim that has the roles. {NOT_YET}",
        None,
    ),
    _setting(
        *("oidc.header", str | None),
        f"The header that the JWT comes in. {NOT_YET}",
        None,
    ),
)


def why_not(token: str) -> str | None:
    """What is wrong with a token, without any of it."""
    if not re.fullmatch(r"[!-~]+", token):
        return "it has to be letters, digits and signs, with no space"
    if len(token) < 16:
        return "it has to have 16 characters or more: openssl rand -hex 32 makes one"
    return None


def _auth() -> type:
    from .section import AuthSettings

    return AuthSettings


def _oidc() -> type:
    from .section import OidcSettings

    return OidcSettings


later("auth", AUTH, _auth)
later("oidc", OIDC, _oidc)
