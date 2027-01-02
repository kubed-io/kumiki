"""Where the settings that there are can come from: who has each env var, flag and word,
and the config file's schema. No value is read for it."""

from __future__ import annotations

import typing
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from kubed.core.errors import Miswired
from kubed.core.registry.inputs import Input, Owned
from kubed.core.registry.symbols import name_of
from kubed.core.settings.declared import Declared, symbol

from .parts import Reads, reads_of

if TYPE_CHECKING:
    from kubed.core.settings.there import Settings

    from ..plain.parts import Part

CONFIG_FILE = "CONFIG_FILE"  # names the config file, and so does this flag
CONFIG_FLAG = "--config-file"


class Places:
    """Those of the settings that there are by now, whose types are read for it."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.envs: dict[str, dict[str, None]] = {}  # who reads each, by name
        self.flags: dict[str, dict[str, None]] = {}
        self.owned: dict[str, Owned] = {}
        self.words: dict[int, dict[str, Input]] = {}  # by their number on the line
        for name, traces in settings.there().settings.items():
            for each in traces:
                try:
                    parts = self.reads(typing.cast(Any, each.made)).inputs
                except Miswired:  # for whoever asks for it
                    continue
                for one in parts:
                    self._add(name, one, name_of(each.symbol))
        if settings.there().settings:
            self.owned[CONFIG_FLAG] = FILE

    def _add(self, name: str, one: Part, whose: str) -> None:
        if one.env is not None:
            self.envs.setdefault(one.env, {})[name] = None
        if one.word is not None:
            self.words.setdefault(one.word, {})[name] = _input(one)
        if one.arg is not None:
            owned = self.owned.setdefault(one.arg, Owned(_input(one), one.kind, whose))
            for flag in owned.written:
                self.flags.setdefault(flag, {})[name] = None

    def reads(self, declared: Declared) -> Reads:
        return reads_of(self.settings, self.settings.bound(declared))

    def owned_by(self, reads: Reads) -> dict[str, Owned]:
        """The flags of one setting, and that of the config file."""
        whose = name_of(symbol(reads.it.name))
        its = {e.arg: Owned(_input(e), e.kind, whose) for e in reads.inputs if e.arg}
        return {**its, CONFIG_FLAG: FILE}

    def check_names(self, one: Reads) -> None:
        """An error when another setting has an env var or a flag of ``one`` too."""
        for each in one.inputs:
            self.one_owner(f"env var {each.env}", self.envs.get(each.env or "", {}))
            for flag in written_of(each):
                self.one_owner(f"flag {flag}", self.flags.get(flag, {}))
            if each.word is not None:
                self.one_owner(f"word {each.word}", self.words.get(each.word, {}))
                self._check_the_rest(each.word)

    def _check_the_rest(self, number: int) -> None:
        """An error when a list takes every word from its own place on, the word
        ``number`` too, and isn't the last."""
        words = self.words
        for at, those in words.items():
            for name, each in those.items():
                after = [n for m in words if m > at for n in words[m]]
                if each.many and after and number >= at:
                    raise Miswired(
                        f"the setting {name!r} has every word from {at} on, and "
                        f"{' and '.join(map(repr, after))} would have one of them: a "
                        "list has to be the last"
                    )

    def one_owner(self, said: str, names: Mapping[str, object]) -> None:
        if len(names) > 1:
            there = self.settings.there().settings
            places = [f"{name!r}, from {there[name][0].made.place}" for name in names]
            raise Miswired(
                f"more than one setting has the {said}: {' and '.join(places)}. One "
                "of them has to state another, or be moved"
            )

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of a config file with all of them. Reads none of them."""
        from .. import keys_schema

        found = []
        for first, *others in self.settings.there().settings.values():
            if others:
                self.settings.meanings.of(first.symbol)  # which says whose they are
            found.append(self.reads(typing.cast(Any, first.made)))
            self.check_names(found[-1])
        if lost := self.settings.said_of_nothing():
            raise Miswired("; ".join(lost))
        try:
            return keys_schema([each.key for each in found])
        except TypeError as error:
            raise Miswired(f"the config has no schema: {error}") from None


FILE = Owned(
    Input("config_file", str, (CONFIG_FLAG,), CONFIG_FILE, None, doc="The config file"),
    "value",
    "the config file",
)


def _input(one: Part) -> Input:
    """``one`` as ``--help`` shows it. None is required of a command: it may come from
    the file, or not be needed at all."""
    flags = tuple(each for each in (one.short, one.arg) if each)
    doc = " ".join((one.doc or "").split())
    name = one.path if flags else one.path.replace(".", "_")
    return Input(name, one.type, flags, one.env, one.default, doc=doc)


def written_of(one: Part) -> tuple[str, ...]:
    """Every way to write its flag."""
    return Owned(_input(one), one.kind, "").written if one.arg else ()
