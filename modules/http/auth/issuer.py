"""``ByIssuer``: somebody who signed in elsewhere, and has a JWT that says so.

PyJWT does the checking. It comes with ``kubed-http[oidc]``, and only an app that serves
with ``oidc.issuer`` set imports this file.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import jwt
from starlette.requests import HTTPConnection

from kubed.core.principal import ANONYMOUS, NOBODY, Principal

from .keys import ALGORITHMS, Keys, is_plain
from .sign_in import ADMIN, ByToken, NotLetIn, SignIn, bearer, only_one

log = logging.getLogger("kubed.http")

_SKEW = 30  # seconds that two clocks may be apart
_TYPES = (None, "jwt", "at+jwt", "application/at+jwt")
_RESERVED = {each.subject for each in (ANONYMOUS, NOBODY, ADMIN)}
_BY_NAME = "preferred_username:"


class Refused(Exception):
    """Why a JWT isn't taken, for the log. ``of`` is whose it is, and only said of one
    whose signature is good: before that anybody can have written it."""

    def __init__(self, why: str, of: str | None = None) -> None:
        super().__init__(f"{why} (sub {of!r})" if of else why)


class ByIssuer(SignIn):
    """Whoever has a JWT of ``oidc.issuer`` that is for this app. ``token`` is that of
    the app, when it has one too."""

    def __init__(self, oidc: Any, token: ByToken | None = None) -> None:
        self.oidc, self.token = oidc, token
        self.kinds = (*(token.kinds if token else ()), "oidc")
        self.scopes = tuple(oidc.scopes)
        self.keys = Keys(oidc.issuer, oidc.jwks_uri)
        self.header = None if oidc.header.lower() == "authorization" else oidc.header
        # With a header of its own it is the gateway that signs people in. A client that
        # went to the issuer itself would come back with what doesn't count here.
        self.issuer = oidc.issuer if self.header is None else None
        self.schemes = _schemes(self.header, token)
        for name in ("issuer", "jwks_uri"):
            if (url := getattr(oidc, name)) and is_plain(url):
                said = (
                    "oidc.%s is %s: with http, anybody on the way can sign somebody in"
                )
                log.warning(said, name, url)

    async def who(self, asked: HTTPConnection) -> Principal | None:
        sent, wrong = bearer(asked.headers)
        if sent is not None and self.token and self.token._is_ours(sent):
            return ADMIN
        its = sent
        if self.header is not None:
            its, twice = only_one(asked.headers, self.header)
            wrong = twice or wrong or (sent and "it isn't the app's")
        if its is not None:
            try:
                return await self._who(its)
            except Refused as why:
                log.info("a JWT was refused: %s", why)
        elif wrong:
            log.info("a token was refused: %s", wrong)
        return None

    async def _who(self, token: str) -> Principal:
        claims = await self._checked(token)
        who = _principal(claims, self.oidc)
        if self.oidc.roles and not who.admin and who.roles.isdisjoint(self.oidc.roles):
            log.info("a JWT was refused: %s", Refused("it has no role", who.subject))
            raise NotLetIn("none of your roles gets in here", who)
        if missing := [each for each in self.scopes if each not in who.scopes]:
            log.info("a JWT was refused: %s", Refused("it lacks a scope", who.subject))
            said = f"the token lacks the scope {' '.join(missing)}"
            raise NotLetIn(said, who, scopes=self.scopes)
        return who

    async def _checked(self, token: str) -> dict[str, Any]:
        """Its claims, once all of SIGN-16 is so. An error of PyJWT's can quote what was
        sent, so its kind is all that is said."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise Refused("it can't be read as one") from None
        kind, algorithm = header.get("typ"), header.get("alg")
        if (kind.lower() if isinstance(kind, str) else kind) not in _TYPES:
            raise Refused("it is of another type")
        if algorithm not in ALGORITHMS:
            raise Refused("its algorithm isn't one of ours")
        if not (named := await self.keys.named(header.get("kid"))):
            raise Refused("the issuer has no key of that name")
        if not (keys := [key[algorithm] for key in named if algorithm in key]):
            raise Refused("its key is for another algorithm")
        for key in keys:
            try:
                claims = jwt.decode(
                    token,
                    key,
                    algorithms=ALGORITHMS,
                    audience=self.oidc.audience,
                    issuer=self.oidc.issuer,
                    leeway=_SKEW,
                    options={
                        "require": ["exp", "iss", "aud"],
                        "enforce_minimum_key_length": True,
                    },
                )
            except jwt.InvalidSignatureError:
                continue  # two keys can have one name
            except jwt.PyJWTError as error:
                raise Refused(type(error).__name__) from None
            # PyJWT takes a text for a number, which RFC 7519 doesn't.
            if not all(_is_number(claims.get(name, 0)) for name in ("exp", "nbf")):
                raise Refused("its exp or nbf is no number")
            return claims
        raise Refused("InvalidSignatureError")


def _schemes(header: str | None, token: ByToken | None) -> dict[str, dict[str, Any]]:
    schemes = dict(token.schemes) if token else {}
    if header:
        schemes["jwt"] = {"type": "apiKey", "in": "header", "name": header}
    elif not token:
        schemes["bearer"] = {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
    return schemes


def _principal(claims: dict[str, Any], oidc: Any) -> Principal:
    sub, name = _text(claims.get("sub")), _text(claims.get("preferred_username"))
    if sub is None and name is None:
        raise Refused("it names nobody")
    if sub and (sub in _RESERVED or sub.startswith(_BY_NAME)):
        raise Refused("its sub is one that means somebody else here", sub)
    roles = _texts(_at(claims, oidc.roles_claim))
    scopes = claims.get("scope", claims.get("scp"))  # the latter with some issuers
    verified = claims.get("email_verified") in (True, "true")
    return Principal(
        "oidc",
        sub or f"{_BY_NAME}{name}",
        name=name,
        email=_text(claims.get("email")) if verified else None,
        roles=roles,
        groups=_texts(claims.get("groups")),
        scopes=_texts(scopes.split() if isinstance(scopes, str) else scopes),
        admin=not roles.isdisjoint(oidc.admin_roles),
        claims=claims,
    )


def _at(claims: Any, path: str) -> Any:
    """The claim called ``path``, as one with a URL for its name is, or else what its
    dots lead to."""
    if path in claims:
        return claims[path]
    for part in path.split("."):
        claims = claims.get(part) if isinstance(claims, Mapping) else None
    return claims


def _text(given: Any) -> str | None:
    return given if isinstance(given, str) and given.strip() else None


def _texts(given: Any) -> frozenset[str]:
    """A text is one, and not its letters. What is no text is none."""
    several = given if isinstance(given, list) else [given]
    return frozenset(each for each in several if _text(each))


def _is_number(given: Any) -> bool:
    return isinstance(given, (int, float)) and not isinstance(given, bool)
