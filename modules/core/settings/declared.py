"""A setting as it was declared, and the reading of it when somebody asks for it.

One is a thing in the container like any other: of the type ``Setting``, with its name
as the label. So layers, modules, ``remove`` and ``move`` are what they are for
everything else. ``kubed.config`` reads it, and is only imported then.
"""

from __future__ import annotations

import inspect
import logging
import os
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import Misconfigured, Miswired
from ..registry import registry
from ..registry.annotations import _parameters, file_of, takes_the_rest
from ..registry.inputs import Arguments, input_of
from ..registry.references import OWN, Reference, References
from ..registry.symbols import SINGLETON, Label, Recipe, place_of
from .definition import (
    UNSAID,
    Definition,
    check_defaults,
    check_how,
    check_name,
    check_the_top,
    only_of_a_class,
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
from .held import MASK, About, Setting
from .make import Own, Refused, default_of, taken_apart

if TYPE_CHECKING:
    from kubed.config import Found, Key, Merged
    from kubed.config.plain.parts import Part

    from ..container import Container as THE_CONTAINER
else:
    from ..registry.registry import THE_CONTAINER

log = logging.getLogger("kubed.core")

CONFIG_FILE = "CONFIG_FILE"  # names the config file, and so does this flag
CONFIG_FLAG = "--config-file"


def symbol(name: str) -> Any:
    return Annotated[Setting, Label(name)]


# -- what the forms of ``setting`` record ----------------------------------------------


def declare_line(name: str, kind: Any, how: dict[str, Any], caller: Any) -> Any:
    """``setting("region", default="north")``. With no type and no default it may be the
    decorator of a class or a function too, which Python calls it with right after."""
    check_the_top(caller, f"setting({name!r})")
    path = tuple(name.split("."))
    for each in path:
        check_name(each)
    if len(path) > 1:
        made = Definition(name, kind, how, caller)
        registry.CLASSIFIERS.append(Again(made, path, caller))
        return made
    made = Definition(name, kind, how, caller)
    pending = kind is UNSAID and not how.keys() & {"default", "make"}
    declared = Declared(name, made, caller)
    if pending:
        made._waits = lambda it: _instead(declared, it, name, how, caller)
    else:
        check_defaults(path, how)
    registry.CLASSIFIERS.append(declared)
    return made


def _instead(was: Declared, made: Any, name: str, how: Any, caller: Any) -> Any:
    from .definition import decorated

    registry.CLASSIFIERS.remove(was)
    return decorated(made, name, how, caller)


def declare_function(
    function: Any, name: str | None, how: dict[str, Any], caller: Any
) -> Definition:
    """``@setting`` over a function: its name, its type and what makes its default."""
    name = name or getattr(function, "__name__", "")
    check_the_top(caller, f"setting {name!r}")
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
    registry.CLASSIFIERS.append(Declared(name, made, caller))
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
        check_the_top(caller, f"setting({name!r})")
        check_name(name)
        registry.CLASSIFIERS.append(Declared(name, cls, caller, how))
    CLASSES.add(cls)
    return cls


class Declared(registry.Classifier):
    """A top-level setting as it was declared. ``made`` is its definition, or a class of
    settings."""

    stands_for = False

    def __init__(
        self, name: str, made: Any, caller: Any, how: Mapping[str, Any] | None = None
    ) -> None:
        self.definition, self._of_a_class = made, dict(how or {})
        super().__init__(Reading(self, name, caller), symbol(name), SINGLETON)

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


def registered(
    name: str, kind: Any, default: Any, how: dict[str, Any], caller: Any
) -> Declared:
    """What ``config.register`` declares, for one container."""
    how = how if default is UNSAID else {**how, "default": default}
    check_how(name, how)
    check_name(name)
    if class_in(kind) is not None and isinstance(kind, type):
        only_of_a_class(kind, how)
        return Declared(name, kind, caller, how)
    check_defaults((name,), how)
    return Declared(name, Definition(name, kind, how, caller), caller)


class Again(registry.Classifier):
    """What was said again of one setting in a class, by its path."""

    stands_for = False

    def __init__(self, definition: Definition, path: tuple[str, ...], caller: Any):
        super().__init__(definition, self)
        self.path, self.definition = path, definition
        self.file = definition.__module__
        self._load = registry.load_of(self.file)
        self.at = f"setting({definition.name!r}) in {self.file} ({definition.place})"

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

    @cached_property
    def key(self) -> Key:
        from .model import key_of

        try:
            return key_of(self.name, self.said, self.changes)
        except Miswired:
            raise
        except (TypeError, ValueError) as error:
            raise Miswired(f"{error}. It is from {self.declared.place}") from None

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


class Known(About):
    """What a container knows of a setting that it gave."""

    def __init__(self, box: THE_CONTAINER, it: Bound) -> None:
        self._box, self._it = box, it
        part = it.parts[0]
        self.type, self.doc = it.said.type, part.doc or ""
        given = it.said.how.get("default")
        hides = part.sensitive and given is not None and class_in(self.type) is None
        self.default = MASK if hides else part.default
        self.sensitive = any(each.sensitive for each in it.parts)
        self.hidden = it.hidden
        self.merged: Merged | None = None  # when something in it was a reference

    @property
    def parts(self) -> list[Part]:
        return self._it.parts

    def schema(self) -> dict[str, Any]:
        with in_a_line():
            return self._it.key.schema()

    async def check(self, setting: Setting[Any]) -> None:
        with in_a_line():
            self._it.key.set_by_code((), taken_apart(setting.value))

    async def again(self, setting: Setting[Any]) -> None:
        if self.merged is None:
            return
        from .again import ask_again

        references = await self._box.resolve(References, (), type(setting))
        await ask_again(setting, self, references)


class Reading:
    """What the container calls for a setting. It is from where that was declared, and
    needs what the constructors of its classes do."""

    def __init__(self, declared: Declared, name: str, caller: Any) -> None:
        self.declared = declared
        self.__module__ = caller.f_globals.get("__name__", "")
        self.__qualname__ = f"setting({name!r})"
        self.__firstlineno__ = caller.f_lineno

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
                while name in found or name in ("_box", "_file"):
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
        mine = {"_box": THE_CONTAINER, "_file": KeyFile}
        needs = [
            each.replace(name=name, kind=by_name)
            for name, (_, _, each) in self._takes.items()
            if isinstance(each, inspect.Parameter)
        ]
        return inspect.Signature(
            [inspect.Parameter(n, by_name, annotation=a) for n, a in mine.items()]
            + needs
        )

    def _needs(self, given: Mapping[str, Any]) -> dict[type, dict[str, Any]]:
        found: dict[type, dict[str, Any]] = {}
        for name, (cls, its, each) in self._takes.items():
            if isinstance(each, Own):
                found.setdefault(cls, {})[its] = each
            elif name in given:
                found.setdefault(cls, {})[its] = given[name]
        return found

    def __call__(self, _box: THE_CONTAINER, _file: KeyFile, **given: Any) -> Any:
        """The ``Setting``, or what gives it once it is awaited: when something in it is
        a reference that somebody in the container answers."""
        settings, needs = _box.meanings.settings, self._needs(given)
        it = settings.bound(self.declared)
        settings.check_names(it)
        texts = settings.texts_of(it)
        for each in it.inputs:
            if each.arg is not None:
                settings.read_with.pop(each.arg, None)
                if each.arg in texts:
                    settings.read_with[each.arg] = texts[each.arg]
        code = settings.by_code.given(self.declared)
        about = Known(_box, it)
        if not (
            texts or code or _file.file or any(map(_in_the_environment, it.inputs))
        ):
            try:
                value = default_of(it.said, it.changes, needs, (it.name,))
            except Refused as error:
                raise it.refused(error, {}) from None
            if value is not UNSAID:  # and then nothing of it needed pydantic
                return self._done(_box, _file, it, value, {}, about)
        return self._read(_box, _file, it, texts, code, needs, about)

    def _read(
        self,
        box: THE_CONTAINER,
        file: KeyFile,
        it: Bound,
        texts: Any,
        code: Any,
        needs: Any,
        about: Known,
    ) -> Any:
        from .model import as_its_own

        with in_a_line():
            schemes = box.names(Reference)
            merged = it.key.merged(file.file, flags=texts, schemes=schemes, code=code)
        theirs = [each for each in merged.references if each.scheme not in OWN]
        about.merged = merged if merged.references else None

        def finish(found: Found) -> Any:
            by = {p: s for p, s in found.sources.items() if s.kind != "default"}
            try:
                return as_its_own(found.value, needs, (it.name,))
            except Refused as error:
                raise it.refused(error, by) from None

        def value(read: Callable[[str], str]) -> Any:
            from kubed.config import Resolver

            # A scheme that was moved is still answered, and isn't listed.
            known = dict.fromkeys([*schemes, *(each.scheme for each in theirs)], read)
            with in_a_line():
                found = merged.resolved(Resolver(os.environ, Path.cwd(), known))
            return self._done(box, file, it, finish(found), found.sources, about)

        async def found() -> Any:
            references = await box.resolve(References, (), self)
            await references.find(theirs)
            return value(references.last)

        return found() if theirs else value(str)  # which nothing calls

    def _done(
        self,
        box: THE_CONTAINER,
        file: KeyFile,
        it: Bound,
        value: Any,
        sources: Mapping[str, Any],
        about: Known,
    ) -> Setting[Any]:
        made: Setting[Any] = Setting(it.name, value, _said(sources), about=about)
        if (masks := sys.modules.get("kubed.core.logs.masks")) is not None:
            masks.keep(made)
        line = box.values.get(Arguments)
        if line is None or line.running:
            box.meanings.settings.warn(file)
        return made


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


def _in_the_environment(part: Part) -> bool:
    return bool(part.env and os.environ.get(part.env, "").strip())


def _said(sources: Mapping[str, Any]) -> str:
    """What set a setting, for a person."""
    said = {"file": "the config file", "code": "code", "word": "word"}
    found = dict.fromkeys(
        each.name
        if each.kind in ("env", "arg")
        else f"word {each.name}"
        if each.kind == "word"
        else said.get(each.kind, str(each))
        for each in sources.values()
        if each.kind != "default"
    )
    return ", ".join(map(str, found)) or "its default"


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


@contextmanager
def in_a_line() -> Iterator[None]:
    """What is wrong with a value, as an error for who runs the app."""
    from kubed.config import ConfigError

    try:
        yield
    except ConfigError as error:
        first, *wrong = str(error).splitlines()
        said = "; ".join(map(str.strip, wrong)) or first
        raise Misconfigured(said) from None


class KeyFile:
    """The config file, which is read once, or none."""

    def __init__(self, path: str | None) -> None:
        self.file: Any = None
        if path:
            from kubed.config import ConfigFile

            self.file = ConfigFile(path)
        self._told = False

    def warn(
        self,
        known: Iterable[str],
        moved: Callable[[str], str],
        closed: Callable[[str], bool],
    ) -> None:
        """Says once which of its names are no setting. One that a module brings is
        known when that is loaded, so it is said when what loads any has had its turn.
        And which are ``closed`` to the file, which is as good as none."""
        if self._told or self.file is None:
            return
        from kubed.config import ConfigError, unknown_keys

        self._told = True
        with suppress(ConfigError):  # whoever asked for a setting was told
            names = list(known)
            unknown = unknown_keys(self.file, names)
            there = unknown_keys(self.file, unknown)
            if shut := [each for each in there if closed(each)]:
                log.warning(
                    "%s has %s, which the config file can't set",
                    self.file.path,
                    ", ".join(map(repr, shut)),
                )
            if unknown:
                said = [
                    f"{each!r}" + (f" (it is {now!r} by now)" if now != each else "")
                    for each in unknown
                    for now in [moved(each)]
                ]
                log.warning(
                    "%s has %s, and there is no such setting. The settings are %s",
                    self.file.path,
                    ", ".join(said),
                    ", ".join(map(repr, names)),
                )


@registry.provide
def key_file(container: THE_CONTAINER) -> KeyFile:
    given = container.meanings.settings.text_of(CONFIG_FLAG) or ""
    container.meanings.settings.read_with[CONFIG_FLAG] = given or None
    path = given if str(given).strip() else os.environ.get(CONFIG_FILE, "")
    return KeyFile(path if path.strip() else None)


def declared_by(recipe: Recipe | None) -> Declared | None:
    """The setting that ``recipe`` reads. None for what gives one in another way, such
    as code that set it."""
    return getattr(recipe.factory if recipe else None, "declared", None)
