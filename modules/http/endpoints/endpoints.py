"""``@get`` and the others: they record a function, and load no FastAPI.

A command that never serves imports the same modules as the server does, so FastAPI is
loaded when an app is made and not here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from kubed.core.registry import registry
from kubed.core.registry.running import _thing
from kubed.core.registry.symbols import place_of

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class Endpoint:
    """What answers one method on one path.

    It is in the container under both, as in ``container.names(Endpoint)``. So a
    plugin's counts where that is loaded, the app's own replaces it, and
    ``remove(Endpoint, "GET /metrics")`` or ``move`` are as for anything else.
    """

    method: str
    path: str
    function: Callable[..., Any]
    # FastAPI's own, such as status_code and tags.
    options: dict[str, Any]


def endpoint(method: str, path: str, **options: Any) -> Callable[[F], F]:
    """Registers a function as what answers ``method`` on ``path``.

    What the container provides is filled in, and is no part of the document. Every
    other parameter comes from the request, as FastAPI reads it. ``options`` are those
    of FastAPI's ``add_api_route``. The function is returned unchanged.
    """

    def record(function: F) -> F:
        outer = getattr(function, "__qualname__", "").rpartition(".")[0]
        if outer and not outer.endswith("<locals>"):
            raise TypeError(
                f"{place_of(function)} is a method, and an endpoint is a function: "
                "what it works on is a parameter of it"
            )
        made = Endpoint(method.upper(), path, function, options)
        label = f"{made.method} {made.path}"
        registry.CLASSIFIERS.append(_thing(function, label, made))
        return function

    return record


def get(path: str, **options: Any) -> Callable[[F], F]:
    return endpoint("GET", path, **options)


def post(path: str, **options: Any) -> Callable[[F], F]:
    return endpoint("POST", path, **options)


def put(path: str, **options: Any) -> Callable[[F], F]:
    return endpoint("PUT", path, **options)


def patch(path: str, **options: Any) -> Callable[[F], F]:
    return endpoint("PATCH", path, **options)


def delete(path: str, **options: Any) -> Callable[[F], F]:
    return endpoint("DELETE", path, **options)
