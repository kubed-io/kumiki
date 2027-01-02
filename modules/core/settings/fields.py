"""What a class of settings has: each setting in it, with its type and what is said of
it, and the parts that an env var, a flag or the file can set.

The types are read when somebody needs them, as a name in one can be defined further
down. None of it imports pydantic.
"""

from __future__ import annotations

import copy
import sys
import typing
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple
from weakref import WeakKeyDictionary, WeakSet

from kubed.config.plain.annotations import _members, _parts, _strip
from kubed.config.plain.names import _default_arg, _default_env
from kubed.config.plain.parts import Part, _flag_kind, _shown

from ..errors import Miswired
from .definition import UNSAID, Definition, NotSet, check_defaults, flags_of

Path = tuple[str, ...]
Changes = Mapping[Path, Mapping[str, Any]]  # what was said again, by the path below


class Said(NamedTuple):
    """One setting: the type of its value, and what was said of it."""

    type: Any
    how: Mapping[str, Any]


# The classes with ``@setting``, and what is in each.
CLASSES: WeakSet[type] = WeakSet()
_SAID: WeakKeyDictionary[type, dict[str, Said]] = WeakKeyDictionary()
_SECRET: WeakKeyDictionary[type, frozenset[str]] = WeakKeyDictionary()


def is_setting_class(cls: Any) -> bool:
    return isinstance(cls, type) and any(base in CLASSES for base in cls.__mro__)


def class_in(kind: Any) -> type | None:
    """The one class of settings that ``kind`` is, past ``Annotated`` and ``None``."""
    kind = _strip(kind)
    members = _members(kind)
    if members is not None:
        kind = _strip(members[0]) if len(members) == 1 else None
    return kind if is_setting_class(kind) else None


def _definitions(cls: type) -> dict[str, list[Definition]]:
    """Every definition of each setting of ``cls``, the nearest first. What a class has
    under that name and doesn't say ``setting`` of ends it."""
    found: dict[str, list[Definition]] = {}
    for base in reversed(cls.__mro__):
        for name, its in vars(base).items():
            if isinstance(its, Definition):
                found.setdefault(name, []).insert(0, its)
            else:
                found.pop(name, None)
    return found


def names_in(cls: type) -> list[str]:
    return list(_definitions(cls))


def has_settings(cls: type) -> bool:
    return any(isinstance(v, Definition) for b in cls.__mro__ for v in vars(b).values())


def said_again(how: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """``how`` with ``more`` over it. A default takes the place of one that is made."""
    drop = {"default", "make"} if more.keys() & {"default", "make"} else set()
    return {**{k: v for k, v in how.items() if k not in drop}, **more}


def said_by(cls: type) -> dict[str, Said]:
    """Each setting of ``cls`` by name. One that is written again in a class below says
    only what is new."""
    if (found := _SAID.get(cls)) is None:
        found = _SAID[cls] = {n: _said(cls, n, d) for n, d in _definitions(cls).items()}
    return found


def _said(cls: type, name: str, definitions: list[Definition]) -> Said:
    how: dict[str, Any] = {}
    for each in reversed(definitions):
        how = said_again(how, each.how)
    kind = UNSAID
    for each in definitions:
        if (
            each.owner is not None
            and (kind := _annotated(each.owner, name)) is not UNSAID
        ):
            break
    where = f"{cls.__qualname__}.{name}"
    if isinstance(kind, Definition) and kind in definitions:
        raise Miswired(f"the type of {where} is its own name: call one of them another")
    return Said(_or_of_default(kind, how, where), how)


def _annotated(owner: type, name: str) -> Any:
    """What ``owner`` itself annotates ``name`` with, or ``UNSAID``."""
    if sys.version_info >= (3, 14):
        import annotationlib

        forward = annotationlib.Format.FORWARDREF
        written = annotationlib.get_annotations(owner, format=forward)
    else:
        written = vars(owner).get("__annotations__", {})
    if name not in written:
        return UNSAID
    # A setting can be called as a type is, and isn't that.
    within = {n: v for n, v in vars(owner).items() if not isinstance(v, Definition)}
    space = getattr(sys.modules.get(owner.__module__), "__dict__", {})
    return read_type(written[name], space, within, f"{owner.__qualname__}.{name}")


def read_type(written: Any, space: Any, within: Any, where: str) -> Any:
    def alone() -> None: ...

    alone.__annotations__ = {"its": written}
    try:
        found = typing.get_type_hints(alone, dict(space), within, include_extras=True)
    except Exception as error:
        raise Miswired(f"the type of {where} can't be read: {error}") from error
    return found["its"]


def _or_of_default(kind: Any, how: Mapping[str, Any], where: str) -> Any:
    if kind is not UNSAID:
        return kind
    if how.get("default") is None:
        raise Miswired(f"nothing says the type of {where}: annotate it")
    return type(how["default"])


class Returned:
    """The type that a function with ``@setting`` gives, until somebody needs it."""

    def __init__(self, function: Any) -> None:
        self.function = function

    def read(self) -> Any:
        from ..registry.annotations import returned

        where = f"the setting {self.function.__name__!r}"
        try:
            kind = returned(self.function)
        except Exception as error:
            raise Miswired(f"the type of {where} can't be read: {error}") from error
        if kind is None:
            raise Miswired(f"nothing says the type of {where}: def ...() -> str")
        return kind


def said_of(definition: Definition) -> Said:
    """What was said of a setting that isn't in a class. Without a type and a default it
    is a text that has to be given."""
    kind, how = definition.kind, definition.how
    if isinstance(kind, Returned):
        kind = definition.kind = kind.read()
    if kind is UNSAID:
        name = definition.name
        kind = str if "default" not in how and "make" not in how else kind
        if kind is UNSAID and not name:
            raise Miswired(
                f"a setting in {definition.place} has no name, and is in no class: "
                "setting('its_name', ...)"
            )
        kind = _or_of_default(kind, how, f"the setting {name!r}")
    return Said(kind, how)


def copied(value: Any) -> Any:
    """A default as one app has it. None of them changes that of another."""
    whole = value is None or type(value) in (str, int, float, bool, bytes)
    return value if whole else copy.deepcopy(value)


def by_hand(cls: type, name: str) -> Any:
    """What the setting ``name`` is in an object of ``cls`` that nobody has read from
    the config, as in a test."""
    kind, how = said_by(cls)[name]
    if "default" in how:
        return copied(how["default"])
    if "make" in how:
        return how["make"]()
    if (inner := class_in(kind)) is not None:
        return inner()
    raise NotSet(f"{name} of {cls.__qualname__} isn't set, and has no default")


def is_secret(said: Said) -> bool:
    """Whether the whole value is one: it says so, or its type does."""
    if said.how.get("sensitive"):
        return True
    return any(
        hasattr(typing.get_origin(p) or p, "get_secret_value")
        for p in _parts(said.type)
    )


def sensitive_in(cls: type) -> frozenset[str]:
    """The settings of ``cls`` that are said to be secret, whatever their type is."""
    if (found := _SECRET.get(cls)) is None:
        said = said_by(cls).items()
        names = (name for name, each in said if each.how.get("sensitive"))
        found = _SECRET[cls] = frozenset(names)
    return found


def _holds_secret(kind: Any, seen: set[Any]) -> bool:
    """Whether a class of settings that ``kind`` reaches has a secret."""
    for each in _parts(kind):
        if is_setting_class(each) and each not in seen:
            seen.add(each)
            for said in said_by(typing.cast(type, each)).values():
                if is_secret(said) or _holds_secret(said.type, seen):
                    return True
    return False


def below(changes: Changes, name: str) -> dict[Path, Mapping[str, Any]]:
    """The changes of what is in ``name``."""
    return {path[1:]: how for path, how in changes.items() if path[:1] == (name,)}


def changed(said: Said, changes: Changes) -> Said:
    """``said`` with what was said again of that very one."""
    if not (more := changes.get(())):
        return said
    more = dict(more)
    return Said(more.pop("type", said.type), said_again(said.how, more))


def fields_of(cls: type, changes: Changes) -> Iterator[tuple[str, Said, Changes]]:
    """Each setting of ``cls``, with the changes of what is in it."""
    for name, said in said_by(cls).items():
        its = below(changes, name)
        yield name, changed(said, its), its


def parts_of(
    path: Path,
    said: Said,
    changes: Changes,
    on_path: frozenset[type] = frozenset(),
    file: bool = True,
    default: Any = UNSAID,
) -> Iterator[Part]:
    """Every value that the setting at ``path`` is made of, and the names that set each.
    ``default`` is what is said for a class around it."""
    kind, how = said
    inner = class_in(kind) if "read" not in how else None
    group = inner is not None and inner not in on_path
    file = file and how.get("file", True)
    given = how.get("default", UNSAID) if default is UNSAID else default
    env, arg = (how.get(name) for name in ("env", "arg"))
    if not group:
        check_defaults(path, how)
        env = _default_env(path) if env is None else env
        arg = _default_arg(path) if arg is None else arg
    word = arg if type(arg) is int else None
    short = None
    if isinstance(arg, str):
        short, arg = flags_of(arg)
    secret = is_secret(said) or _holds_secret(kind, set())
    made = "make" in how and default is UNSAID
    yield Part(
        ".".join(path),
        kind,
        env or None,
        None if word is not None else typing.cast(Any, arg) or None,
        _flag_kind(kind, as_text="read" in how),
        " ".join((how.get("doc") or (doc_of(inner) if group else "") or "").split()),
        None if secret or given is UNSAID or group else _shown(given),
        given is UNSAID and not made and not group,
        word,
        file,
        secret,
        short,
    )
    if group:
        assert inner is not None
        for name, its, more in fields_of(inner, changes):
            one = UNSAID
            if given is not UNSAID and given is not None:
                one = (
                    given.get(name, UNSAID)
                    if isinstance(given, Mapping)
                    else getattr(given, name)
                )
            yield from parts_of((*path, name), its, more, on_path | {inner}, file, one)


def doc_of(cls: type | None) -> str:
    """The first paragraph of what a class says of itself. A dataclass that says nothing
    has its signature there."""
    doc = (cls.__doc__ or "") if cls else ""
    of_its_own = cls is not None and not doc.startswith(f"{cls.__name__}(")
    return doc.partition("\n\n")[0] if of_its_own else ""


def can_be_set(part: Part) -> bool:
    return any(each is not None for each in (part.env, part.arg, part.word))
