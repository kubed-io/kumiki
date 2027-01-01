"""``SignIn``: who asks the server. Every command of an app imports this file."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from kubed.core import Property
from kubed.core.errors import Misconfigured, Miswired
from kubed.core.principal import Principal
from kubed.core.registry.symbols import name_of, place_of

from .settings import why_not  # which declares the keys, too

if TYPE_CHECKING:
    from starlette.datastructures import Headers
    from starlette.requests import HTTPConnection

    from kubed.core import Container

log = logging.getLogger("kubed.http")

ADMIN = Principal("token", "admin", admin=True)


class SignIn:
    """Finds out who asks. An app has one, or None when nobody is checked. ``kinds`` is
    what the log calls it when the app starts."""

    kinds: tuple[str, ...] = ()

    async def who(self, asked: HTTPConnection) -> Principal | None:
        """Who it is, or None for somebody who hasn't signed in. An error is never
        taken for somebody: ``Unavailable`` is a 503."""
        raise NotImplementedError


class ByToken(SignIn):
    """The one token of the app, whose sender is its admin."""

    kinds = ("token",)

    def __init__(self, auth: Any) -> None:
        self.auth = auth
        self._unread: set[str] = set()
        self._said = False

    async def who(self, asked: HTTPConnection) -> Principal | None:
        token, wrong = bearer(asked.headers)
        if token is not None:
            if self._is_ours(token):
                return ADMIN
            wrong = "it isn't the app's"
        if wrong:
            log.info("a token was refused: %s", wrong)
        return None

    def _is_ours(self, token: str) -> bool:
        """Both are compared, whichever it is, or the time would tell."""
        import hmac  # here, or each command would load what it is made of

        sent = token.encode()
        new = hmac.compare_digest(sent, self._read("token") or b" ")
        old = hmac.compare_digest(sent, self._read("previous_token") or b" ")
        if old and not new and not self._said:
            self._said = True
            log.warning("auth.previous_token is still in use")
        return new or old

    def _read(self, name: str) -> bytes | None:
        """What is behind ``file://`` is read each time, so it can be gone, or be
        something else by now. Then nobody gets in by it."""
        if (secret := getattr(self.auth, name)) is None:
            return None
        text = ""
        try:
            text = secret.get_secret_value()
            wrong = why_not(text)
        except Exception as error:  # noqa: BLE001 - it is logged below
            wrong = f"{type(error).__name__}: {error}"
        if wrong is None:
            self._unread.discard(name)
            return text.encode()
        if name not in self._unread:
            self._unread.add(name)
            log.error("nobody gets in by auth.%s, which can't be used: %s", name, wrong)
        return None


@dataclass(frozen=True)
class SignInFunction:
    """What ``@api.sign_in`` is on."""

    function: Callable[..., Any]


class ByTheApp(SignIn):
    """A function of the app's own, in the place of all else."""

    kinds = ("the app's own",)

    def __init__(self, container: Container, function: Callable[..., Any]) -> None:
        self.container, self.function = container, function
        self.needs = container.needs_of(function)
        left = [each for each in self.needs.left if each.default is each.empty]
        if len(left) != 1:
            names = ", ".join(each.name for each in left) or "none"
            raise Miswired(
                f"{place_of(function)} is an @api.sign_in, so it takes the request and "
                f"what the container provides. Nothing else fills a parameter: {names}"
            )
        self.asked = left[0].name
        self.waits = inspect.iscoroutinefunction(function)

    async def who(self, asked: HTTPConnection) -> Principal | None:
        async with self.container.in_call():
            given = {**await self.needs.fill(), self.asked: asked}
            if self.waits:
                return await self.function(**given)
            found: Any = await asyncio.to_thread(self.function, **given)
            return await found if inspect.isawaitable(found) else found


def bearer(headers: Headers) -> tuple[str | None, str | None]:
    """The bearer token of a request, and why there is none when one was sent. Of two
    headers nobody knows which one somebody in front of the app has checked."""
    given = headers.getlist("authorization")
    if len(given) > 1:
        return None, "there is more than one Authorization header"
    scheme, _, token = given[0].partition(" ") if given else ("", "", "")
    if scheme.lower() != "bearer" or not (token := token.strip(" ")):
        return None, None
    return token, None


async def sign_in_of(container: Container) -> SignIn | None:
    """How somebody signs in to the app, by its config. None when nobody is checked,
    and an error when whoever set something would think that somebody is."""
    auth = await auth_of(container)
    if auth.enabled is False:
        return None
    if own := container.records(SignInFunction, use=True):
        if auth.token is not None:
            log.warning("auth.token counts only if the app's own sign-in reads it")
        return ByTheApp(container, own[0].thing.function)
    oidc: Any = await container.get(Property, "oidc")
    if given := [name for name, each in oidc if each]:
        raise Misconfigured(
            f"oidc.{given[0]} is set, and signing in with an issuer isn't there yet: "
            "nobody would be checked by it. Set auth.token in its place, or "
            "auth.enabled to false for an app that is open to everybody"
        )
    if auth.token is not None:
        return ByToken(auth)
    if auth.enabled:
        raise Misconfigured(
            "auth.enabled is true, and nothing says who gets in: set auth.token, by "
            f"AUTH_TOKEN{_blank()}"
        )
    return None


async def auth_of(container: Container) -> Any:
    from .section import AuthSettings

    auth: Any = await container.get(Property, "auth")
    if not isinstance(auth, AuthSettings):
        raise Miswired(
            f"the config key 'auth' is {name_of(type(auth))}, and it says who may ask "
            "the server: have that extend kubed.http.auth.section.AuthSettings, or "
            "give the key another name"
        )
    return auth


def _blank() -> str:
    return ", which is there and blank" if is_blank("AUTH_TOKEN") else ""


def is_blank(name: str) -> bool:
    """Whether it is set to nothing, as by a secret that is missing."""
    return name in os.environ and not os.environ[name].strip()
