"""What the OpenAPI document says of who may ask: each endpoint that is closed has it,
and one that is ``@public`` has nothing."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute, _IncludedRouter, iter_route_contexts

from kubed.core.registry.access import Access, access_of

from ..problems.app import answers_with
from .sign_in import SignIn


def says_who_may(app: FastAPI, sign_in: SignIn) -> None:
    """Has the document of ``app`` say it. FastAPI makes that once, and again when a
    route comes later."""
    its = app.openapi
    last: dict[str, Any] | None = None

    def openapi() -> dict[str, Any]:
        nonlocal last
        if (document := its()) is not last:
            _close(document, app, sign_in)
            last = document
        return document

    app.openapi = openapi  # type: ignore[method-assign]


def _close(document: dict[str, Any], app: FastAPI, sign_in: SignIn) -> None:
    if sign_in.schemes:
        parts = document.setdefault("components", {})
        parts.setdefault("securitySchemes", {}).update(sign_in.schemes)
    for path, methods, marks in _endpoints(app):
        needs = [each for each in marks if not each.public]
        if marks and not needs:
            continue
        for method in methods:
            operation = document["paths"].get(path, {}).get(method.lower())
            if operation is not None:
                _say(operation, sign_in, needs)


def _say(operation: dict[str, Any], sign_in: SignIn, needs: list[Access]) -> None:
    answers = operation.setdefault("responses", {})
    answers.setdefault(
        "401", answers_with("Nobody has signed in, or not in a good way")
    )
    if needs:
        said = " And ".join(f"It needs {_what(each)}." for each in needs)
        answers.setdefault("403", answers_with(said))
    # Whatever an endpoint asks for by itself, as with FastAPI's Security, comes on top.
    theirs = operation.get("security") or [{}]
    if sign_in.schemes:
        operation["security"] = [
            {name: [], **each} for name in sign_in.schemes for each in theirs
        ]


def _what(access: Access) -> str:
    if access.admin:
        return "an admin"
    return f"one of the roles {', '.join(sorted(access.roles))}"


def _endpoints(app: FastAPI) -> Iterator[tuple[str, set[str], list[Access]]]:
    """Each with its path as the document has it, and the marks on it and on all that it
    is in, as the guard reads them."""
    for route in app.routes:
        above = _above(route, ()) if isinstance(route, _IncludedRouter) else {}
        for each in iter_route_contexts([route]):
            its = each.original_route
            if isinstance(its, APIRoute):
                things = {
                    id(t): t for t in (*above.get(id(its), ()), its, its.endpoint)
                }
                marks = [m for t in things.values() if (m := access_of(t)) is not None]
                yield each.path_format or "", each.methods or set(), marks


def _above(route: _IncludedRouter, outer: tuple[Any, ...]) -> dict[int, list[Any]]:
    """By each route in a router, what that is in. One that is there twice is in both,
    so that what closes it in one place is said in the other too."""
    found: dict[int, list[Any]] = {}
    here = (*outer, route, route.original_router)
    for each in route.original_router.routes:
        if isinstance(each, _IncludedRouter):
            for its, above in _above(each, here).items():
                found.setdefault(its, []).extend(above)
        else:
            found.setdefault(id(each), []).extend(here)
    return found
