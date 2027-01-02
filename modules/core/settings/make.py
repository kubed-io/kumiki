"""Making an object of a class of settings out of its values, and taking one apart."""

from __future__ import annotations

import re
import typing
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from ..errors import KubedError, Misconfigured
from ..interfaces.setting import hidden_in
from ..registry.symbols import bare_of
from .definition import UNSAID
from .fields import (
    Changes,
    Path,
    Said,
    class_in,
    copied,
    fields_of,
    is_setting_class,
    names_in,
)
from .quoted import _unquoted
from .secret import SecretStr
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


def coded(
    said: Said,
    changes: Changes,
    needs: Needs,
    path: Path,
    given: Any = UNSAID,
    stays: Callable[[Any, Said], bool] | None = None,
) -> Any:
    """What the setting is by the code alone, or with what is ``given`` of it: a class
    of settings has what a mapping says of it, and its defaults for the rest.

    ``stays`` is for who can check it in another way: it says whether a default is right
    as it is. This is ``UNSAID`` when one isn't, or when there is none."""
    kind, how = said
    cls = None if "read" in how else class_in(kind)
    if given is UNSAID or (cls is not None and isinstance(given, Mapping)):
        its = how.get("default", UNSAID)
        its = how["make"]() if "make" in how else its if its is UNSAID else copied(its)
        if stays and its is not UNSAID and not stays(its, said):
            return UNSAID
        both = given is not UNSAID and isinstance(its := taken_apart(its), Mapping)
        given = {**its, **given} if both else its if given is UNSAID else given
    if cls is None:
        if given is UNSAID and stays is None:
            raise Misconfigured(f"{'.'.join(path)} isn't set, and has no default")
        if type(given) is int and kind is float:
            return float(given)
        if isinstance(given, str) and bare_of(kind) is SecretStr:
            return SecretStr(given)
        return _each(given, kind, needs, path)
    if not (given is UNSAID or isinstance(given, Mapping)):
        return given
    given = {} if given is UNSAID else given
    if wrong := next((each for each in given if each not in names_in(cls)), None):
        has = ", ".join(names_in(cls))
        raise Misconfigured(f"there is no {wrong!r} in {'.'.join(path)}: it has {has}")
    values = {}
    for name, its, more in fields_of(cls, changes):
        one = given.get(name, UNSAID)
        values[name] = coded(its, more, needs, (*path, name), one, stays)
        if values[name] is UNSAID:
            return UNSAID
    return put_together(cls, values, needs, path)


def _each(given: Any, kind: Any, needs: Needs, path: Path) -> Any:
    """``given`` with what is in it as its class has it, when it is many of one."""
    *_, its = typing.get_args(kind) or (None,)
    if not isinstance(given, (dict, list)) or class_in(its) is None:
        return given
    there = given.items() if isinstance(given, dict) else enumerate(given)
    found = {k: coded(Said(its, {}), {}, needs, (*path, str(k)), v) for k, v in there}
    return found if isinstance(given, dict) else [*found.values()]
