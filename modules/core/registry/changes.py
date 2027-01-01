"""``remove`` and ``move``: what an app doesn't want of what others register, or wants
by another label.

A change is recorded and not carried out, since what it is about may come later. Each
container works out what is left, and what each thing is called there.
"""

from __future__ import annotations

import sys
from typing import Annotated, Any

from ..settings.definition import Definition
from ..settings.fields import is_setting_class
from ..settings.held import Setting
from .registry import Recorded
from .symbols import Label, label_of, name_of, symbol_of, type_of


class Change(Recorded):
    """That ``old`` is gone, or is called ``new``. ``own`` is one that was done to a
    container, and isn't written at the top of a file."""

    def __init__(self, old: Any, new: Any, caller: Any, *, own: bool = False) -> None:
        super().__init__(None, caller.f_globals.get("__name__", ""))
        self.old, self.new, self.own = old, new, own
        self.module: type | None = None  # that was being loaded
        self.place = f"{self.file} ({caller.f_code.co_filename}:{caller.f_lineno})"

    @classmethod
    def removes(cls, kind: Any, label: str | None, **how: Any) -> Change:
        _check(kind, "remove")
        return cls(_labelled(kind, label), None, sys._getframe(2), **how)

    @classmethod
    def moves(cls, kind: Any, old: str | None, new: str | None, **how: Any) -> Change:
        _check(kind, "move")
        if label_of(kind) is not None:
            raise TypeError(f"move takes a type and two labels, not {name_of(kind)}")
        if old == new:
            called = "no label" if old is None else f"the label {old!r}"
            raise ValueError(f"{name_of(kind)} is moved from {called} to the same")
        froms = _labelled(kind, old), _labelled(kind, new)
        return cls(*froms, sys._getframe(2), **how)


# Append-only, as CLASSIFIERS is.
CHANGES: list[Change] = []


def remove(kind: Any, label: str | None = None) -> None:
    """Has nothing provide ``kind``, or the one of it with ``label``, for each app that
    the file which says so counts in. Whoever asks for it is told who removed it.

    An app's counts for whatever the core and the modules bring, whenever that is
    loaded. A module's counts for the core and the other modules. What the same package
    registers under that symbol itself isn't meant, and so takes its place. A command
    goes with those whose names begin with its words.

    It is for the top of a file. ``container.remove`` is for one app alone.
    """
    _record(Change.removes(kind, label), "remove")


def move(kind: Any, old: str | None, new: str | None) -> None:
    """Gives what has the label ``old`` the label ``new``, for the same things and the
    same apps as ``remove``. Whoever asks by the old one gets the very same thing.

    ``None`` is no label: from there, the type alone still stands for it when no other
    default is set, and to there, it becomes what the type alone stands for. What others
    register under ``new`` is replaced, as by registering there. The files of an app
    go by name, and in a file each goes on from those that are written before it.
    """
    _record(Change.moves(kind, old, new), "move")


def _record(change: Change, name: str) -> None:
    if sys._getframe(2).f_code.co_name != "<module>":
        # It would stay for every app in the process, each time the function runs.
        raise TypeError(
            f"{name}() is for the top of a file, and {change.place} is in a function "
            f"or a class: use container.{name}(...) there"
        )
    CHANGES.append(change)


def _check(kind: Any, name: str) -> None:
    if isinstance(kind, str):
        raise TypeError(f"{name} takes a type before the label, and not {kind!r} alone")
    if is_setting_class(type_of(kind)) or isinstance(kind, Definition):
        raise TypeError(
            f"a setting goes by its name, whoever asks for it: {name}(Setting, ...), "
            f"and not {name}({name_of(kind)})"
        )


def _labelled(kind: Any, label: str | None) -> Any:
    symbol = symbol_of(kind if label is None else Annotated[kind, Label(label)])
    if symbol is Setting:
        raise TypeError("a setting is only ever asked for by its name")
    return symbol
