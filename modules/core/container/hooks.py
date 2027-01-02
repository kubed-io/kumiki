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

from ..registry import hooks
from ..registry.running import Command, made_by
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
                yield Found((*place, each.number), each.function, each)
        for thing in things:
            for name, file, marks in _methods(type(thing)):
                for kind, number, names in marks:
                    if meant(kind, names):
                        order = (*self.meanings.place(file), number)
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
