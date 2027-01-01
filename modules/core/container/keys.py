"""The keys of the config in one container: which there are, by what name, and what the
command line says of them.

Nothing here reads a value. ``registry/keys.py`` does, for one key, when it is asked
for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, NamedTuple

from ..errors import Missing, Miswired, TooLate
from ..registry.inputs import Arguments, Input, Owned, written
from ..registry.keys import (
    CONFIG_FILE,
    CONFIG_FLAG,
    Declared,
    KeyFile,
    declared_by,
    fits,
)
from ..registry.symbols import Label, Property, asked_of, label_of, name_of, need_of
from .changes import Traced

if TYPE_CHECKING:
    from kubed.config import Key, Setting

    from .meanings import Meanings


class There(NamedTuple):
    """The keys that count by now, and who has each env var and flag."""

    keys: dict[str, list[Traced]]  # by name. Two modules can have one of the same
    envs: dict[str, dict[str, None]]  # the names of the keys that read each
    flags: dict[str, dict[str, None]]
    owned: dict[str, Owned]


class Keys:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self._there: tuple[Any, There] = (None, There({}, {}, {}, {}))
        self.read_with: dict[str, Any] = {}  # the text of each flag, when it was read

    def changed(self) -> None:
        self._there = (None, self._there[1])

    def there(self) -> There:
        if self._there[0] != (state := self.meanings.state()):
            self._there = state, self._found()
        return self._there[1]

    def _found(self) -> There:
        meanings, there = self.meanings, There({}, {}, {}, {})
        declared = [c for c in meanings._classifiers() if isinstance(c, Declared)]
        for each in sorted(declared, key=lambda c: meanings.place(c.file)):
            traced = meanings.changes.trace(each)
            if each.live and traced.gone is None:
                there.keys.setdefault(label_of(traced.symbol) or "", []).append(traced)
        for name, traces in there.keys.items():
            top = max(map(meanings._rank, traces))
            traces[:] = [each for each in traces if meanings._rank(each) == top]
            for each in traces:
                made: Any = each.made
                try:
                    settings = self.named(made).settings
                except Miswired:  # for whoever asks for it
                    continue
                for one in settings:
                    if one.env is not None:
                        there.envs.setdefault(one.env, {})[name] = None
                    if one.arg is None:
                        continue
                    owned = Owned(_input(one), one.kind, name_of(each.symbol))
                    there.owned.setdefault(one.arg, owned)
                    for flag in owned.written:
                        there.flags.setdefault(flag, {})[name] = None
        if there.keys:
            file = Input(
                *("config_file", str, (CONFIG_FLAG,), CONFIG_FILE, None),
                doc="The config file",
            )
            there.owned.setdefault(CONFIG_FLAG, Owned(file, "value", file.doc.lower()))
        return there

    def of_type(self, cls: Any) -> str | None:
        """The name of the first key that is a ``cls``."""
        made: dict[str, Any] = {n: t[0].made for n, t in self.there().keys.items()}
        return next((name for name, each in made.items() if each.is_a(cls)), None)

    def named(self, declared: Declared) -> Key:
        """``declared`` by the name that it has here."""
        traced = self.meanings.changes.trace(declared)
        name = label_of(traced.symbol) or ""
        try:
            return declared.called(name)
        except (TypeError, ValueError) as error:
            # It was right as it was declared, so what moved it is wrong.
            where = f", in {traced.moved.change.place}" if traced.moved else ""
            raise Miswired(
                f"a config key can't be moved there{where}: {error}"
            ) from None

    def check_names(self, key: Key) -> None:
        """An error when another key has an env var or a flag of ``key`` too."""
        there = self.there()
        for one in key.settings:
            self._one_owner(f"env var {one.env}", there.envs.get(one.env or "", {}))
            for flag in written(one.arg, one.kind) if one.arg else ():
                self._one_owner(f"flag {flag}", there.flags.get(flag, {}))

    def _one_owner(self, said: str, names: dict[str, None]) -> None:
        if len(names) > 1:
            keys = self.there().keys
            places = [f"{name!r}, from {keys[name][0].made.place}" for name in names]
            raise Miswired(
                f"more than one config key has the {said}: {' and '.join(places)}. One "
                "of them has to state another, or be moved"
            )

    def lift(self, line: Arguments) -> list[str]:
        """Takes the flags of every key from ``line``, as text, and says which. Nothing
        is done when it is known that there are no more."""
        there = self.there()
        return [] if line.owned is there.owned else line.lift(there.owned)

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of a config file with all of them. Reads none of them."""
        from kubed.config import keys_schema

        keys = []
        for first, *others in self.there().keys.values():
            if others:
                self.meanings.of(first.symbol)  # which says whose they are
            keys.append(self.named(first.made))  # type: ignore[arg-type]
            self.check_names(keys[-1])
        try:
            return keys_schema(keys)
        except TypeError as error:
            raise Miswired(f"the config has no schema: {error}") from None

    def inputs(self) -> list[Input]:
        """What the keys take from any line, for ``--help``. Reads none of them."""
        return [each.input for each in self.there().owned.values()]

    def take(self, line: Arguments) -> None:
        """Takes the flags of every key from ``line``, wherever they stand, for who is
        to read them. It is done again when there are more, as after a module was
        loaded. A key is read once, and another value for it is an error then."""
        there = self.there()
        for flag in self.lift(line):
            names = there.flags.get(flag, {})
            for each in there.owned[flag].written:
                self._one_owner(f"flag {each}", there.flags.get(each, {}))
            for name in names:
                symbol = Annotated[Property, Label(name)]
                if len(there.keys[name]) > 1:
                    self.meanings.of(symbol)  # which says whose they are
                if symbol in self.meanings.built and self._differs(flag, line):
                    raise _was_read(f"the config key {name!r}", flag)
            was_read = flag == CONFIG_FLAG and KeyFile in self.meanings.built
            if was_read and self._differs(flag, line):
                raise _was_read("the config file", flag)

    def _differs(self, flag: str, line: Arguments) -> bool:
        """A main function can give each of its commands the same line."""
        return self.read_with.get(flag, _NONE) != line.settings.get(flag)

    def check(self, annotation: Any, asker: Any) -> None:
        """An error when no key has the name that ``asker`` has for it, or when what it
        has isn't of the type in ``annotation``. ``asker`` is None for the app."""
        symbol, meanings = need_of(annotation)[0], self.meanings
        if symbol in meanings.overrides:
            return
        who = "the app" if asker is None else name_of(asker)
        try:
            meaning = meanings.of(symbol)
        except Missing as error:
            raise Missing(f"{error}. {who} asks for it") from None
        if meaning is None:
            raise Missing(
                f"there is no config key at all{meanings.changes.why(symbol)}"
                f"{meanings.left_out(symbol)}. {who} asks for {label_of(symbol)!r}"
            )
        declared = declared_by(meaning.steps[0])
        wanted = asked_of(annotation)
        if declared is not None and not fits(declared.type, wanted):
            raise Miswired(
                f"{name_of(symbol)} is {_type(declared.type)}, and {who} asks for "
                f"{_type(wanted)}. It is declared in {declared.place}"
            )

    def warn(self, file: KeyFile) -> None:
        names = self.meanings.labels(Property)
        file.warn(names, lambda name: self.meanings.followed(Property, name))


_NONE: Any = object()


def _input(one: Setting) -> Input:
    """``one`` as ``--help`` shows it. None is required of a command: it may come from
    the file, or not be needed at all."""
    flags, doc = (one.arg,) if one.arg else (), " ".join((one.doc or "").split())
    return Input(one.path, one.type, flags, one.env, one.default, doc=doc)


def _was_read(what: str, flag: str) -> TooLate:
    return TooLate(f"{what} was read before the line was, so {flag} can't set it now")


def _type(kind: Any) -> str:
    return name_of(kind) if isinstance(kind, type) else str(kind)
