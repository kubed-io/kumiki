"""What an app was started with and nothing takes, above all a mistyped flag.

It is a warning and no error, since only the main function knows whom it hands the rest
of the line to. And it isn't said while something may still take it: a flag that some
command has, or a module that is installed and that nobody has loaded by then.
"""

from __future__ import annotations

import logging
import weakref
from collections.abc import Iterable
from typing import TYPE_CHECKING, Annotated

from ..errors import KubedError
from ..registry import registry
from ..registry.given import AppArguments
from ..registry.inputs import Arguments, Input, flag_of, inputs_of, written
from ..registry.running import Command
from ..registry.symbols import Label
from ..settings.declared import Declared

if TYPE_CHECKING:
    from .container import Container

log = logging.getLogger("kubed.core")

_SAID = "the app was started with what it doesn't know: %s"


def warn_of_the_line(container: Container, line: Arguments) -> None:
    """For a command that is given ``line``, when what loads modules before it has had
    its turn."""
    keys = container.meanings.settings
    given = container.values.get(AppArguments)
    if given is None or given.told or not given.words:
        return
    if given.words == line.words:  # the command takes them, or refuses them
        given.told = True
        return
    if not given.flags and not keys.there().words:  # a word may be for anybody
        return
    keys.given()
    said = []
    if flags := {flag_of(each): None for each in given.flags if each not in line.words}:
        known = _known(container)
        left = [each for each in flags if known is not None and each not in known]
        said += [f"nothing takes {', '.join(left)}"] if left else []
    may_come = bool(said) and bool(container.meanings.unloaded())
    if more := _words_left(container, given):
        said.append(f"no setting has a place for the last {more} of its words")
    if given.at_the_end is not None:
        given.at_the_end.detach()
    if may_come:  # with a module, so this is told when the app is gone, or the process
        text = " and ".join(said)
        given.at_the_end = weakref.finalize(given, log.warning, _SAID, text)
    elif said:
        given.told = True
        log.warning(_SAID, " and ".join(said))


def _words_left(container: Container, given: AppArguments) -> int:
    """How many words are for no key, when there is one that takes a word. In another
    app they are for a command, or for the main function."""
    places = container.meanings.settings.there().words
    takes_all = any(each.many for those in places.values() for each in those.values())
    return 0 if not places or takes_all else given.more_than(max(places))


def _known(container: Container) -> set[str] | None:
    """Every flag that a command has here, and each that another app of the process or a
    module that isn't loaded has. None when a command reads the line by itself, so that
    nobody can tell."""
    known: set[str] = set()
    for name in container.names(Command):
        try:
            symbol = Annotated[Command, Label(name)]
            command: Command = container._now(symbol, (), None)
            if not command.stands_in and command.reads_the_line:
                return None
            for _, inputs in command.takes():
                known |= _flags(inputs)
        except KubedError:  # for whoever runs it
            return None
    for each in list(registry.CLASSIFIERS):
        if container.meanings.counts(each.file) or not each.live:
            continue
        if isinstance(each, Declared):
            try:
                parts = container.meanings.settings.bound(each).inputs
            except KubedError:  # for whoever asks for it there
                continue
            for one in parts:
                known |= set(written(one.arg, one.kind)) if one.arg else set()
        elif hasattr(each, "owner"):
            known |= _flags(inputs_of(each.made))
    return known


def _flags(inputs: Iterable[Input]) -> set[str]:
    return {
        w for each in inputs for flag in each.flags for w in written(flag, each.kind)
    }
