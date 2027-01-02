"""A setting as the code describes it, and who is asked for it when somebody needs it.

One is a thing in the container like any other: of the type ``Setting``, with its name
as the label. So layers, modules, ``remove`` and ``move`` are what they are for
everything else. The app's ``ConfigService`` says what its value is, and nothing here
reads one.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Mapping
from functools import cached_property
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import KubedError, Misconfigured, Miswired
from ..interfaces.config import ConfigService
from ..interfaces.setting import MASK, About, Setting
from ..registry import registry
from ..registry.annotations import _parameters, file_of, takes_the_rest
from ..registry.inputs import input_of
from ..registry.symbols import SINGLETON, Label, Recipe, name_of, place_of
from . import make as put
from .definition import (
    UNSAID,
    Definition,
    at_the_top,
    check_defaults,
    check_name,
)
from .fields import (
    CLASSES,
    Changes,
    Returned,
    Said,
    can_be_set,
    changed,
    class_in,
    parts_of,
    said_again,
    said_by,
    said_of,
)
from .make import Needs, Own, Refused
from .walk import hide

if TYPE_CHECKING:
    from kubed.config.plain.parts import Part

    from ..container import Container as THE_CONTAINER
    from .there import Settings
else:
    from ..registry.registry import THE_CONTAINER


def symbol(name: str) -> Any:
    return Annotated[Setting, Label(name)]


# -- what the forms of ``setting`` record ----------------------------------------------


def declare_line(name: str, kind: Any, how: dict[str, Any], caller: Any) -> Any:
    """``setting("region", default="north")``. With no type and no default it may be the
    decorator of a class or a function too, which Python calls it with right after."""
    for_all = at_the_top(caller, f"setting({name!r})")
    path = tuple(name.split("."))
    for each in path:
        check_name(each)
    made = Definition(name, kind, how, caller)
    if len(path) > 1:
        made.declared = Again(made)
    else:
        made.declared = Declared(name, made, *_where(caller))
        if kind is UNSAID and not how.keys() & {"default", "make"}:
            made._waits = lambda it: _instead(made, it, name, how, caller)
        else:
            check_defaults(path, how)
    _record(made.declared, for_all)
    return made


def _record(declared: registry.Classifier, for_all: bool) -> None:
    if for_all:
        registry.CLASSIFIERS.append(declared)


def _where(caller: Any) -> tuple[str, int]:
    return caller.f_globals.get("__name__", ""), caller.f_lineno


def _instead(was: Definition, made: Any, name: str, how: Any, caller: Any) -> Any:
    from .definition import decorated

    if was.declared in registry.CLASSIFIERS:
        registry.CLASSIFIERS.remove(was.declared)
    return decorated(made, name, how, caller)


def declare_function(
    function: Any, name: str | None, how: dict[str, Any], caller: Any
) -> Definition:
    """``@setting`` over a function: its name, its type and what makes its default."""
    name = name or getattr(function, "__name__", "")
    for_all = at_the_top(caller, f"setting {name!r}")
    place = place_of(function)
    if inspect.iscoroutinefunction(function):
        raise TypeError(f"{place} is async, and a setting's default is made at once")
    if inspect.signature(function).parameters:
        raise TypeError(
            f"{place} takes something. What a setting goes by is for the constructor "
            "of a class: @setting(...) over that"
        )
    if "default" in how or "make" in how:
        raise TypeError(f"{place} makes the default, so default= and make= have no use")
    path = tuple(name.split("."))
    for each in path:
        check_name(each)
    about = {"doc": doc} if (doc := inspect.getdoc(function)) else {}
    how = {**about, "make": function, **how}
    made = Definition(name, Returned(function), how, caller)
    check_defaults(path, how)
    made.declared = Declared(name, made, *_where(caller))
    _record(made.declared, for_all)
    return made


def declare_class(
    cls: type, name: str | None, how: dict[str, Any], caller: Any
) -> type:
    """``@setting`` over a class: with a name it is a part of the config, and without
    one it is for use in others."""
    where = cls.__qualname__
    for each in getattr(cls, "__dataclass_fields__", {}).values():
        said = isinstance(each.default, Definition)
        if said and getattr(cls, each.name, None) is not each.default:
            raise TypeError(
                f"{where} is a dataclass with slots=True, which takes its settings "
                "away: leave that out"
            )
    if not cls.__dictoffset__:
        raise TypeError(
            f"{where} has __slots__ and no __dict__, so its settings have no place in "
            "an object of it"
        )
    if name is not None:
        for_all = at_the_top(caller, f"setting({name!r})")
        check_name(name)
        declared = Declared(name, cls, *_where(caller), how)
        cls.__kubed_setting__ = declared  # type: ignore[attr-defined]
        _record(declared, for_all)
    CLASSES.add(cls)
    return cls


def declared_of(thing: Any) -> Declared | Again:
    """What ``config.register`` is given, as the config has it."""
    found = None
    if isinstance(thing, Definition):
        found = thing.declared
    elif inspect.isclass(thing):
        found = vars(thing).get("__kubed_setting__")
    if found is None:
        raise TypeError(
            "register takes what setting(...) gives for a name, or a class with "
            f'@setting("its_name"), and not {name_of(thing)}'
        )
    return found


class Declared(registry.Classifier):
    """A top-level setting as it was declared. ``made`` is its definition, or a class of
    settings."""

    stands_for = False

    def __init__(
        self,
        name: str,
        made: Any,
        file: str,
        line: int,
        how: Mapping[str, Any] | None = None,
    ) -> None:
        self.name, self.definition, self._of_a_class = name, made, dict(how or {})
        super().__init__(Asking(self, name, file, line), symbol(name), SINGLETON)

    def anew(self) -> Declared:
        """Another one of the same, for one container."""
        reading, how = self.made, self._of_a_class
        file, line = reading.__module__, reading.__firstlineno__
        return Declared(self.name, self.definition, file, line, how)

    @cached_property
    def said(self) -> Said:
        if isinstance(self.definition, Definition):
            return said_of(self.definition)
        return Said(self.definition, self._of_a_class)

    @property
    def cls(self) -> type | None:
        """The class of settings that it is, or that its value is."""
        made = self.definition
        return None if isinstance(made, Definition) else made


class Again(registry.Classifier):
    """What was said again of one setting in a class, by its path."""

    stands_for = False

    def __init__(self, definition: Definition) -> None:
        super().__init__(definition, self)
        self.name, self.definition = definition.name, definition
        self.path = tuple(self.name.split("."))
        self.file = definition.__module__
        self._load = registry.load_of(self.file)
        self.at = f"setting({definition.name!r}) in {self.file} ({definition.place})"

    def anew(self) -> Again:
        return Again(self.definition)

    def read(self) -> Any:
        return self

    @property
    def more(self) -> dict[str, Any]:
        kind = self.definition.kind
        return {**self.definition.how, **({} if kind is UNSAID else {"type": kind})}


# -- one in a container ----------------------------------------------------------------


class Bound:
    """A declared setting as it is in one container: by its name there, and with what
    others say of it again."""

    def __init__(
        self, declared: Declared, name: str, said: Said, changes: Changes
    ) -> None:
        self.declared, self.name = declared, name
        self.said, self.changes = said, changes
        self.parts: list[Part] = list(parts_of((name,), said, changes))
        self.key: Any = None  # what reads it, which is for the service

    @property
    def inputs(self) -> list[Part]:
        """The parts that an env var, a flag or a word sets."""
        return [each for each in self.parts if can_be_set(each)]

    @cached_property
    def hidden(self) -> frozenset[tuple[str, ...]]:
        """The paths in it that are said to be secret, and that no class says so of."""
        found = [path for path, how in self.changes.items() if how.get("sensitive")]
        return frozenset([*found, *([()] if self.said.how.get("sensitive") else [])])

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


_A_FEW = 4  # when nothing says which of its settings a check is about
_BY = " is set by "


def _shortly(part: Part) -> str:
    """Its env var and its flag."""
    word = part.word and f"word {part.word} of the line"
    return " or ".join(filter(None, (part.env, part.arg, word)))


class Described(About):
    """What is known of a setting by what the code says of it alone."""

    def __init__(self, it: Bound) -> None:
        part = it.parts[0]
        self.type, self.doc = it.said.type, part.doc or ""
        given = it.said.how.get("default")
        hides = part.sensitive and given is not None and class_in(self.type) is None
        self.default = MASK if hides else part.default
        self.sensitive = any(each.sensitive for each in it.parts)
        self.hidden = it.hidden


def done(it: Bound, value: Any, source: str, about: About | None = None) -> Any:
    """The ``Setting`` of ``it``, whose secrets the log hides from now on."""
    made: Setting[Any] = Setting(it.name, value, source, about=about or Described(it))
    hide(made)
    return made


def coded(
    it: Bound, needs: Needs, given: Any = UNSAID, source: str = "its default"
) -> Setting[Any]:
    """The setting as the code has it, with what a service has ``given`` of it."""
    try:
        value = put.coded(it.said, it.changes, needs, (it.name,), given)
    except Refused as error:
        raise it.refused(error, {}) from None
    return done(it, value, source)


class Asking:
    """What the container calls for a setting: it asks the app's ``ConfigService``. It
    is from where the setting was declared, and needs what the constructors of its
    classes do."""

    is_setting = True  # what it gives is one

    def __init__(self, declared: Declared, name: str, file: str, line: int) -> None:
        self.declared = declared
        self.__module__, self.__firstlineno__ = file, line
        self.__qualname__ = f"setting({name!r})"

    @property
    def __kubed_home__(self) -> str:
        cls = self.declared.cls
        written = cls is not None and cls.__init__ is not object.__init__
        return file_of(cls) if written else self.__module__

    @cached_property
    def _takes(self) -> dict[str, tuple[type, str, Any]]:
        """Each parameter of a constructor, under a name of its own."""
        found: dict[str, tuple[type, str, Any]] = {}
        for cls in _classes_in(self.declared.said.type):
            if cls.__init__ is object.__init__:
                continue
            own = said_by(cls)
            for each in _parameters(cls):
                if takes_the_rest(each):
                    continue
                if each.name not in own and input_of(each) is not None:
                    raise Miswired(
                        f"{each.name} of {place_of(cls)} is an input of a command, and "
                        f"a class of settings has settings: {each.name} = setting(...)"
                    )
                name = each.name
                while name in found or name in ("_box", "_config"):
                    name += "_"
                found[name] = (
                    cls,
                    each.name,
                    Own(each.name) if each.name in own else each,
                )
        return found

    @property
    def __signature__(self) -> inspect.Signature:
        by_name = inspect.Parameter.KEYWORD_ONLY
        mine = {"_box": THE_CONTAINER, "_config": ConfigService}
        needs = [
            each.replace(name=name, kind=by_name)
            for name, (_, _, each) in self._takes.items()
            if isinstance(each, inspect.Parameter)
        ]
        return inspect.Signature(
            [inspect.Parameter(n, by_name, annotation=a) for n, a in mine.items()]
            + needs
        )

    @property
    def needs_something(self) -> bool:
        return any(isinstance(e, inspect.Parameter) for _, _, e in self._takes.values())

    def _needs(self, given: Mapping[str, Any]) -> dict[type, dict[str, Any]]:
        found: dict[type, dict[str, Any]] = {}
        for name, (cls, its, each) in self._takes.items():
            if isinstance(each, Own):
                found.setdefault(cls, {})[its] = each
            elif name in given:
                found.setdefault(cls, {})[its] = given[name]
        return found

    def __call__(
        self, _box: THE_CONTAINER, _config: ConfigService, **given: Any
    ) -> Any:
        """The ``Setting``, or what gives it once it is awaited."""
        it, needs = of(_box).bound(self.declared), self._needs(given)
        if (found := _config.read(it, needs)) is not None:
            return found
        kind: Any = type(_config)
        if kind.resolve is not ConfigService.resolve:
            return self._wait(_config, it, needs)
        if kind.get is ConfigService.get:
            return coded(it, needs)
        try:
            value = _config.get(it.name)
        except LookupError as error:
            value = _lacks(error)
        return _given(it, needs, value, _config)

    async def _wait(self, config: ConfigService, it: Bound, needs: Needs) -> Any:
        try:
            value = await config.resolve(it.name)
        except LookupError as error:
            value = _lacks(error)
        return _given(it, needs, value, config)


def _lacks(error: LookupError) -> Any:
    """A service that has no such name leaves it to the code."""
    if isinstance(error, KubedError):
        raise error
    return UNSAID


def _given(it: Bound, needs: Needs, value: Any, config: ConfigService) -> Any:
    source = "its default" if value is UNSAID else name_of(type(config))
    return value if isinstance(value, Setting) else coded(it, needs, value, source)


def of(container: THE_CONTAINER) -> Settings:
    """The settings in that container."""
    from .there import Settings

    return container.meanings.its(Settings)


def _classes_in(kind: Any, seen: dict[type, None] | None = None) -> dict[type, None]:
    """Every class of settings that ``kind`` reaches."""
    from kubed.config.plain.annotations import _parts

    from .fields import is_setting_class

    seen = {} if seen is None else seen
    for each in _parts(kind):
        if isinstance(each, type) and is_setting_class(each) and each not in seen:
            seen[each] = None
            for said in said_by(each).values():
                _classes_in(said.type, seen)
    return seen


def bound(
    declared: Declared, name: str, lower: Iterable[Declared], again: Iterable[Again]
) -> Bound:
    """``declared`` by the ``name`` that it has in a container. ``lower`` are those of
    one value that it takes the place of, and it has from them what it doesn't say."""
    said = declared.said
    definition = declared.definition
    if isinstance(definition, Definition):
        how: dict[str, Any] = {}
        for each in lower:
            how = said_again(how, each.said.how)
            if definition.kind is UNSAID:
                said = said._replace(type=each.said.type)
        said = said._replace(how=said_again(how, said.how))
    changes: dict[tuple[str, ...], dict[str, Any]] = {}
    for more in again:
        path = more.path[1:]
        _check_path(said, path, more, name)
        changes[path] = said_again(changes.get(path, {}), more.more)
    said = changed(said, changes)
    made = Bound(declared, name, said, changes)
    had: dict[str, str] = {}
    for part in made.inputs:
        for its in filter(None, (part.env, part.arg)):
            if (other := had.setdefault(its, part.path)) != part.path:
                raise Miswired(f"{other} and {part.path} both have {its}")
    return made


def _check_path(said: Said, path: tuple[str, ...], more: Again, name: str) -> None:
    at = name
    for each in path:
        cls = class_in(said.type)
        if cls is None or "read" in said.how:
            raise Miswired(f"{more.at}: {at} is one value, and has no settings in it")
        its = said_by(cls)
        if each not in its:
            raise Miswired(
                f"{more.at}: there is no {each!r} in {at!r}, which has {', '.join(its)}"
            )
        said, at = its[each], f"{at}.{each}"


def declared_by(recipe: Recipe | None) -> Declared | None:
    """The setting that ``recipe`` reads. None for what gives one in another way, such
    as code that set it."""
    return getattr(recipe.factory if recipe else None, "declared", None)
