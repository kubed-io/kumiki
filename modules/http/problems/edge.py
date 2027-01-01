"""The table from a kind of error to its answer, and what looks an error up in it."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import NamedTuple

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kubed.core.errors import (
    Conflict,
    Denied,
    Invalid,
    KubedError,
    NotFound,
    SetupError,
    Unavailable,
    known,
    level_of,
)

from .problem import problem

log = logging.getLogger("kubed.http")

# FastAPI answers 422 to what it can't read itself, and ``Invalid`` means the same.
STATUSES: Mapping[type[Exception], int] = {
    Invalid: 422,
    Denied: 403,
    NotFound: 404,
    Conflict: 409,
    Unavailable: 503,
    SetupError: 500,
    KubedError: 500,
}


class Row(NamedTuple):
    status: int
    detail: str | None = None
    code: str | None = None


def row_of(error: Exception, statuses: Mapping[type[Exception], int]) -> Row | None:
    """What ``error`` is for whoever asked, or None for a bug.

    What failed while something shared was built is never their fault (RULE-60), and so
    it is a 503 that says nothing, whatever its kind. Nothing is said of a wrong setup
    either, nor of several that are of different kinds.
    """
    if not (foreseen := known(error)):
        return None
    if any(each.building for each in foreseen):
        return Row(503)
    found = {_status(each, statuses) for each in foreseen}
    if len(found) > 1:
        return Row(503 if 503 in found else 500)
    (status,) = found
    if any(isinstance(each, SetupError) for each in foreseen):
        return Row(status)
    # One without a message says the name of its class, which is for the log.
    said = [str(each) for each in foreseen if str(each) != type(each).__name__]
    codes = {each.code for each in foreseen}
    code = codes.pop() if len(codes) == 1 else None
    return Row(status, "; ".join(dict.fromkeys(said)) or None, code)


def _status(error: KubedError, statuses: Mapping[type[Exception], int]) -> int:
    return next((statuses[c] for c in type(error).__mro__ if c in statuses), 500)


def asked(scope: Scope) -> str:
    """What was asked for, as its endpoint has it: ``GET /agents/{name}``. What was sent
    in place of the name can be a token, and so can a query, or a path that leads
    nowhere. So the log has none of them (RULE-74)."""
    return f"{scope.get('method', 'WEBSOCKET')} {_route(scope) or '(no route)'}"


def _route(scope: Scope) -> str | None:
    if (path := getattr(scope.get("route"), "path", None)) is not None:
        return path
    if (endpoint := scope.get("endpoint")) is None:
        return None
    if "app_root_path" in scope:  # it is mounted
        return f"{scope['root_path']}/..."
    # FastAPI says the route for its own alone, so one of Starlette's is looked up.
    for each in scope["app"].routes:
        if getattr(each, "endpoint", None) is endpoint:
            return each.path
    return None if scope.get("path_params") else scope["path"]


class Problems:
    """A middleware that answers an error of what is inside it.

    What was foreseen is logged here, when its answer is a 500 or more or its class says
    so. A bug goes on once it is answered, as Starlette has it, so that whoever watches
    the app sees it. So does what comes when the answer has begun. The server logs both.
    """

    def __init__(self, app: ASGIApp, statuses: Mapping[type[Exception], int]) -> None:
        self.app, self.statuses = app, statuses

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        begun, app = False, scope["app"]  # what is mounted in it puts itself there

        async def sending(message: Message) -> None:
            nonlocal begun
            begun = True
            await send(message)

        try:
            await self.app(scope, receive, sending)
        except Exception as error:
            if begun:
                raise
            if (row := row_of(error, self.statuses)) is None:
                its_own = {500, Exception} & set(app.exception_handlers)
                if not its_own:  # else Starlette has that answer, once this goes on
                    await problem(500)(scope, receive, send)
                raise
            least = logging.ERROR if row.status >= 500 else logging.DEBUG
            level = max(level_of(each, least) for each in known(error))
            said = "%s was answered with %d"
            log.log(level, said, asked(scope), row.status, exc_info=error)
            answer = problem(row.status, row.detail, code=row.code)
            await answer(scope, receive, send)
