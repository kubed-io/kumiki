"""Inputs: parameters whose values come from the command line, an env var or a default.

An input has a definition beside its type, ``Annotated[str, Field(arg="--name")]``. The
container knows nothing of it but that it isn't a need. ``Arguments`` finds its value.
"""

from __future__ import annotations

import argparse
import inspect
import os
import typing
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import Invalid, Miswired
from .annotations import _parameters
from .symbols import need_of, type_of

_EMPTY = inspect.Parameter.empty


@dataclass(frozen=True)
class Input:
    """One input. It has no ``flags`` when it is a positional one."""

    name: str
    type: Any
    flags: tuple[str, ...]
    env: str | None
    default: Any
    line: bool = True  # else it comes from the env var alone
    doc: str = ""

    @property
    def said(self) -> str:
        return self.flags[-1] if self.flags else self.name.upper()

    @property
    def shape(self) -> Any:
        """Its type without ``| None``, by which it is read."""
        return type_of(need_of(self.type)[0])

    @property
    def many(self) -> bool:
        return typing.get_origin(self.shape) in (list, tuple, set)


def input_of(parameter: inspect.Parameter) -> Input | None:
    """What ``parameter`` is defined as, or None: it is a need, or for code alone."""
    for extra in getattr(parameter.annotation, "__metadata__", ()):
        given = getattr(extra, "json_schema_extra", None)
        if not isinstance(given, Mapping) or not {"env", "arg"} & set(given):
            continue
        arg = given.get("arg") or ""
        default = parameter.default
        if default is _EMPTY and not getattr(extra, "is_required", lambda: True)():
            default = extra.get_default(call_default_factory=True)
        return Input(
            parameter.name,
            parameter.annotation,
            tuple(sorted(arg.split(), key=len)) if arg.startswith("-") else (),
            given.get("env"),
            default,
            line=bool(arg),
            doc=" ".join((getattr(extra, "description", None) or "").split()),
        )
    return None


def inputs_of(factory: Any) -> list[Input]:
    return [found for p in _parameters(factory) if (found := input_of(p)) is not None]


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> typing.NoReturn:
        raise Invalid(message)


class Arguments:
    """What is left of the command line. Each that takes some leaves the rest.

    A command that needs this keeps the line open, for another one that it calls. Any
    other command ends it: what is left then is a mistake.
    """

    def __init__(self, words: Sequence[str] = ()) -> None:
        words = list(words)
        at = words.index("--") if "--" in words else len(words)
        self.left = words[:at]
        self._literal = words[at + 1 :]  # none of these is a flag
        self._taken: dict[str, tuple[Input, Any]] = {}

    def word(self) -> str:
        """Takes the next word, or gives ``""`` when there is none. A flag before it is
        refused, since nobody can tell yet whether what follows is its value."""
        if self.left and self.left[0].startswith("-"):
            raise Invalid(f"{self.left[0]} is for nothing that comes before it")
        return (self.left or self._literal or [""]).pop(0)

    def take(self, who: str, inputs: Iterable[Input]) -> dict[str, Any]:
        """The values of ``inputs``: from the line, else the env var, else the
        default."""
        inputs = list(inputs)
        self.read(who, inputs)
        found = {}
        for each in inputs:
            raw: Any = self._taken.get(_key(who, each), (None, None))[1]
            source = each.said
            if raw is None and each.env and os.environ.get(each.env):
                raw, source = os.environ[each.env], each.env
            if raw is not None:
                found[each.name] = _typed(each, raw, source)
            elif each.default is not _EMPTY:
                found[each.name] = each.default
            else:
                either = [each.said] if each.line else []
                either += [each.env] if each.env else []
                raise Invalid(f"{who} needs {' or '.join(either)}")
        return found

    def read(self, who: str, inputs: Iterable[Input]) -> None:
        """Takes the words of ``inputs`` and keeps them. A flag has one owner, unless
        two have the same definition, and then both get its value."""
        parser = _Parser(
            prog=who,
            add_help=False,
            allow_abbrev=False,
            argument_default=argparse.SUPPRESS,
        )
        wanted: dict[str, Input] = {}
        for each in inputs:
            if not each.line:
                continue
            owner = self._taken.get(_key(who, each))
            if owner is not None:
                if (owner[0].flags, owner[0].shape) != (each.flags, each.shape):
                    raise Miswired(f"{who} wants {each.said}, which is taken already")
                continue
            dest = f"i{len(wanted)}"
            wanted[dest] = each
            if not each.flags:
                parser.add_argument(dest, nargs="*" if each.many else "?")
            elif each.shape is bool:
                on_and_off = argparse.BooleanOptionalAction
                parser.add_argument(*each.flags, dest=dest, action=on_and_off)
            elif each.many:
                parser.add_argument(*each.flags, dest=dest, action="append")
            else:
                parser.add_argument(*each.flags, dest=dest)
        read, self.left = parser.parse_known_args(self.left)
        for dest, each in wanted.items():
            value = vars(read).get(dest) or None if each.many else vars(read).get(dest)
            if not each.flags and self._literal and (each.many or value is None):
                value = (value or []) + self._literal if each.many else self._literal[0]
                del self._literal[: None if each.many else 1]
            self._taken[_key(who, each)] = (each, value)

    def end(self, who: str) -> None:
        """Nothing comes after this: what is left is an error."""
        if left := [*self.left, *self._literal]:
            raise Invalid(f"{who} doesn't take {' '.join(left)}")


def _key(who: str, each: Input) -> str:
    """A flag is the same for all, and a positional one is its command's."""
    return each.said if each.flags else f"{who} {each.said}"


def _typed(each: Input, raw: Any, source: str) -> Any:
    from pydantic import TypeAdapter, ValidationError

    adapter = TypeAdapter(each.type)
    try:
        return adapter.validate_python(raw)
    except ValidationError as error:
        try:
            return adapter.validate_json(raw)
        except ValidationError:
            why = error.errors()[0]["msg"]
        raise Invalid(f"{source}: {why}") from None
