"""How the framework asks the app's ``ConfigService`` for what nobody else does: to take
its own out of a line, to say what that is, and to read the setting of the log."""

from __future__ import annotations

import inspect
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from copy import copy
from typing import TYPE_CHECKING, Any

from .interfaces.config import ConfigService
from .registry.given import AppArguments
from .registry.inputs import Arguments, is_flag
from .registry.traits import make

if TYPE_CHECKING:
    from .container.container import Container


def has_own(container: Container, method: str, words: Sequence[str] = ()) -> bool:
    """Whether the app's service has something of its own to say by ``method``, for a
    line of these ``words``.

    One that leaves that to the interface isn't made for it, since what it reads when it
    is made is for who asks it for something. What a function gives can't be told before
    it is there, so that is asked only when there is a flag, which may be its own."""
    if not container.meanings.has(ConfigService):
        return False
    for there in (container.overrides, container.values, container.built):
        if ConfigService in there:
            return not _leaves(type(there[ConfigService]), method)
    meaning = container.meanings.of(ConfigService)
    made = [each.factory for each in meaning.steps if each] if meaning else []
    if any(inspect.isclass(each) and not _leaves(each, method) for each in made):
        return True
    given = container.values.get(AppArguments)
    flags = any(map(is_flag, [*words, *(given.words if given else ())]))
    return flags and not all(map(inspect.isclass, made))


def _leaves(cls: type, method: str) -> bool:
    return getattr(cls, method, None) is getattr(ConfigService, method)


async def take_out(container: Container, line: Arguments) -> None:
    """Takes what is the config's own out of the line of a run."""
    if has_own(container, "take", line.words):
        (await container.resolve(ConfigService)).take(line)


@contextmanager
def beside(container: Container, line: Arguments) -> Iterator[ConfigService | None]:
    """A copy of the app's service, if that reads, for a run with ``line``. The
    container doesn't keep one for it, so a module can still bring another."""
    values, meaning = container.values, container.meanings.of(ConfigService)
    was, values[Arguments] = values.get(Arguments), line
    try:
        service: Any = None
        if has_own(container, "read", line.words):
            base = meaning.steps[0] if meaning else None
            if base is None or ConfigService in container.built:
                service = container._now(ConfigService, (), None)
            else:
                needs = container._arguments_now(base.factory, ())
                service = make(base.factory, needs)
        yield copy(service)
    finally:
        values.pop(Arguments)
        if was is not None:
            values[Arguments] = was
