"""The settings ``auth`` and ``oidc``: who may ask the server."""

from __future__ import annotations

import re
from typing import Any, TypeGuard
from urllib.parse import urlsplit

from kubed.core import SecretStr, setting

from ..typed import listed


@setting("auth")
class AuthSettings:
    """Who may ask the server, by a token."""

    enabled: bool | None = setting(
        default=None,
        doc="Whether it is checked who asks the server. Unset, it is once auth.token "
        "or oidc.issuer is set. With true, the app doesn't start without one of them, "
        "and with false it is open to whoever reaches it, and that is meant.",
    )
    token: SecretStr | None = setting(
        default=None,
        doc="Whoever sends this as a bearer token is the admin. 16 characters or more, "
        "as openssl rand -hex 32 makes them.",
    )
    previous_token: SecretStr | None = setting(
        default=None,
        doc="The token before this one, which still works while clients change.",
    )

    def __init__(self) -> None:
        for name in ("token", "previous_token"):
            given = getattr(self, name)
            if given is not None and (wrong := why_not(given.get_secret_value())):
                raise ValueError(f"{name}: {wrong}")
        if self.previous_token is not None and self.token is None:
            raise ValueError("previous_token is set, and token isn't")


def _scopes(text: str) -> list[str]:
    """Somebody who knows OAuth writes them with a space between."""
    return [each for one in listed(text) for each in one.split()]


@setting("oidc")
class OidcSettings:
    """Who may ask the server, by what an issuer signs."""

    issuer: str | None = setting(
        default=None,
        doc="Who signs the JWTs, such as https://sso.example.com/realms/main. It is "
        "what their iss says, letter by letter.",
    )
    audience: list[str] = setting(
        default=[],
        doc="Whom a JWT has to be for: one of these is in its aud. An issuer needs it.",
        read=listed,
    )
    jwks_uri: str | None = setting(
        default=None,
        doc="Where the issuer's keys are, when its metadata don't say.",
    )
    scopes: list[str] = setting(
        default=[],
        doc="The scopes that a JWT needs, all of them. An MCP client is told to ask "
        "for them.",
        read=_scopes,
    )
    roles: list[str] = setting(
        default=[],
        doc="The roles of which one is needed to get in. With none, everybody gets in "
        "whom the issuer signs for.",
        read=listed,
    )
    admin_roles: list[str] = setting(
        default=[],
        doc="The roles of which one makes an admin.",
        read=listed,
    )
    roles_claim: str = setting(
        default="roles",
        doc="The claim that has the roles. A dot leads into it: realm_access.roles.",
    )
    header: str = setting(
        default="Authorization",
        doc="The header that the JWT comes in, when a gateway has one of its own for "
        "it.",
    )

    def __init__(self) -> None:
        for name in ("issuer", "jwks_uri"):
            given = getattr(self, name)
            if given is not None and not is_url(given):
                raise ValueError(
                    f"{name} has to be an address, with http or https and with no name "
                    "of a user"
                )
        if self.issuer is not None and ("?" in self.issuer or "#" in self.issuer):
            raise ValueError("an issuer has no query and no fragment")
        self.scopes = [each for one in self.scopes for each in one.split()]
        # They are sent in a header, so they have the characters of RFC 6749.
        if not all(re.fullmatch(r"[!#-\[\]-~]+", each) for each in self.scopes):
            raise ValueError(
                "one of scopes has a quote, a backslash or more than ASCII"
            )
        if not re.fullmatch(r"[\w!#$%&'*+.^`|~-]+", self.header, re.ASCII):
            raise ValueError("header has to be the name of a header")
        self._check_the_whole()

    def _check_the_whole(self) -> None:
        others = ("audience", "jwks_uri", "scopes", "roles", "admin_roles")
        if self.issuer is not None:
            if not self.audience:
                raise ValueError(
                    "issuer is set, and audience isn't: a JWT for any other app of the "
                    "issuer would get in"
                )
        elif given := [name for name in others if getattr(self, name)]:
            raise ValueError(f"{given[0]} is set, and issuer isn't")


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
