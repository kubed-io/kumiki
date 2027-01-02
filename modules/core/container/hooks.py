"""Which hooks a moment has in one container, and in what order.

First those of the run, then the core's, the modules' and the app's (RULE-41). Within a
layer the files go by name, and in a file each goes as it is written, so the order
doesn't depend on what was loaded first.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Iterator
from typing import Any, NamedTuple
from weakref import WeakKeyDictionary

from ..errors import Miswired
from ..registry import changes, hooks
from ..registry.registry import Recorded
from ..registry.running import Command, made_by
from ..registry.symbols import label_of, type_of
from .changes import OWN
from .meanings import Meanings


class Found(NamedTuple):
    """A hook to call. ``held`` is what it is told apart by: itself, or for a method its
    object, which has to stay for as long as its ``id`` is used."""

    order: tuple[int, str, int]
    function: Any
    held: Any
    name: str = ""

    @property
    def key(self) -> tuple[int, str]:
        return id(self.held), self.name


class Hooks:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self.run: list[hooks.Hook] = []
        self.brought: list[tuple[type, hooks.Hook]] = []  # by a module in on_load

    def add(self, hook: hooks.Hook, module: type | None) -> None:
        if module is None:
            self.run.append(hook)
        else:
            self.brought.append((module, hook))

    def forget(self, module: type) -> None:
        self.brought = [each for each in self.brought if each[0] is not module]

    def next(
        self, moment: Any, things: Iterable[Any], called: dict[tuple[int, str], Found]
    ) -> Found | None:
        """The one to call now, of those that aren't in ``called``. It is worked out for
        each, since the one before may have loaded a module that brings more."""
        left = [f for f in self._of(moment, things) if f.key not in called]
        if not left:
            return None
        left.sort(key=lambda found: found.order)
        return left[-1 if getattr(moment, "last_first", False) else 0]

    def all(self, moment: Any, things: Iterable[Any]) -> list[Found]:
        """Each of them once, in order, for whoever asks them all at once."""
        found = {each.key: each for each in self._of(moment, things)}
        return sorted(found.values(), key=lambda each: each.order)

    def names(self, things: Iterable[Any]) -> dict[str, str]:
        """Each hook that there is, with the file that it is from before its name, and
        that file. Those of a class are there once it is made."""
        found = {
            hooks.called(each.function): each.file
            for each in hooks.HOOKS
            if self._counts(each)
        }
        for cls in {type(thing) for thing in things}:
            for name, file, _ in _methods(cls):
                found[hooks.called(getattr(cls, name))] = file
        return dict(sorted(found.items()))

    def _counts(self, each: Recorded) -> bool:
        return each.live and self.meanings.counts(each.file)

    def _removed(self, things: Iterable[Any]) -> dict[str, int]:
        """The hooks that somebody removed, each with the highest layer that did. A
        module removes what others bring, and nothing of the app's."""
        found: dict[str, int] = {}
        for each in (*changes.CHANGES, *self.meanings.changes.own):
            if type_of(each.old) is not hooks.Hook or not (
                each.own or self._counts(each)
            ):
                continue
            own = each.own and each.module is None
            rank = OWN if own else self.meanings.layer(each.file)
            for name in self._meant(label_of(each.old) or "", each, things):
                found[name] = max(rank, found.get(name, -1))
        return found

    def _meant(
        self, name: str, change: changes.Change, things: Iterable[Any]
    ) -> list[str]:
        """The hook that is called ``name``, with its file or without."""
        home = None if change.own else self.meanings.home(change.file)
        its = [
            each
            for each, file in self.names(things).items()
            if each == name or each.endswith(f".{name}")
            if home is None or self.meanings.home(file) != home  # which isn't meant
        ]
        if len(its) > 1 and name not in its:
            raise Miswired(
                f"{change.place} removes the hook {name!r}, and there are "
                f"{' and '.join(its)}: say which"
            )
        return its

    def _command(self, name: str) -> str:
        """What the command ``name`` is called by now. ``open_the_doors`` is also the
        function of that name, whose command is ``open-the-doors``."""
        now = self.meanings.followed(Command, name)
        if "_" in now and now not in self.meanings.labels(Command):
            return self.meanings.followed(Command, Command.__kubed_label__(now))
        return now

    def _of(self, moment: Any, things: Iterable[Any]) -> Iterator[Found]:
        def counts(each: hooks.Hook) -> bool:
            return meant(each.moment, each.names) and (not each.when or each.when())

        def meant(kind: type, names: hooks.Names) -> bool:
            if kind is not type(moment) or names is None:
                return kind is type(moment)
            # A command that was moved is meant by the name that it had as well, and one
            # with several names by each of them, whichever it was run by.
            now = [self._command(name) for name in names]
            if moment.command in now:
                return True
            its = made_by(self.meanings, moment.command)
            return its is not None and its in [
                made_by(self.meanings, name) for name in now
            ]

        gone = self._removed(things)
        for each in self.run:
            if counts(each):
                yield Found((-1, "", each.number), each.function, each)
        for module, each in self.brought:
            if counts(each):
                place = self.meanings.place(module.__module__)
                yield Found((*place, each.number), each.function, each)
        for each in list(hooks.HOOKS):
            if not meant(each.moment, each.names) or not each.live:
                continue
            if self.meanings.counts(each.file):
                place = self.meanings.place(each.file)
                if gone.get(hooks.called(each.function), -1) >= place[0]:
                    continue
                yield Found((*place, each.number), each.function, each)
        for thing in things:
            for name, file, marks in _methods(type(thing)):
                for kind, number, names in marks:
                    if meant(kind, names):
                        order = (*self.meanings.place(file), number)
                        its = hooks.called(getattr(type(thing), name))
                        if gone.get(its, -1) >= order[0]:
                            continue
                        yield Found(order, getattr(thing, name), thing, name)


_METHODS: WeakKeyDictionary[type, list[tuple[str, str, Any]]] = WeakKeyDictionary()


def _methods(cls: type) -> list[tuple[str, str, Any]]:
    """The hooks among the methods of ``cls``: the name, the file of the class that
    defines it last, and the moments that the nearest ``@hook`` names."""
    if cls not in _METHODS:
        files: dict[str, str] = {}
        marks: dict[str, Any] = {}
        for base in cls.__mro__:
            for name, member in vars(base).items():
                files.setdefault(name, base.__module__)
                if isinstance(member, (classmethod, staticmethod)):
                    member = member.__func__
                # Not getattr, which some objects answer for any name.
                marked = inspect.getattr_static(member, hooks.MARK, None)
                if marked:
                    marks.setdefault(name, marked)
        _METHODS[cls] = [(name, files[name], marks[name]) for name in marks]
    return _METHODS[cls]
