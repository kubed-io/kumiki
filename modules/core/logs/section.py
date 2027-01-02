"""The setting ``logging``, which every app has."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Literal

from ..errors import Misconfigured, Missing
from ..registry.inputs import Arguments
from ..settings.declared import coded, declared_by, of, symbol
from ..settings.definition import setting

if TYPE_CHECKING:
    from ..container import Container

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


def before(container: Container) -> Any:
    """What the setting is until the modules are loaded, as one can bring another: what
    the code says. None when it was taken away."""
    meaning: Any = container.meanings.has(SYMBOL) and container.meanings.of(SYMBOL)
    if not meaning:
        return None
    declared = declared_by(meaning.steps[0])
    if declared is None or declared.made.needs_something:
        return Logging()
    return coded(of(container).bound(declared), {}).value


def after(container: Container, line: Arguments) -> Any:
    """What it is from then on, by the app's service, for a run with ``line``. The
    container doesn't keep it for that, so the next run can have another."""
    meanings, kept = container.meanings, SYMBOL in container.built
    if not meanings.has(SYMBOL):
        return None
    was, container.values[Arguments] = container.values.get(Arguments), line
    try:
        found = container._now(SYMBOL, (), None)
    except Missing as error:
        if not error.waits:
            raise
        raise Misconfigured(
            f"{NAME} has a reference that something in the container answers, and what "
            "is logged is known before that is built"
        ) from None
    finally:
        del container.values[Arguments]
        if was is not None:
            container.values[Arguments] = was
    of(container).of_a_run.add(SYMBOL)
    if not kept and container.forget(found):
        del meanings.built[SYMBOL]
    return found.value
