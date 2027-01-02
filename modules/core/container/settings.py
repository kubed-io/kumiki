"""The settings in one container: which there are, by what name, and what the command
line says of them.

Nothing here reads a value. ``settings/declared.py`` does, for one setting, when it is
asked for.
"""

from __future__ import annotations

import logging
import typing
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NamedTuple

from ..errors import Missing, Miswired, TooLate
from ..registry.given import AppArguments
from ..registry.inputs import Arguments, Input, Owned
from ..registry.registry import Classifier
from ..registry.symbols import asked_of, label_of, name_of, need_of, type_of
from ..settings.declared import (
    CONFIG_FILE,
    CONFIG_FLAG,
    Again,
    Bound,
    Declared,
    KeyFile,
    bound,
    declared_by,
    symbol,
)
from ..settings.definition import Definition
from ..settings.fields import has_settings, is_setting_class
from ..settings.fits import fits
from ..settings.held import Setting
from .by_code import ByCode
from .changes import Traced
from .standing import Stands, named_ones

if TYPE_CHECKING:
    from kubed.config.plain.parts import Part

    from .meanings import Meanings

log = logging.getLogger("kubed.core")


class There(NamedTuple):
    """The settings that count by now, and who has each env var and flag."""

    settings: dict[str, list[Traced]]  # by name. Two modules can have one of the same
    lower: dict[str, list[Traced]]  # what they take the place of
    again: dict[str, list[Again]]  # by the first name of its path
    stand: dict[Any, list[Stands]]  # the class and the definition of each
    envs: dict[str, dict[str, None]]  # the names of the settings that read each
    flags: dict[str, dict[str, None]]
    owned: dict[str, Owned]
    words: dict[int, dict[str, Input]]  # by their number on the app's own line


def _none() -> There:
    return There({}, {}, {}, {}, {}, {}, {}, {})


class Settings:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self._there: tuple[Any, There] = (None, _none())
        self._bound: dict[Declared, Bound | Miswired] = {}
        self.read_with: dict[str, Any] = {}  # the text of each flag, when it was read
        self.by_code = ByCode(meanings)
        self._told = False  # of what was said again of nothing

    def changed(self) -> None:
        self._there = (None, self._there[1])
        self._bound = {}

    def _now(self) -> There:
        """The names alone. Nothing is asked of what was declared."""
        if self._there[0] != (state := self.meanings.state()):
            self._bound = {}
            self._there = state, self._found()
        return self._there[1]

    def there(self) -> There:
        """With the env vars, flags and words, for which the types are read."""
        there = self._now()
        if there.settings and not there.owned:
            self._add_names(there)
        return there

    def _found(self) -> There:
        meanings, there = self.meanings, _none()
        mine = [c for c in meanings._classifiers() if isinstance(c, Declared | Again)]
        for each in sorted(mine, key=lambda c: meanings.place(c.file)):
            if not each.live:
                continue
            if isinstance(each, Again):
                name = meanings.changes.follow(symbol(each.path[0]))
                head = label_of(name) if name is not None else None
                there.again.setdefault(head or each.path[0], []).append(each)
                continue
            traced = meanings.changes.trace(each)
            if traced.gone is None:
                name = label_of(traced.symbol) or ""
                there.settings.setdefault(name, []).append(traced)
        for name, traces in there.settings.items():
            top = max(map(meanings._rank, traces))
            there.lower[name] = [t for t in traces if meanings._rank(t) != top]
            for traced in traces:
                for kind in named_ones(traced.made):
                    made = Stands(kind, name, traced.made)
                    there.stand.setdefault(kind, []).append(made)
            traces[:] = [each for each in traces if meanings._rank(each) == top]
        return there

    def _add_names(self, there: There) -> None:
        for name, traces in there.settings.items():
            for each in traces:
                try:
                    parts = self.bound(typing.cast(Any, each.made)).inputs
                except Miswired:  # for whoever asks for it
                    continue
                for one in parts:
                    if one.env is not None:
                        there.envs.setdefault(one.env, {})[name] = None
                    if one.word is not None:
                        there.words.setdefault(one.word, {})[name] = _input(one)
                    if one.arg is None:
                        continue
                    owned = Owned(_input(one), one.kind, name_of(each.symbol))
                    there.owned.setdefault(one.arg, owned)
                    for flag in owned.written:
                        there.flags.setdefault(flag, {})[name] = None
        there.owned.setdefault(CONFIG_FLAG, _FILE)

    def owned_by(self, it: Bound) -> dict[str, Owned]:
        """The flags of one setting, and that of the config file."""
        whose = name_of(symbol(it.name))
        its = {e.arg: Owned(_input(e), e.kind, whose) for e in it.inputs if e.arg}
        return {**its, CONFIG_FLAG: _FILE}

    def standing_for(self, bare: Any) -> list[Classifier]:
        """What gives ``bare``, when that is a class of settings or the definition of
        one: the value of the setting."""
        if isinstance(bare, Definition) or is_setting_class(bare):
            return [*self._now().stand.get(bare, ())]
        return []

    def is_given(self, bare: Any) -> bool:
        """Whether ``bare`` asks for a setting, by its name, its class or definition."""
        return bare is Setting or isinstance(bare, Definition) or is_setting_class(bare)

    def itself(self, asked: Any) -> Any:
        """The symbol of the setting whose value ``asked`` stands for, by its class or
        its definition, so that whoever replaces that replaces it for everybody. Any
        other symbol is itself."""
        kind = type_of(asked)
        if kind is Setting or not self.is_given(kind):
            return asked
        names = [label_of(c.given) for c in self.standing_for(kind)]
        names = [n or kind.name for n in names if label_of(asked) in (None, n)]
        return symbol(names[0]) if len(names) == 1 else asked

    def is_of(self, wrapped: Any, asked: Any) -> bool:
        """Whether who wraps ``wrapped``, the class or the definition of a setting,
        wraps the setting ``asked``."""
        if type_of(asked) is not Setting or not self.is_given(wrapped):
            return False
        if isinstance(wrapped, Definition):
            return label_of(self.meanings.changes.now(symbol(wrapped.name))) == (
                label_of(asked)
            )
        for each in self._now().settings.get(label_of(asked) or "", ()):
            its = typing.cast(Any, each.made).cls
            if its is not None and issubclass(its, type_of(wrapped)):
                return True
        return False

    def why_no_class(self, cls: Any) -> str | None:
        """Why ``cls`` isn't built as any plain class is, when it has settings: what an
        env var says would be left out, and nobody would know."""
        if not is_setting_class(cls):
            if not has_settings(cls):
                return None
            return (
                f"{name_of(cls)} has settings, and nothing says that they are part "
                'of the config: put @setting("its_name") over it'
            )
        made = [c for c in self._all() if c.cls is cls]
        if not made:
            return (
                f"{name_of(cls)} is a class of settings without a name, for use in "
                'others: @setting("its_name") makes it a part of the config'
            )
        name = label_of(made[0].given) or ""
        why = self.meanings.changes.why(symbol(name))
        out = "" if self.meanings.counts(made[0].file) else ", and that isn't loaded"
        where = why or f", from {made[0].place}{out}"
        return f"{name_of(cls)} is the setting {name!r}{where}"

    def why_not(self, kind: Any) -> str:
        """Why nothing gives the value of a setting to who asks for it by ``kind``, its
        class or its definition."""
        if not isinstance(kind, Definition):
            return self.why_no_class(kind) or name_of(kind)
        if not kind.name or kind.owner is not None or "." in kind.name:
            return (
                f"{kind!r} is no setting that can be asked for by itself: ask for its "
                "class"
            )
        asked = symbol(kind.name)
        why, out = self.meanings.changes.why(asked), self.meanings.left_out(asked)
        return f"there is no setting {kind.name!r} here{why}{out}"

    def why_gone(self, asked: Any) -> str:
        """What removed or moved the setting that ``asked`` stands for, to add to an
        error."""
        kind, name = type_of(asked), label_of(asked)
        if isinstance(kind, Definition):
            name = kind.name
        elif kind is not Setting:
            made = (c for c in self._all() if c.cls is kind)
            name = next((label_of(each.given) for each in made), None)
        return self.meanings.changes.why(symbol(name)) if name else ""

    def _all(self) -> list[Declared]:
        from ..registry import registry

        there = [*registry.CLASSIFIERS, *self.meanings._brought]
        return [c for c in there if isinstance(c, Declared) and c.live]

    def bound(self, declared: Declared) -> Bound:
        """``declared`` by the name that it has here, with what is said of it again."""
        if (found := self._bound.get(declared)) is None:
            try:
                found = self._bind(declared)
            except Miswired as error:
                found = error
            self._bound[declared] = found
        if isinstance(found, Miswired):
            raise found
        return found

    def _bind(self, declared: Declared) -> Bound:
        there, traced = self._now(), self.meanings.changes.trace(declared)
        name = label_of(traced.symbol) or ""
        lower = [t.made for t in there.lower.get(name, ())]
        top = there.settings.get(name, ())
        below = [
            each
            for each in lower
            if isinstance(each, Declared)
            and each.cls is None
            and any(t.made is declared for t in top)
        ]
        try:
            return bound(declared, name, below, there.again.get(name, ()))
        except (TypeError, ValueError) as error:
            if isinstance(error, Miswired) and not traced.moved:
                raise
            where = f", in {traced.moved.change.place}" if traced.moved else ""
            what = f"can't be moved there{where}" if where else "can't be read"
            raise Miswired(f"the setting {name!r} {what}: {error}") from None

    def check_names(self, one: Bound) -> None:
        """An error when another setting has an env var or a flag of ``one`` too."""
        there = self.there()
        for each in one.inputs:
            self._one_owner(f"env var {each.env}", there.envs.get(each.env or "", {}))
            for flag in written_of(each):
                self._one_owner(f"flag {flag}", there.flags.get(flag, {}))
            if each.word is not None:
                self._one_owner(f"word {each.word}", there.words.get(each.word, {}))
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

    def _one_owner(self, said: str, names: Mapping[str, object]) -> None:
        if len(names) > 1:
            there = self.there().settings
            places = [f"{name!r}, from {there[name][0].made.place}" for name in names]
            raise Miswired(
                f"more than one setting has the {said}: {' and '.join(places)}. One "
                "of them has to state another, or be moved"
            )

    def lift(self, line: Arguments) -> list[str]:
        """Takes the flags of every setting from ``line``, as text, and says which.
        Nothing is done when it is known that there are no more."""
        there = self.there()
        return [] if line.owned is there.owned else line.lift(there.owned)

    def given(self) -> AppArguments | None:
        """What the app was started with, without the flags of the settings that there
        are by now, which are in its ``settings``."""
        given = self.meanings.values.get(AppArguments)
        if given is not None and given.left:
            self.lift(given)
        return given

    def text_of(self, flag: str) -> Any:
        """The text of a setting's flag: what the command that runs was given, or else
        the app."""
        for line in (self.meanings.values.get(Arguments), self.given()):
            if line is not None and flag in line.settings:
                return line.settings[flag]
        return None

    def texts_of(self, it: Bound) -> dict[str | int, Any]:
        """The text of each flag of ``it``, and of each word that is for it."""
        found: dict[str | int, Any] = {}
        for one in it.inputs:
            if one.arg is not None:
                found[one.arg] = self.text_of(one.arg)
            elif one.word is not None and (given := self.given()) is not None:
                many = one.kind == "repeated"
                found[one.word] = given.at(one.word, many, one.path)
        return {name: text for name, text in found.items() if text is not None}

    def hand_over(self, line: Arguments) -> None:
        """A command is given ``line``. A word of the app's own in it can't be for a
        setting too."""
        given = self.meanings.values.get(AppArguments)
        if given is None or not given.words or not (words := self.there().words):
            return
        self.given()
        for number, names in words.items():
            read = (n for n in names if symbol(n) in self.meanings.built)
            given.hand_over(line.words, number, next(read, None))

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of a config file with all of them. Reads none of them."""
        from kubed.config import keys_schema

        found = []
        there = self.there()
        for first, *others in there.settings.values():
            if others:
                self.meanings.of(first.symbol)  # which says whose they are
            found.append(self.bound(typing.cast(Any, first.made)))
            self.check_names(found[-1])
        if lost := self.said_of_nothing():
            raise Miswired("; ".join(lost))
        try:
            return keys_schema([each.key for each in found])
        except TypeError as error:
            raise Miswired(f"the config has no schema: {error}") from None

    def said_of_nothing(self) -> list[str]:
        """What a file says again of a setting that isn't there."""
        there = self._now()
        return [
            f"{each.at} is about no setting: there is none called {name!r}"
            for name, those in there.again.items()
            if name not in there.settings
            for each in those
        ]

    def inputs(self) -> list[Input]:
        """What the settings take from any line, for ``--help``. Reads none of them."""
        return [each.input for each in self.there().owned.values()]

    def inputs_by_word(self) -> list[Input]:
        """What the settings take by its place from what the app is started with."""
        words = self.there().words
        return [each for number in sorted(words) for each in words[number].values()]

    def take(self, line: Arguments) -> None:
        """Takes the flags of every setting from ``line``, wherever they stand, for who
        is to read them. It is done again when there are more, as after a module was
        loaded. A setting is read once, and another value for it is an error then."""
        there = self.there()
        line.behind = self.given
        for flag in self.lift(line):
            names = there.flags.get(flag, {})
            for each in there.owned[flag].written:
                self._one_owner(f"flag {each}", there.flags.get(each, {}))
            for name in names:
                its = symbol(name)
                if len(there.settings[name]) > 1:
                    self.meanings.of(its)  # which says whose they are
                if its in self.meanings.built and self._differs(flag, line):
                    raise _was_read(f"the setting {name!r}", flag)
            was_read = flag == CONFIG_FLAG and KeyFile in self.meanings.built
            if was_read and self._differs(flag, line):
                raise _was_read("the config file", flag)

    def _differs(self, flag: str, line: Arguments) -> bool:
        """A main function can give each of its commands the same line."""
        return self.read_with.get(flag, _NONE) != line.settings.get(flag)

    def check(self, annotation: Any, asker: Any) -> None:
        """An error when no setting has the name that ``asker`` has for it, or when what
        it has isn't of the type in ``annotation``. ``asker`` is None for the app."""
        asked, meanings = need_of(annotation)[0], self.meanings
        if asked in meanings.overrides:
            return
        who = (
            "the app" if asker is None else getattr(asker, "asks", "") or name_of(asker)
        )
        try:
            meaning = meanings.of(asked)
        except Missing as error:
            raise Missing(f"{error}. {who} asks for it") from None
        if meaning is None:
            raise Missing(
                f"there is no setting at all{meanings.changes.why(asked)}"
                f"{meanings.left_out(asked)}. {who} asks for {label_of(asked)!r}"
            )
        self.by_code.got(asked)
        declared = declared_by(meaning.steps[0])
        wanted = asked_of(annotation)
        if declared is not None and not fits(
            its := self.bound(declared).said.type, wanted
        ):
            raise Miswired(
                f"{name_of(asked)} is {_type(its)}, and {who} asks for "
                f"{_type(wanted)}. It is declared in {declared.place}"
            )

    def warn_of_nothing(self) -> None:
        """Says it once, when what loads modules has had its turn."""
        if not self._told and (lost := self.said_of_nothing()):
            self._told = True
            log.warning("; ".join(lost))

    def warn(self, file: KeyFile) -> None:
        names = self.meanings.labels(Setting)
        moved = lambda name: self.meanings.followed(Setting, name)  # noqa: E731
        file.warn(names, moved, self.by_code.is_closed)


_NONE: Any = object()


_FILE = Owned(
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


def _was_read(what: str, flag: str) -> TooLate:
    return TooLate(f"{what} was read before the line was, so {flag} can't set it now")


def _type(kind: Any) -> str:
    return name_of(kind) if isinstance(kind, type) else str(kind)
