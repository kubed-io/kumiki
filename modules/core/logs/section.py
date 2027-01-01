"""The section ``logging`` of the config."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from pydantic import field_validator
from pydantic_core import PydanticCustomError

from kubed.config import Config, Field, NoDecode

from .formats import Text
from .key import FORMAT, LEVEL, LEVELS, Level, Setting


def _as(one: Setting) -> Any:
    return Field(one.default, doc=one.doc, env=one.env, arg=one.arg)


class Logging(Config):
    """What is logged, and how it looks.

    An app that wants another default declares the section again:

        @config("logging")
        class Quieter(Logging):
            level: Level = Field("WARNING", env="LOG_LEVEL", arg="--log-level")
    """

    level: Level = _as(LEVEL)
    format: str = _as(FORMAT)
    levels: Annotated[dict[str, Level], NoDecode] = _as(LEVELS)

    @field_validator("level", mode="before")
    @classmethod
    def _in_any_case(cls, value: Any) -> Any:
        return _upper(value)

    @field_validator("format")
    @classmethod
    def _name_or_pattern(cls, value: str) -> str:
        if value.lower() in ("text", "json"):
            return value.lower()
        try:
            if "%(" not in value:
                raise ValueError
            logging.PercentStyle(value).validate()
            Text(value).format(logging.makeLogRecord(_ANY))
        except (ValueError, TypeError):
            raise _wrong(
                "it is neither text, json nor a pattern such as '%(name)s: %(message)s'"
            ) from None
        return value

    @field_validator("levels", mode="before")
    @classmethod
    def _typed_by_a_person(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = _read(value)
        if not isinstance(value, dict):
            return value
        levels = {_strip(name): _upper(level) for name, level in value.items()}
        if "" in levels:
            raise _wrong("the name of a logger is missing")
        return levels


def _wrong(text: str) -> PydanticCustomError:
    return PydanticCustomError("logging", text)  # type: ignore[arg-type]


_ANY = {"msg": "", "levelname": "INFO", "name": "any"}


def _read(text: str) -> Any:
    if text.lstrip().startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            raise _wrong("it isn't valid JSON") from None
    pairs = [each.partition("=") for each in text.split(",") if each.strip()]
    if not all(sign for _, sign, _ in pairs):
        raise _wrong("it is written as name=level,name=level, or as JSON")
    return {name: level for name, _, level in pairs}


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _upper(value: Any) -> Any:
    return value.strip().upper() if isinstance(value, str) else value
