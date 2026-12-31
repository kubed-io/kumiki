"""The FastAPI app of a container: every endpoint, with its needs filled in."""

from __future__ import annotations

import functools
import inspect
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Annotated, Any

from kubed.core.registry.symbols import place_of

from . import endpoints

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

_NEEDS = "_kubed_needs"


def make_app(container: Container, **options: Any) -> FastAPI:
    """FastAPI's own app, with every endpoint that is registered. ``options`` are
    FastAPI's. Nothing that an endpoint needs is built before a request asks for it."""
    from fastapi import FastAPI

    app = FastAPI(**options)
    taken: dict[tuple[str, str], Callable[..., Any]] = {}
    for each in endpoints.ENDPOINTS:
        where = (each.method, each.path)
        if where in taken:  # FastAPI would serve the first and never say so
            raise ValueError(
                f"{each.method} {each.path} is registered twice: "
                f"{place_of(taken[where])} and {place_of(each.function)}"
            )
        taken[where] = each.function
        try:
            app.add_api_route(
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
    return app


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
