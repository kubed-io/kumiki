"""What sets each value of a setting that ``kubed.core`` describes: its env vars, its
flags, its words and its places in the file."""

from __future__ import annotations

import typing
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any

from kubed.core.errors import Misconfigured, Miswired
from kubed.core.settings.declared import Bound
from kubed.core.settings.definition import UNSAID, check_defaults, flags_of
from kubed.core.settings.fields import (
    Changes,
    Path,
    Said,
    class_in,
    doc_of,
    fields_of,
    holds_secret,
    is_secret,
)
from kubed.core.settings.make import Refused

from ..plain.names import _default_arg, _default_env
from ..plain.parts import Part, _flag_kind, _shown

if TYPE_CHECKING:
    from kubed.core.settings.there import Settings

    from ..keys import Key


class Reads:
    """How one setting is read."""

    def __init__(self, it: Bound) -> None:
        self.it, self._key = it, None
        self.parts: list[Part] = list(parts_of((it.name,), it.said, it.changes))
        # Those that an env var, a flag or a word sets.
        self.inputs = [each for each in self.parts if can_be_set(each)]
        had: dict[str, str] = {}
        for part in self.inputs:
            for its in filter(None, (part.env, part.arg)):
                if (other := had.setdefault(its, part.path)) != part.path:
                    raise Miswired(f"{other} and {part.path} both have {its}")

    @property
    def key(self) -> Key:
        """What reads and checks it. It is made once, with the models of its classes."""
        if self._key is None:
            from .model import key_of

            it = self.it
            try:
                self._key = key_of(it.name, it.said, it.changes)
            except Miswired:
                raise
            except (TypeError, ValueError) as error:
                place = it.declared.place
                raise Miswired(f"{error}. It is from {place}") from None
        return self._key

    def refused(self, error: Refused, sources: Mapping[str, Any]) -> Misconfigured:
        """What a check of somebody's own says, with what sets what it is about: the
        settings that it names, or else those that somebody has set."""
        path, said = ".".join(error.path), f"{'.'.join(error.path)}: {error.said}"
        by_path = {each.path: each for each in self.parts}
        if (its := by_path.get(path)) is not None and can_be_set(its):
            return Misconfigured(f"{said}. It is set by {its.ways()}")
        if its is None:  # in a list or a mapping, which is set whole
            while path and path not in by_path:
                path = path.rpartition(".")[0]
            return Misconfigured(f"{said}. {path} is set by {by_path[path].ways()}")
        under = {
            each.path.rpartition(".")[2]: each
            for each in self.parts
            if each.path.rpartition(".")[0] == path and can_be_set(each)
        }
        about = [name for name in dict.fromkeys(error.words) if name in under]
        about = about or [n for n, each in under.items() if each.path in sources]
        ways = [
            f"{under[n].path} by {_shortly(under[n])}"
            for n in about or [*under][:_A_FEW]
        ]
        if not ways:
            return Misconfigured(said)
        *first, last = ways
        ways = [*first, f"and {last}"] if first else [last]
        return Misconfigured(f"{said}. {', '.join(ways).replace(' by ', _BY, 1)}")


def reads_of(settings: Settings, it: Bound) -> Reads:
    """Made once for each app."""
    if it.reads is None:
        try:
            it.reads = Reads(it)
        except (TypeError, ValueError) as error:
            raise settings.wrong(it.declared, error) from None
    return it.reads


_A_FEW = 4  # when nothing says which of its settings a check is about
_BY = " is set by "


def _shortly(part: Part) -> str:
    """Its env var and its flag."""
    word = part.word and f"word {part.word} of the line"
    return " or ".join(filter(None, (part.env, part.arg, word)))


def parts_of(
    path: Path,
    said: Said,
    changes: Changes,
    on_path: frozenset[type] = frozenset(),
    file: bool = True,
    default: Any = UNSAID,
) -> Iterator[Part]:
    """Every value that the setting at ``path`` is made of, and the names that set each.
    ``default`` is what is said for a class around it."""
    kind, how = said
    inner = class_in(kind) if "read" not in how else None
    group = inner is not None and inner not in on_path
    file = file and how.get("file", True)
    given = how.get("default", UNSAID) if default is UNSAID else default
    env, arg = (how.get(name) for name in ("env", "arg"))
    if not group:
        check_defaults(path, how)
        env = _default_env(path) if env is None else env
        arg = _default_arg(path) if arg is None else arg
    word = arg if type(arg) is int else None
    short = None
    if isinstance(arg, str):
        short, arg = flags_of(arg)
    secret = is_secret(said) or holds_secret(kind, set())
    made = "make" in how and default is UNSAID
    yield Part(
        ".".join(path),
        kind,
        env or None,
        None if word is not None else typing.cast(Any, arg) or None,
        _flag_kind(kind, as_text="read" in how),
        " ".join((how.get("doc") or (doc_of(inner) if group else "") or "").split()),
        None if secret or given is UNSAID or group else _shown(given),
        given is UNSAID and not made and not group,
        word,
        file,
        secret,
        short,
    )
    if group:
        assert inner is not None
        for name, its, more in fields_of(inner, changes):
            one = UNSAID
            if given is not UNSAID and given is not None:
                one = (
                    given.get(name, UNSAID)
                    if isinstance(given, Mapping)
                    else getattr(given, name)
                )
            yield from parts_of((*path, name), its, more, on_path | {inner}, file, one)


def can_be_set(part: Part) -> bool:
    return any(each is not None for each in (part.env, part.arg, part.word))
