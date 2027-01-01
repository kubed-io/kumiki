"""The FastAPI app of a container: every endpoint, with its needs filled in."""

from __future__ import annotations

import functools
import inspect
import re
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import replace
from typing import TYPE_CHECKING, Annotated, Any

from kubed.core.errors import Miswired
from kubed.core.registry.symbols import Label, place_of

from ..serving.assembling import Assembling
from .endpoints import Endpoint

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

_NEEDS = "_kubed_needs"


def make_app(container: Container, **options: Any) -> FastAPI:
    """FastAPI's own app, with every endpoint that counts in ``container``, and with
    each error as a problem. ``options`` are FastAPI's. Nothing that an endpoint needs
    is built before a request asks for it."""
    return put_together(container, **options).app


def put_together(container: Container, **options: Any) -> Assembling:
    """The app that ``make_app`` gives, and what can still be changed in it."""
    from ..problems.app import with_problems

    made = with_problems(options)
    for each in _in_order(container):
        try:
            made.app.add_api_route(
                each.path,
                _filled(container, each.function),
                methods=[each.method],
                **each.options,
            )
        except Exception as error:
            error.add_note(
                f"in {each.method} {each.path}, {place_of(each.function)}. A type that "
                "nothing provides is read as a part of the request"
            )
            raise
    return made


def _in_order(container: Container) -> list[Endpoint]:
    """The endpoints as they are tried: a more exact path first, since who writes
    ``/users/{id}`` may not know of a ``/users/me`` in another file. The app's own goes
    before a plugin's, also when the two name a part of the path differently."""
    meanings = container.meanings

    def apps(each: Endpoint) -> bool:
        return meanings.of_the_app(each.function.__module__)

    ordered: dict[tuple[str, str], Endpoint] = {}
    for each in sorted(
        _registered(container), key=lambda one: (_openness(one.path), not apps(one))
    ):
        where = (each.method, re.sub(r"{\w+", "{", each.path))
        first = ordered.setdefault(where, each)
        if first is not each and apps(first) == apps(each):
            raise Miswired(  # FastAPI would serve the first and never say so
                f"{each.method} {first.path} and {each.path} are one path: "
                f"{place_of(first.function)} and {place_of(each.function)}"
            )
    return list(ordered.values())


def _registered(container: Container) -> Iterator[Endpoint]:
    for label in container.names(Endpoint):

        def give(found: Any) -> Any:
            return found

        give.__annotations__ = {"found": Annotated[Endpoint, Label(label)]}
        # By the name that it has there: it may have been moved.
        method, _, path = label.partition(" ")
        yield replace(container.build_now(give), method=method, path=path)


def _openness(path: str) -> list[int]:
    """For each part of ``path``: whether it is a text, a parameter, or all the rest."""
    parts = path.split("/")
    return [("{" in part) + (":path}" in part) for part in parts]


def _filled(container: Container, function: Callable[..., Any]) -> Callable[..., Any]:
    """``function`` as FastAPI sees it: without the parameters that ``container`` fills.

    They come by one dependency that yields, so that what lives for a request is closed
    after the answer is sent, a stream included.
    """
    from fastapi import Depends, params

    symbols = container.needs_of(function)
    if not symbols:
        return function
    signature = inspect.signature(function, eval_str=True)
    # Whoever writes Annotated[X, Depends(...)] or Body() asks FastAPI for it.
    marks = (params.Depends, params.Param, params.Body)
    for name in list(symbols):
        extras = getattr(signature.parameters[name].annotation, "__metadata__", ())
        if any(isinstance(extra, marks) for extra in extras):
            del symbols[name]

    async def needs() -> AsyncIterator[dict[str, Any]]:
        async with container.in_call():
            yield {
                name: await container.resolve(symbol, asker=function)
                for name, symbol in symbols.items()
            }

    asked = [p for p in signature.parameters.values() if p.name not in symbols]
    hidden = inspect.Parameter(
        _NEEDS,
        inspect.Parameter.KEYWORD_ONLY,
        annotation=Annotated[dict[str, Any], Depends(needs)],
    )

    filled = _wrapped(function)
    filled.__signature__ = signature.replace(parameters=[*asked, hidden])  # type: ignore[attr-defined]
    return filled


def _wrapped(function: Callable[..., Any]) -> Any:
    """``function``, called with its needs beside what the request gave. It is of the
    same kind, since FastAPI awaits one, runs one in a thread and streams another."""
    if inspect.isasyncgenfunction(function):

        @functools.wraps(function)
        async def filled(**given: Any) -> Any:
            async for each in function(**given.pop(_NEEDS), **given):
                yield each

    elif inspect.isgeneratorfunction(function):

        @functools.wraps(function)
        def filled(**given: Any) -> Any:
            yield from function(**given.pop(_NEEDS), **given)

    elif inspect.iscoroutinefunction(function):

        @functools.wraps(function)
        async def filled(**given: Any) -> Any:
            return await function(**given.pop(_NEEDS), **given)

    else:

        @functools.wraps(function)
        def filled(**given: Any) -> Any:
            return function(**given.pop(_NEEDS), **given)

    return filled
