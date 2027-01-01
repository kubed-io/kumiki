"""The key ``logging`` of the config, which every app has.

What sets it, and what it is when nothing does, is said here and not in the class in
``section.py``. So an app that sets none of it has its logging without pydantic, which
takes longer to import than all of the core.
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, Literal

from ..errors import Misconfigured
from ..registry import registry
from ..registry.given import AppArguments
from ..registry.inputs import Arguments
from ..registry.keys import CONFIG_FILE, CONFIG_FLAG, declared_by, key_file
from ..registry.later import Later, Setting
from ..registry.symbols import Label, Property, Recipe

if TYPE_CHECKING:
    from ..container import Container

NAME = "logging"
SYMBOL: Any = Annotated[Property, Label(NAME)]

Level = Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]


LEVEL = Setting(
    *("logging.level", Level, "LOG_LEVEL", "--log-level"),
    "The level that everything is logged from.",
    "INFO",
)
FORMAT = Setting(
    *("logging.format", str, "LOG_FORMAT", "--log-format"),
    "How a line looks: text, json, or a pattern with %(message)s in it.",
    "text",
)
LEVELS = Setting(
    *("logging.levels", dict[str, Level], "LOG_LEVELS", "--log-levels"),
    "The level of single loggers, as in httpx=debug,acme=warning.",
    {},
)
SETTINGS = (LEVEL, FORMAT, LEVELS)


def _section() -> type:
    from .section import Logging

    return Logging


OURS = Later(NAME, SETTINGS, _section)
registry.CLASSIFIERS.append(OURS)


def source_of(container: Container) -> Any:
    """What the section comes from by now: a value or a recipe, or None when the app or
    a module took it away."""
    if not container.meanings.has(SYMBOL):
        return None
    for given in (container.overrides, container.values):
        if SYMBOL in given:
            return given[SYMBOL]
    meaning = container.meanings.of(SYMBOL)
    return meaning and meaning.recipe


def section_of(container: Container, source: Any, words: Sequence[str]) -> Any:
    """What ``source`` gives for a run with ``words``.

    It is read beside the container, which would keep it: a module that is loaded later
    can still bring another.
    """
    if not isinstance(source, Recipe):
        return source
    if (declared := declared_by(source)) is None:
        return container.build_now(_giving)
    keys, values = container.meanings.keys, container.values
    keys.by_code.beside.add(declared)
    given = values.get(AppArguments)
    every = [*(given.words if given else ()), *words]
    if declared is OURS and _nothing_set(every) and not keys.by_code.sets.get(OURS):
        return SimpleNamespace(
            **{s.path.partition(".")[2]: s.default for s in SETTINGS}
        )
    its = {CONFIG_FLAG, *(one.arg for one in keys.named(declared).settings)}
    line, was = Arguments(words), values.get(Arguments)
    line.lift({flag: each for flag, each in keys.there().owned.items() if flag in its})
    values[Arguments] = line
    try:
        found = source.factory(container=container, file=key_file(container))
    finally:
        values.pop(Arguments)
        if was is not None:
            values[Arguments] = was
    if inspect.iscoroutine(found):
        found.close()
        raise Misconfigured(
            f"{NAME} has a reference that something in the container answers, and what "
            "is logged is known before that is built"
        )
    return found


def _giving(logging: Property[Any]) -> Any:
    return logging


def _nothing_set(words: Sequence[str], environ: Mapping[str, str] = os.environ) -> bool:
    flags = {CONFIG_FLAG, *(one.arg for one in SETTINGS)}
    names = (CONFIG_FILE, *(one.env for one in SETTINGS))
    return flags.isdisjoint(word.partition("=")[0] for word in words) and not any(
        environ.get(name or "", "").strip() for name in names
    )
