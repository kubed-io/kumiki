"""Making an object of a class of settings out of its values, and taking one apart."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from ..errors import KubedError, Misconfigured
from ..interfaces.setting import hidden_in
from .definition import UNSAID
from .fields import (
    Changes,
    Path,
    Said,
    class_in,
    copied,
    fields_of,
    is_secret,
    is_setting_class,
    names_in,
)
from .walk import secrets_in

Needs = Mapping[
    type, Mapping[str, Any]
]  # what the constructor of each class has injected


class Refused(Exception):
    """What a check of somebody's own says of the setting at ``path``, without any
    secret that is in ``value``."""

    def __init__(self, path: Path, error: ValueError, value: Any, of: Any = None):
        words = words_of(error)
        self.path, self.said = path, unquoted(words, value, of)
        self.words = re.findall(r"\w+", words)  # which may name a setting
        super().__init__(path, self.said)


def put_together(cls: type, values: Mapping[str, Any], needs: Needs, path: Path) -> Any:
    """An object of ``cls`` with its settings in it, and then its own constructor."""
    thing = object.__new__(cls)
    vars(thing).update(values)
    if cls.__init__ is object.__init__:
        return thing
    takes = needs.get(cls, {})
    given = {n: values[v.name] if isinstance(v, Own) else v for n, v in takes.items()}
    try:
        cls.__init__(thing, **given)
    except KubedError:
        raise
    except ValueError as error:
        raise Refused(path, error, [values, thing]) from error
    return thing


def unquoted(said: str, value: Any, setting: Any = None) -> str:
    """``said`` without any secret that is in ``value``, which ``setting`` has."""
    hidden = hidden_in(setting)
    from kubed.config.masking.quoted import _unquoted

    return _unquoted(said, _texts(secrets_in(value, hidden)))


class Own:
    """Stands for a setting of the class itself among what its constructor takes, as the
    one of a dataclass does."""

    def __init__(self, name: str) -> None:
        self.name = name


def words_of(error: ValueError) -> str:
    """What a ``ValueError`` says. That of pydantic would quote the value."""
    if callable(errors := getattr(error, "errors", None)):
        found = errors(include_input=False, include_url=False)
        each = (f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in found)
        return "; ".join(said.removeprefix(": ") for said in each)
    return str(error) or type(error).__name__


def _texts(secrets: list[Any]) -> Iterator[str]:
    for each in secrets:
        if hasattr(each, "get_secret_value"):
            if hasattr(each, "_held"):  # behind a reference, and it knows its last text
                each = getattr(each._held, "heard", "")
            else:
                each = each.get_secret_value()
        if isinstance(each, Mapping):
            each = [*each, *each.values()]
        if isinstance(each, (list, tuple, set, frozenset)):
            yield from _texts(list(each))
        elif each is not None and not isinstance(each, bool):
            yield (
                each.decode(errors="replace") if isinstance(each, bytes) else str(each)
            )


def taken_apart(value: Any) -> Any:
    """``value`` with a mapping of its settings for each object of such a class, as what
    checks it has them."""
    if is_setting_class(type(value)):
        return {n: taken_apart(getattr(value, n)) for n in names_in(type(value))}
    return rebuilt(value, taken_apart)


def rebuilt(value: Any, each: Callable[[Any], Any]) -> Any:
    """``value`` with ``each`` called for everything in it, or itself when that changes
    nothing."""
    if isinstance(value, dict):
        found = {key: each(one) for key, one in value.items()}
        same = all(found[key] is one for key, one in value.items())
        return value if same else found
    if type(value) in (list, tuple, set, frozenset):
        many = [each(one) for one in value]
        same = all(new is one for new, one in zip(many, value, strict=True))
        return value if same else type(value)(many)
    return value


# -- without pydantic ------------------------------------------------------------------


def default_of(
    said: Said, changes: Changes, needs: Needs, path: Path, *, checked: bool = True
) -> Any:
    """What the setting is when nothing sets it, or ``UNSAID`` when that can't be told
    without pydantic: when it has no default, or one that has to be checked. Not
    ``checked``, it is what the code says, and an error when it says nothing."""
    kind, how = said
    given: Any = {}
    if not checked and how.keys() & {"default", "make"}:
        given = copied(how["default"]) if "default" in how else how["make"]()
        if class_in(kind) is None or not isinstance(given, Mapping) or "read" in how:
            return given
    elif not checked and (class_in(kind) is None or "read" in how):
        raise Misconfigured(
            f"{'.'.join(path)} has no default, and this app has nothing that reads one"
        )
    if checked and "default" in how:
        value = how["default"]
        # No default is a reference, which pydantic's side says.
        may_be_one = is_secret(said) or how.get("references")
        is_one = may_be_one and isinstance(value, str) and "://" in value
        if set(how) - _FREE or is_one or not _is_of(value, kind):
            return UNSAID
        return float(value) if kind is float else copied(value)
    if checked and "make" in how and kind in _PLAIN and not set(how) - _FREE:
        value = how["make"]()
        return value if type(value) is kind and not is_secret(said) else UNSAID
    cls = class_in(kind)
    if cls is None or (checked and how.keys() & {"make", "read"}):
        return UNSAID
    values = {**given}
    for name, its, more in fields_of(cls, changes):
        if name in given:
            continue
        values[name] = default_of(its, more, needs, (*path, name), checked=checked)
        if values[name] is UNSAID:
            return UNSAID
    return put_together(cls, values, needs, path)


_FREE = frozenset(
    ("default", "make", "doc", "env", "arg", "file", "read", "sensitive", "references")
)
_PLAIN = (str, int, float, bool, bytes, type(None))


def _is_of(value: Any, kind: Any) -> bool:
    """Whether ``value`` is plainly of the type ``kind``. What isn't plain is for
    pydantic to say."""
    import typing

    from kubed.config.plain.annotations import _members, _strip

    kind = _strip(kind)
    if typing.get_origin(kind) is typing.Literal:
        return type(value) in _PLAIN and any(
            value == each and type(value) is type(each)
            for each in typing.get_args(kind)
        )
    if _members(kind) is not None:
        return any(_is_of(value, each) for each in typing.get_args(kind))
    if kind is None or kind is type(None):
        return value is None
    if kind in _PLAIN:
        return type(value) is kind or (kind is float and type(value) is int)
    origin, args = typing.get_origin(kind) or kind, typing.get_args(kind)
    if type(value) is not origin:
        return False
    if origin is dict:
        keys, its = args or (str, None)
        return not value or all(
            _is_of(k, keys) and (not args or _is_of(v, its)) for k, v in value.items()
        )
    if origin in (list, set, frozenset):
        return not value or (bool(args) and all(_is_of(v, args[0]) for v in value))
    return False
