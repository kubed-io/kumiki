"""``@api.get`` and the others: they record a function, and load no FastAPI.

A command that never serves imports the same modules as the server does, so FastAPI is
loaded when an app is made and not here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from kubed.core import record

from .endpoints import Endpoint

__all__ = ["delete", "endpoint", "get", "patch", "post", "put"]

F = TypeVar("F", bound=Callable[..., Any])


def endpoint(method: str, path: str, **options: Any) -> Callable[[F], F]:
    """Registers a function as what answers ``method`` on ``path``.

    What the container provides is filled in, and is no part of the document. Every
    other parameter comes from the request, as FastAPI reads it. ``options`` are those
    of FastAPI's ``add_api_route``. The function is returned unchanged.
    """

    def made(function: F) -> F:
        one = Endpoint(method.upper(), path, function, options)
        record(one, f"{one.method} {one.path}", function)
        return function

    return made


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
