"""``@parser``: puts what reads a format in the container, under its names."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Annotated, TypeVar

from ..interfaces.parser import Parser
from . import registry
from .symbols import Label, name_of

P = TypeVar("P", bound=type[Parser])


def parser(*formats: str) -> Callable[[P], P]:
    """Registers a ``Parser`` under each of ``formats``, such as ``"yaml", "yml"``. The
    case of one plays no part. An app's goes before a module's, and that before the
    core's."""
    if not formats or not all(isinstance(e, str) and e.strip(". ") for e in formats):
        raise TypeError('@parser takes the names of its format, as in @parser("xml")')

    def record(cls: P) -> P:
        if not (inspect.isclass(cls) and issubclass(cls, Parser)):
            raise TypeError(f"@parser is for a Parser, and not {name_of(cls)}")
        registry._check(cls, "@parser")
        for each in formats:
            symbol = Annotated[Parser, Label(each.lower().lstrip("."))]
            registry.CLASSIFIERS.append(registry.Classifier(cls, symbol))
        return cls

    return record
