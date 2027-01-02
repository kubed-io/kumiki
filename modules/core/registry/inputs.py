"""Inputs: parameters whose values come from the command line, an env var or a default.

An input has a definition beside its type, ``Annotated[str, Field(arg="--name")]``. The
container knows nothing of it but that it isn't a need. ``Arguments`` finds its value.
"""

from __future__ import annotations

import argparse
import inspect
import os
import re
import typing
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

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

    @property
    def kind(self) -> str:
        """How its flag is written, as an ``Owned`` says it."""
        return "switch" if self.shape is bool else "repeated" if self.many else "value"


def input_of(parameter: inspect.Parameter) -> Input | None:
    """What ``parameter`` is defined as, or None: it is a need, or for code alone."""
    for extra in getattr(parameter.annotation, "__metadata__", ()):
        given = getattr(extra, "json_schema_extra", None)
        if not isinstance(given, Mapping) or not {"env", "arg"} & set(given):
            continue
        arg = given.get("arg") or ""
        if not isinstance(arg, str):
            raise Miswired(
                f"{parameter.name} has arg={arg!r}, which is for a setting. A "
                'command\'s words go by its parameters, each with arg="name"'
            )
        if taken := [each for each in arg.split() if each in HELP]:
            raise Miswired(
                f"{parameter.name} has arg={arg!r}, and {taken[0]} is the app's own"
            )
        default = parameter.default
        if default is _EMPTY and not getattr(extra, "is_required", lambda: True)():
            default = extra.get_default(call_default_factory=True)
        return Input(
            parameter.name,
            parameter.annotation,
            tuple(sorted(arg.split(), key=len)) if arg.startswith("-") else (),
            given.get("env") or None,
            default,
            line=bool(arg),
            doc=" ".join((getattr(extra, "description", None) or "").split()),
        )
    return None


def inputs_of(factory: Any) -> list[Input]:
    return [found for p in _parameters(factory) if (found := input_of(p)) is not None]


class Owned(NamedTuple):
    """A flag of a setting, which may stand anywhere in the line of any command."""

    input: Input
    kind: str  # "value", "switch" or "repeated"
    whose: str

    @property
    def flag(self) -> str:
        return self.input.flags[-1]

    @property
    def written(self) -> tuple[str, ...]:
        return (*self.input.flags[:-1], *written(self.flag, self.kind))


def written(flag: str, kind: str) -> tuple[str, ...]:
    """How ``flag`` can be written: a switch can be turned off too."""
    off = kind == "switch" and flag.startswith("--")
    return (flag, f"--no-{flag[2:]}") if off else (flag,)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> typing.NoReturn:
        raise Invalid(message)


class Arguments:
    """What is left of the command line. Each that takes some leaves the rest.

    A command that needs this keeps the line open, for another one that it calls. Any
    other command ends it: what is left then is a mistake.
    """

    def __init__(self, words: Sequence[str] = ()) -> None:
        self.words = words = list(words)
        at = words.index("--") if "--" in words else len(words)
        self.left = words[:at]
        self._literal = words[at + 1 :]  # none of these is a flag
        self._taken: dict[str, tuple[Input, Any]] = {}
        self.owned: Mapping[str, Owned] = {}  # the flags of settings
        self.settings: dict[str, Any] = {}  # the text of those that were given
        self.behind: Callable[[], Arguments | None] = lambda: None  # the app's own
        self.running = False  # the hooks before the command were called

    def word(self) -> str:
        """Takes the next word, or gives ``""`` when there is none. A flag before it is
        refused, since nobody can tell yet whether what follows is its value."""
        if self.left and self.left[0].startswith("-"):
            raise Invalid(
                f"{without_values(self.left[:1])} is for nothing that comes before it"
            )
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

    def lift(self, owned: Mapping[str, Owned]) -> list[str]:
        """Takes the flags of settings, as text, from wherever they stand, and says
        which there were."""
        if not self.left or not owned:
            self.owned = owned
            return []
        parser = _parser("the line")
        dests: dict[str, str] = {}
        there: set[str] = set()
        for flag, each in owned.items():
            if there.isdisjoint(each.written):  # else whoever takes either is told
                there.update(each.written)
                dests[flag] = f"k{len(dests)}"
                _add(parser, each.input.flags, dests[flag], each.kind)
        read, self.left = parser.parse_known_args(self.left)
        self.owned = owned
        found = {f: vars(read)[dest] for f, dest in dests.items() if dest in read}
        self.settings |= found
        return list(found)

    def _of_a_key(self, who: str, each: Input) -> bool:
        """Whether ``each`` is a setting's flag too, and the very same. An error when
        it only looks alike."""
        mine = {w for flag in each.flags for w in written(flag, each.kind)}
        for owned in self.owned.values():
            if mine.isdisjoint(owned.written):
                continue
            if (each.flags, each.shape) != (owned.input.flags, owned.input.shape):
                raise Miswired(
                    f"{who} and {owned.whose} both have the flag {owned.flag}, and not "
                    "the same. One of them has to have another"
                )
            text = self.settings.get(owned.flag)
            if text is None and (behind := self.behind()) is not None:
                text = behind.settings.get(owned.flag)
            self._taken[_key(who, each)] = (each, text)
            return True
        return False

    def read(self, who: str, inputs: Iterable[Input]) -> None:
        """Takes the words of ``inputs`` and keeps them. A flag has one owner, unless
        two have the same definition, and then both get its value."""
        parser = _parser(who)
        wanted: dict[str, Input] = {}
        for each in inputs:
            if not each.line or (each.flags and self._of_a_key(who, each)):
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
            else:
                _add(parser, each.flags, dest, each.kind)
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
            raise Invalid(f"{who} doesn't take {without_values(left)}")


def without_values(words: Iterable[str]) -> str:
    """``words`` to say that they are wrong. From the first flag on it has the flags
    alone, since what comes after one that is mistyped can be a secret."""
    said, after = [], False
    for word in words:
        after = after or is_flag(word)
        if is_flag(word):
            said.append(flag_of(word))
        elif not after:
            said.append(word)
    return " ".join(said)


HELP = ("--help", "-h")  # asks what there is, wherever it is on the line


def is_flag(word: str) -> bool:
    return re.match(r"-[^\d\s]", word) is not None


def flag_of(word: str) -> str:
    """The flag in ``word``, without its value, which one letter has right behind it."""
    word = re.split(r"[=\s]", word)[0]
    return word if word.startswith("--") else word[:2]


def _parser(who: str) -> _Parser:
    return _Parser(
        prog=who,
        add_help=False,
        allow_abbrev=False,
        argument_default=argparse.SUPPRESS,
    )


_ACTIONS: dict[str, Any] = {
    "switch": argparse.BooleanOptionalAction,
    "repeated": "append",
    "value": "store",
}


def _add(parser: _Parser, flags: Iterable[str], dest: str, kind: str) -> None:
    parser.add_argument(*flags, dest=dest, action=_ACTIONS[kind])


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
