"""The setting ``logging``, which every app has."""

from __future__ import annotations

import inspect
import json
import logging
from typing import TYPE_CHECKING, Any, Literal

from ..configured import beside
from ..errors import Misconfigured
from ..interfaces.setting import Setting, value_of
from ..registry.symbols import Recipe
from ..settings.declared import coded, declared_by, of, symbol
from ..settings.definition import setting

if TYPE_CHECKING:
    from ..container import Container
    from ..registry.inputs import Arguments

Level = Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]


def _level(text: str) -> str:
    return text.strip().upper()


def _levels(text: str) -> Any:
    if text.lstrip().startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            raise ValueError("it isn't valid JSON") from None
    pairs = [each.partition("=") for each in text.split(",") if each.strip()]
    if not all(sign for _, sign, _ in pairs):
        raise ValueError("it is written as name=level,name=level, or as JSON")
    return {name: level for name, _, level in pairs}


@setting("logging")
class Logging:
    """What is logged, and how it looks.

    An app that wants another default says that: ``setting("logging.level",
    default="WARNING")``.
    """

    level: Level = setting(
        default="INFO",
        doc="The level that everything is logged from.",
        read=_level,
        env="LOG_LEVEL",
        arg="--log-level",
    )
    format: str = setting(
        default="text",
        doc="How a line looks: text, json, or a pattern with %(message)s in it.",
        env="LOG_FORMAT",
        arg="--log-format",
    )
    levels: dict[str, str] = setting(
        default={},
        doc="The level of single loggers, as in httpx=debug,acme=warning.",
        read=_levels,
        env="LOG_LEVELS",
        arg="--log-levels",
    )

    def __init__(self) -> None:
        self.format = _name_or_pattern(self.format)
        self.levels = {n.strip(): _level(each) for n, each in self.levels.items()}
        if "" in self.levels:
            raise ValueError("levels: the name of a logger is missing")
        known = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")
        for name, level in self.levels.items():
            if level not in known:
                raise ValueError(
                    f"levels: that of {name} is none of {', '.join(known)}"
                )


def _name_or_pattern(value: str) -> str:
    if value.lower() in ("text", "json"):
        return value.lower()
    from .formats import Text

    try:
        if "%(" not in value:
            raise ValueError
        logging.PercentStyle(value).validate()
        Text(value).format(logging.makeLogRecord(_ANY))
    except (ValueError, TypeError):
        raise ValueError(
            "format is neither text, json nor a pattern such as '%(name)s: %(message)s'"
        ) from None
    return value


_ANY = {"msg": "", "levelname": "INFO", "name": "any"}

NAME = "logging"
SYMBOL: Any = symbol(NAME)


def source_of(container: Container) -> Any:
    """What the setting comes from by now: a value or a recipe, or None when the app or
    a module took it away."""
    if not container.meanings.has(SYMBOL):
        return None
    for given in (container.overrides, container.values):
        if SYMBOL in given:
            return given[SYMBOL]
    meaning = container.meanings.of(SYMBOL)
    return meaning and meaning.recipe


def value_from(container: Container, source: Any, line: Arguments) -> Any:
    """What ``source`` gives for a run with ``line``.

    It is read beside the container, which would keep it: a module that is loaded later
    can still bring another.
    """
    if not isinstance(source, Recipe):
        return value_of(source)
    declared = declared_by(source)
    if declared is None or source.factory.needs_something:
        return container.build_now(_giving)
    settings = of(container)
    settings.beside.add(declared)
    it = settings.bound(declared)
    with beside(container, line) as service:
        found = None if service is None else service.read(it, {})
    if inspect.iscoroutine(found):
        found.close()
        raise Misconfigured(
            f"{NAME} has a reference that something in the container answers, and what "
            "is logged is known before that is built"
        )
    return value_of(coded(it, {}) if found is None else found)


def _giving(logging: Setting[Any]) -> Any:
    return logging.value
