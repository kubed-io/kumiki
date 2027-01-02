"""``/health``, ``/started`` and ``/ready``, for Kubernetes and whoever else asks.

They are endpoints as any other, of this module. So the app's own on the same path goes
before, and ``remove(Endpoint, "GET /ready")`` or ``move`` are as for anything else.
What is asked is the core's ``Checks``. Every command of an app imports this file.
"""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any

from kubed.core import Checks

from ..api import get
from . import endpoints

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

# They are no part of what the app is for, and so not of its document.
_HOW: dict[str, Any] = {"include_in_schema": False, "response_model": None}


@get("/health", **_HOW)
async def health(checks: Checks) -> Any:
    """Whether it is alive: that it answers says so, unless the app has a check."""
    return _answer(await checks.live())


@get("/started", **_HOW)
async def started(checks: Checks) -> Any:
    return _answer(await checks.started())


@get("/ready", **_HOW)
async def ready(checks: Checks) -> Any:
    return _answer(await checks.ready())


_PROBES = (health, started, ready)


def _answer(found: dict[str, bool]) -> Any:
    """The names of the checks, and never why: anybody can ask. One that fails is a
    problem, as any other error is (RULE-125)."""
    from starlette.responses import JSONResponse

    checks = {name: "ok" if well else "failed" for name, well in found.items()}
    headers = {"cache-control": "no-store"}
    if all(found.values()):
        return JSONResponse({"checks": checks}, headers=headers)
    from ..problems.problem import MEDIA_TYPE

    said = {"title": "Service Unavailable", "status": 503, "checks": checks}
    return JSONResponse(said, 503, headers, MEDIA_TYPE)


def is_probe(function: Any) -> bool:
    """Whether ``function`` is one of the three, also as FastAPI has it."""
    return function is not None and inspect.unwrap(function) in _PROBES


def others(container: Container) -> bool:
    """Whether the app has an endpoint beside the three."""
    there = container.records(endpoints.Endpoint)
    return any(not is_probe(each.thing.function) for each in there)


def give_way(app: FastAPI) -> None:
    """Takes out each that a hook ``http:assembling`` put something else in the place
    of. FastAPI would serve ours, which came first, and never say so."""
    from starlette.routing import Match, Mount

    routes = app.router.routes
    for ours in [each for each in routes if is_probe(getattr(each, "endpoint", None))]:
        scope = {"type": "http", "method": "GET", "path": ours.path, "headers": []}
        for each in routes:
            if each is ours or isinstance(each, Mount):  # which has what is below it
                continue
            match, child = each.matches(scope)
            if match is Match.FULL and not child.get("path_params"):
                routes.remove(ours)
                break
