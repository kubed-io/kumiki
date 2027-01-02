"""Where the settings that there are can come from: who has each env var, flag and word,
and the config file's schema. No value is read for it."""

from __future__ import annotations

import typing
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NamedTuple

from ..errors import Miswired
from ..registry.inputs import Input, Owned
from ..registry.symbols import name_of
from .bound import key_of
from .declared import Bound, symbol

if TYPE_CHECKING:
    from kubed.config.plain.parts import Part

    from .there import Settings

CONFIG_FILE = "CONFIG_FILE"  # names the config file, and so does this flag
CONFIG_FLAG = "--config-file"


class There(NamedTuple):
    envs: dict[str, dict[str, None]]  # the names of the settings that read each
    flags: dict[str, dict[str, None]]
    owned: dict[str, Owned]
    words: dict[int, dict[str, Input]]  # by their number on the app's own line


def _none() -> There:
    return There({}, {}, {}, {})


class Places:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._there: tuple[Any, There] = (None, _none())

    def there(self) -> There:
        """Those of the settings that count by now, whose types are read for it."""
        if self._there[0] is not (now := self.settings.there()):
            self._there = now, self._found()
        return self._there[1]

    def _found(self) -> There:
        found = _none()
        for name, traces in self.settings.there().settings.items():
            for each in traces:
                try:
                    parts = self.settings.bound(typing.cast(Any, each.made)).inputs
                except Miswired:  # for whoever asks for it
                    continue
                for one in parts:
                    if one.env is not None:
                        found.envs.setdefault(one.env, {})[name] = None
                    if one.word is not None:
                        found.words.setdefault(one.word, {})[name] = _input(one)
                    if one.arg is None:
                        continue
                    owned = Owned(_input(one), one.kind, name_of(each.symbol))
                    found.owned.setdefault(one.arg, owned)
                    for flag in owned.written:
                        found.flags.setdefault(flag, {})[name] = None
        if self.settings.there().settings:
            found.owned.setdefault(CONFIG_FLAG, FILE)
        return found

    def owned_by(self, it: Bound) -> dict[str, Owned]:
        """The flags of one setting, and that of the config file."""
        whose = name_of(symbol(it.name))
        its = {e.arg: Owned(_input(e), e.kind, whose) for e in it.inputs if e.arg}
        return {**its, CONFIG_FLAG: FILE}

    def check_names(self, one: Bound) -> None:
        """An error when another setting has an env var or a flag of ``one`` too."""
        there = self.there()
        for each in one.inputs:
            self.one_owner(f"env var {each.env}", there.envs.get(each.env or "", {}))
            for flag in written_of(each):
                self.one_owner(f"flag {flag}", there.flags.get(flag, {}))
            if each.word is not None:
                self.one_owner(f"word {each.word}", there.words.get(each.word, {}))
                self._check_the_rest(each.word)

    def _check_the_rest(self, number: int) -> None:
        """An error when a list takes every word from its own place on, the word
        ``number`` too, and isn't the last."""
        words = self.there().words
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
        from kubed.config import keys_schema

        found = []
        for first, *others in self.settings.there().settings.values():
            if others:
                self.settings.meanings.of(first.symbol)  # which says whose they are
            found.append(self.settings.bound(typing.cast(Any, first.made)))
            self.check_names(found[-1])
        if lost := self.settings.said_of_nothing():
            raise Miswired("; ".join(lost))
        try:
            return keys_schema([key_of(each) for each in found])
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
