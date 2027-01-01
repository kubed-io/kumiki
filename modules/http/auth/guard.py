"""``Guard``: what stands before every route of an app that checks who asks.

It is the innermost middleware, so it sees what the router will see. It asks the routes
which one will answer, and reads the marks on that. So whatever is put in, by whom and
when, is closed unless it says otherwise.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple, TypeVar

from fastapi.routing import (
    _FASTAPI_INCLUDED_MATCH_KEY,
    _FASTAPI_SCOPE_KEY,
    APIRoute,
    _IncludedRouter,
)
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import HTTPConnection
from starlette.routing import Match, Router
from starlette.types import ASGIApp, Receive, Scope, Send

from kubed.core import requires
from kubed.core.errors import KubedError, Miswired, NotFound
from kubed.core.principal import NOBODY, WHO, Principal, acting_as
from kubed.core.registry.access import access_of
from kubed.core.registry.symbols import name_of

from ..endpoints.probes import is_probe
from ..problems.edge import asked, row_of
from ..problems.problem import problem
from ..serving.foreign import refuse
from .sign_in import CantTell, NotLetIn, SignIn

log = logging.getLogger("kubed.http")

R = TypeVar("R")

_ASKS_NOBODY = "__kubed_asks_nobody__"
_REFUSES = "__kubed_refuses__"
_WELL_KNOWN = "/.well-known/"


class NotSignedIn(KubedError):
    """Whoever asks hasn't said who it is, or not in a way that is good."""

    code = "not_signed_in"


@requires(admin=True)
class _Unseen:
    """Stands for what a router chooses in a way of its own, and doesn't tell. A mark in
    there can't be read, so it is for an admin."""


class Way(NamedTuple):
    """A route that may answer. A mark can be on each of ``things``: on what it is in,
    and on its function. ``whole`` is whether it takes the method too."""

    route: Any
    things: tuple[Any, ...]
    whole: bool = True


def asks_nobody(route: R) -> R:
    """Has ``route`` answered with no look at who asks: it tells nothing of the app's,
    and has to work when nobody can be checked."""
    setattr(route, _ASKS_NOBODY, True)
    return route


def is_open(route: Any) -> bool:
    """Whether ``route`` asks nobody who it is, whoever checks that: what tells nothing
    of the app's, and an endpoint that is ``@public``. What others are in isn't looked
    into."""
    if hasattr(route, _ASKS_NOBODY) or is_probe(getattr(route, "endpoint", None)):
        return True
    marks = [access_of(each) for each in (route, getattr(route, "endpoint", None))]
    found = [each for each in marks if each is not None]
    return bool(found) and all(each.public for each in found)


def refuses_itself(route: R, page: str | None = None) -> R:
    """Lets somebody who hasn't signed in go on to ``route``, which has to refuse that:
    it has more to say than a 401, such as where to sign in. ``page`` is where that is
    said, for a refusal that is given here all the same."""
    setattr(route, _REFUSES, page)
    return route


class Guard:
    def __init__(
        self,
        app: ASGIApp,
        sign_in: SignIn,
        router: Router,
        statuses: Mapping[type[Exception], int],
    ) -> None:
        self.app, self.sign_in, self.router = app, sign_in, router
        self.statuses = statuses

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        found: list[Way] = []
        try:
            found = ways(self.router.routes, scope)
            await self._let_in(scope, found)
        except Exception as error:  # noqa: BLE001 - it is answered, and logged there
            scope.update(_route(found))
            await self._refuse(error, found, scope, receive, send)
            return
        with acting_as(scope[WHO]):
            await self.app(scope, receive, send)

    async def _let_in(self, scope: Scope, found: list[Way]) -> None:
        """Says in ``scope`` who asks, and raises when that one may not."""
        scope[WHO] = NOBODY
        if _all(found, _is_open_by_itself):
            return
        marks = [[*filter(None, map(access_of, way.things))] for way in found]
        needs = [each for its in marks for each in its if not each.public]
        public = bool(marks) and all(marks) and not needs
        well_known = not needs and _all(found, _is_well_known)
        nowhere = not found and scope["path"].startswith(_WELL_KNOWN)
        who = NOBODY
        try:
            scope[WHO] = who = await self._who(scope)
        except Exception as error:
            if not (public or well_known or nowhere):
                if isinstance(error, NotLetIn):
                    scope[WHO] = error.who  # for the log alone
                raise
            said = "%s is answered as nobody's: the sign-in failed"
            what = asked({**scope, **_route(found)})
            log.log(_level(error, logging.ERROR), said, what, exc_info=error)
        if who is not NOBODY:
            for each in needs:
                each.check(who)
            return
        if nowhere:
            raise NotFound  # a client takes that for no, and a 401 for a fault
        if not (public or well_known or _all(found, _refuses)):
            raise NotSignedIn("sign in first")

    async def _who(self, scope: Scope) -> Principal:
        with acting_as(NOBODY):
            who = await self.sign_in.who(HTTPConnection(scope))
        if who is None:
            return NOBODY
        if not isinstance(who, Principal):
            raise Miswired(f"the sign-in gave {name_of(type(who))}, and no Principal")
        return NOBODY if who.kind == NOBODY.kind else who

    async def _refuse(
        self,
        error: Exception,
        found: list[Way],
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        detail = code = None
        headers: dict[str, str] = {}
        if isinstance(error, HTTPException) and error.status_code >= 400:
            status = error.status_code
            detail = error.detail if isinstance(error.detail, str) else None
            headers |= error.headers or {}
        elif row := row_of(error, {**self.statuses, NotSignedIn: 401}):
            status, detail, code = row
        else:
            status = 500
        least = logging.ERROR if status >= 500 else logging.DEBUG
        said = "%s was answered with %d"
        log.log(_level(error, least), said, asked(scope), status, exc_info=error)
        if status == 401 and "www-authenticate" not in map(str.lower, headers):
            headers["WWW-Authenticate"] = _challenge(scope)
        if isinstance(error, NotLetIn) and error.scopes:
            page = getattr(found[0].things[0], _REFUSES, None) if found else None
            headers["WWW-Authenticate"] = _lacking(error.scopes, page)
        answer = problem(status, detail, code=code, headers=headers)
        await refuse(answer, scope, receive, send)


def _route(found: list[Way]) -> Scope:
    """What the log calls the request by, since no router has chosen yet."""
    return {"route": found[0].route} if found else {}


def _level(error: Exception, least: int) -> int:
    """That of a line for this request. Why somebody can't be checked, or doesn't get
    in, has one already."""
    return logging.DEBUG if isinstance(error, (CantTell, NotLetIn)) else least


def _challenge(scope: Scope) -> str:
    """As RFC 6750 has it: what was wrong is only said when a token was sent, and never
    why."""
    given = HTTPConnection(scope).headers.getlist("authorization")
    sent = any(each[:7].lower() == "bearer " for each in given)
    return 'Bearer error="invalid_token"' if sent else "Bearer"


def _lacking(scopes: Iterable[str], page: str | None) -> str:
    """All that are needed, so that a client asks for them at once (RFC 6750)."""
    said = f'Bearer error="insufficient_scope", scope="{" ".join(scopes)}"'
    return f'{said}, resource_metadata="{page}"' if page else said


def _is_open_by_itself(way: Way) -> bool:
    return hasattr(way.route, _ASKS_NOBODY) or is_probe(
        getattr(way.route, "endpoint", None)
    )


def _is_well_known(way: Way) -> bool:
    """By the path that the route was given. The one that is asked for can lead out of
    there again, as ``/.well-known/../me`` does in a folder."""
    return f"{getattr(way.things[0], 'path', '')}/".startswith(_WELL_KNOWN)


def _refuses(way: Way) -> bool:
    return way.whole and hasattr(way.things[0], _REFUSES)


def _all(found: list[Way], test: Callable[[Way], bool]) -> bool:
    return bool(found) and all(map(test, found))


def ways(routes: Iterable[Any], scope: Scope) -> list[Way]:
    """The route that will answer a request, as the router finds it. When none takes its
    method too, each that takes its path: FastAPI chooses one of them, and for ``HEAD``
    it runs what answers ``GET``."""
    partly: list[Way] = []
    for route in routes:
        match, child = route.matches(scope)
        if match is Match.FULL:
            return _into(route, child, scope, True)
        if match is Match.PARTIAL:
            partly += _into(route, child, scope, False)
    if scope.get("method") == "HEAD":
        return [way for way in partly if _gets(way.route)] or partly
    return partly


def _gets(route: Any) -> bool:
    return isinstance(route, APIRoute) and "GET" in (route.methods or ())


def _into(route: Any, child: Scope, scope: Scope, whole: bool) -> list[Way]:
    """``route``, or what is in it that will answer: in a router that was included, and
    in an app that is mounted."""
    if isinstance(route, _IncludedRouter):
        its = child.get(_FASTAPI_SCOPE_KEY, {}).get(_FASTAPI_INCLUDED_MATCH_KEY)
        if its is None:
            return [Way(route, (route, route.original_router, _Unseen), whole)]
        _, further, inner, context = its
        above = route, route.original_router, getattr(context, "original_route", None)
        return _under(above, _into(inner, further, scope, whole))
    places = (getattr(route, name, None) for name in ("_base_app", "app", "endpoint"))
    things = (route, *places)
    app = next((each for each in things if isinstance(each, (Starlette, Router))), None)
    if app is not None and (found := ways(app.routes, {**scope, **child})):
        return _under(things, found)
    return [Way(route, things, whole)]


def _under(above: tuple[Any, ...], found: list[Way]) -> list[Way]:
    return [way._replace(things=(*above, *way.things)) for way in found]
