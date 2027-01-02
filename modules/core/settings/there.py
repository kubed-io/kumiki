"""The settings in one container: which there are, by what name, and what stands for
them. It is how the container knows of them (``registry/givers.py``).

Nothing here reads a value, or anything that the app was given: that is for the app's
``ConfigService``.
"""

from __future__ import annotations

import typing
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, NamedTuple

from ..container.changes import Traced
from ..errors import Missing, Miswired, TooLate
from ..interfaces.config import ConfigService
from ..interfaces.setting import Setting, hidden_in, value_of
from ..registry.givers import GIVERS, Giver
from ..registry.module import BRINGING, modules_of
from ..registry.registry import Classifier, load_of, provide
from ..registry.symbols import (
    asked_of,
    label_of,
    name_of,
    need_of,
    place_of,
    type_of,
)
from ..run import Run
from .declared import (
    Again,
    Bound,
    Declared,
    bound,
    declared_by,
    symbol,
)
from .definition import Definition
from .fields import has_settings, is_setting_class
from .fits import fits
from .giving import Gives
from .standing import Stands
from .walk import at_path, told

if TYPE_CHECKING:
    from ..container.container import Container
    from ..container.meanings import Meaning, Meanings


class There(NamedTuple):
    """The settings that count by now."""

    settings: dict[str, list[Traced]]  # by name. Two modules can have one of the same
    lower: dict[str, list[Traced]]  # what they take the place of
    again: dict[str, list[Again]]  # by the first name of its path
    stand: dict[Any, list[Stands]]  # the class and the definition of each


def _none() -> There:
    return There({}, {}, {}, {})


class Settings(Giver):
    """What a container knows of them."""

    kind = Setting

    def __init__(self, meanings: Meanings) -> None:
        super().__init__(meanings)
        self._there: tuple[Any, There] = (None, _none())
        self._bound: dict[Declared, Bound | Miswired] = {}
        self._got: set[Any] = set()
        self.of_a_run: set[Any] = set()  # read for each, and not kept

    def changed(self) -> None:
        self._there = (None, self._there[1])
        self._bound = {}

    def there(self) -> There:
        """The names alone. Nothing is asked of what was declared."""
        if self._there[0] != (state := self.meanings.state()):
            self._bound = {}
            self._there = state, self._found()
        return self._there[1]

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
                kind = traced.made.definition
                made = Stands(kind, name, traced.made)
                there.stand.setdefault(kind, []).append(made)
            traces[:] = [each for each in traces if meanings._rank(each) == top]
        return there

    def of(self, bare: Any, found: list[Classifier]) -> list[Classifier]:
        """What gives ``bare``, when that is a class of settings or the definition of
        one: the value of the setting."""
        if bare is Setting or not self.owns(bare):
            return []
        stand = [*self.there().stand.get(bare, ())]
        if stand and found:
            places = " and ".join(place_of(each.made) for each in found)
            raise Miswired(
                f"{places} gives a {name_of(bare)}, which is "
                f"{name_of(self.itself(bare))}: a function that gives it says so, "
                "@provide(symbol=Annotated[Setting, Label(...)])"
            )
        return stand

    @classmethod
    def owns(cls, bare: Any) -> bool:
        """Whether ``bare`` asks for a setting, by its name, its class or definition."""
        return bare is Setting or isinstance(bare, Definition) or is_setting_class(bare)

    def itself(self, asked: Any) -> Any:
        """The symbol of the setting whose value ``asked`` stands for, by its class or
        its definition."""
        kind = type_of(asked)
        if kind is Setting:
            return asked
        names = [label_of(c.given) for c in self.there().stand.get(kind, ())]
        names = [n or kind.name for n in names if label_of(asked) in (None, n)]
        return symbol(names[0]) if len(names) == 1 else asked

    def wraps(self, wrapped: Any, asked: Any) -> bool:
        """The class or the definition of a setting stands for the setting ``asked``."""
        if type_of(asked) is not Setting or not self.owns(wrapped):
            return False
        if isinstance(wrapped, Definition):
            return label_of(self.meanings.changes.now(symbol(wrapped.name))) == (
                label_of(asked)
            )
        for each in self.there().settings.get(label_of(asked) or "", ()):
            its = typing.cast(Any, each.made).cls
            if its is not None and issubclass(its, type_of(wrapped)):
                return True
        return False

    def made(self, factory: Any, asked: Any, wraps: Any = None, base: Any = None):
        """Whatever gives a setting, a wrapper too, gives a ``Setting``."""
        if type_of(asked) is not Setting:
            return factory
        if wraps is None and getattr(factory, "is_setting", False):
            return factory
        it = getattr(base, "declared", None)
        return Gives(factory, asked, wraps, it and partial(self.bound, it))

    def kept(self, asked: Any, value: Any, source: str = "code") -> Any:
        if type_of(asked) is not Setting or isinstance(value, Setting):
            return value
        return Setting(label_of(asked) or "", value, source)

    def told(self, value: Any) -> Any:
        if isinstance(value, Setting) or is_setting_class(type(value)):
            return told(value_of(value), hidden_in(value))
        return value

    def _why_no_class(self, cls: Any) -> str | None:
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

    def why_not(self, kind: Any) -> str | None:
        """Why nothing gives the value of a setting to who asks for it by ``kind``, its
        class or its definition."""
        if not isinstance(kind, Definition):
            return self._why_no_class(kind)
        if not kind.name or kind.owner is not None or "." in kind.name:
            return (
                f"{kind!r} is no setting that can be asked for by itself: ask for its "
                "class"
            )
        asked = symbol(kind.name)
        why, out = self.meanings.changes.why(asked), self.meanings.left_out(asked)
        return f"there is no setting {kind.name!r} here{why}{out}"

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
        there, traced = self.there(), self.meanings.changes.trace(declared)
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
            raise self.wrong(declared, error) from None

    def wrong(self, declared: Declared, error: Exception) -> Miswired:
        """Why ``declared`` can't be what it is here, where it may have another name."""
        traced = self.meanings.changes.trace(declared)
        if isinstance(error, Miswired) and not traced.moved:
            return error
        what = "can't be read"
        if traced.moved:
            what = f"can't be moved there, in {traced.moved.change.place}"
        return Miswired(f"{name_of(traced.symbol)} {what}: {error}")

    def said_of_nothing(self) -> list[str]:
        """What a file says again of a setting that isn't there."""
        there = self.there()
        return [
            f"{each.at} is about no setting: there is none called {name!r}"
            for name, those in there.again.items()
            if name not in there.settings
            for each in those
        ]

    def _gets(self, its: Any) -> None:
        """Somebody gets the setting ``its``. The container knows that of what it makes,
        and not of a value that it was given."""
        if its in self.meanings.values:
            self._got.add(its)

    def is_read(self, container: Container, meaning: Meaning) -> bool:
        """Whether somebody has it already, who would go on with that."""
        if meaning.symbol in self._got:
            return True
        if meaning.symbol in self.of_a_run and container.values[Run].going:
            return True
        below: Meaning | None = meaning
        while below is not None:  # what wraps it may have read it
            if below.symbol in container.built or below.symbol in container.building:
                return True
            below = below.below
        return False

    def register(
        self,
        container: Container,
        given: Declared | Again,
        check: Callable[[], None] = lambda: None,
    ) -> None:
        """Has ``given`` for this container alone, as if it was at the top of a file: of
        the module whose code says so, or else of the app's."""
        meanings = self.meanings
        for each in meanings._classifiers():
            if type(each) is type(given) and each.definition is given.definition:
                return  # as it is there already
        its, made = symbol(given.name.partition(".")[0]), given.anew()
        there, made.module = self.now(its), BRINGING.get()
        if is_apps := not (made.module or modules_of(made.file, meanings.app)):
            made.file = meanings.file
            made._load = load_of(meanings.file)
        if there and is_apps and self.is_read(container, there):
            what = "nothing more can be said of it"
            if isinstance(made, Declared):
                what = "another one can't be registered in its place"
            raise TooLate(f"{name_of(its)} was read already, so {what}")
        meanings._brought.append(made)
        meanings.changed()
        try:
            found = self.now(its)  # which says so when there is another one
            if found and (declared := declared_by(found.steps[0])):
                self.bound(declared)
            check()
        except BaseException:
            meanings._brought.remove(made)
            raise
        finally:
            meanings.changed()

    def now(self, its: Any) -> Meaning | None:
        return self.meanings.of(its) if self.meanings.has(its) else None

    def check(self, annotation: Any, asker: Any) -> None:
        """An error when no setting has the name that ``asker`` has for it, or when what
        it has isn't of the type in ``annotation``. ``asker`` is None for the app."""
        asked, meanings = need_of(annotation)[0], self.meanings
        if asked in meanings.overrides:
            return
        if asker is None and annotation == asked:  # the container says what is wrong
            self._gets(asked)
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
        self._gets(asked)
        declared = declared_by(meaning.steps[0])
        wanted = asked_of(annotation)
        if declared is not None and not fits(
            its := self.bound(declared).said.type, wanted
        ):
            raise Miswired(
                f"{name_of(asked)} is {_type(its)}, and {who} asks for "
                f"{_type(wanted)}. It is declared in {declared.place}"
            )


def _type(kind: Any) -> str:
    return name_of(kind) if isinstance(kind, type) else str(kind)


def get_now(container: Container, path: Any) -> Any:
    """The value at ``path``, a text, a class of settings or a definition, without
    waiting for anything."""
    asked = _symbol_at(container, path)
    try:
        found = container._now(asked, (), None)
    except Missing as error:
        if not error.waits:
            raise
        said = repr(path) if isinstance(path, str) else name_of(path)
        raise Missing(
            f"{said} of the config has to be waited for: await config.resolve({said}) "
            "first, and then get gives it",
            detail=str(error),
        ) from None
    return at_path(found.value, path) if isinstance(path, str) else found


async def get_later(container: Container, path: Any) -> Any:
    """The same, and it waits."""
    found = await container.resolve(_symbol_at(container, path))
    return at_path(found.value, path) if isinstance(path, str) else found


def _symbol_at(container: Container, path: Any) -> Any:
    asked = symbol(path.partition(".")[0]) if isinstance(path, str) else path
    container.meanings.check(asked, None)
    return asked


@provide(symbol=ConfigService)
class CodedConfig(ConfigService):
    """What an app has when it brings no other: it reads nothing."""


GIVERS.append(Settings)
