"""Going through a value, with what is secret in it kept aside."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from enum import Enum
from typing import Any

from ..errors import Missing
from ..interfaces.setting import MASK, Setting, value_of
from .fields import is_setting_class, names_in, sensitive_in

Paths = frozenset[tuple[str, ...]]

_MANY = (Mapping, list, tuple, set, frozenset)


def is_whole(value: Any) -> bool:
    """Whether ``value`` is one thing, as a number is, and has no parts to print."""
    return not (
        isinstance(value, _MANY)
        or is_setting_class(type(value))
        or hasattr(type(value), "__pydantic_fields__")
        or hasattr(type(value), "__dataclass_fields__")
    )


def told(
    value: Any,
    hidden: Paths = frozenset(),
    hide: Callable[[Any], Any] = lambda secret: MASK,
    at: tuple[str, ...] = (),
) -> Any:
    """``value`` as JSON has it, with what ``hide`` gives in the place of each secret: a
    value of a secret type, one that says it is ``sensitive``, and those at ``hidden``.
    Of a class of settings it is the settings alone."""
    if value is None:
        return None
    if at in hidden or hasattr(type(value), "get_secret_value"):
        return hide(value)
    if is_setting_class(type(value)):
        secret = sensitive_in(type(value))
        return {
            name: hide(each) if name in secret and each is not None else each
            for name, its in vars_of(value).items()
            for each in [
                its if name in secret else told(its, hidden, hide, (*at, name))
            ]
        }
    if isinstance(value, Mapping):
        return {
            _key(key): told(each, hidden, hide, (*at, str(key)))
            for key, each in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [told(each, hidden, hide, (*at, str(i))) for i, each in enumerate(value)]
    return value


def _key(key: Any) -> str:
    return str(key.value if isinstance(key, Enum) else key)


def vars_of(value: Any) -> dict[str, Any]:
    """The settings of an object of a class of them, by name."""
    return {name: getattr(value, name) for name in names_in(type(value))}


def secrets_in(value: Any, hidden: Paths = frozenset()) -> list[Any]:
    """Each secret in ``value``, as it is."""
    found: list[Any] = []
    told(value, hidden, found.append)
    return found


def hide(setting: Setting[Any]) -> None:
    """Has the log hide the secrets in ``setting``, when there is a log."""
    if (masks := sys.modules.get("kubed.core.logs.masks")) is None:
        return
    if setting._about.sensitive is not False:
        for each in secrets_in(setting.value, setting._about.hidden):
            masks.keep(each, all_of_it=True)
    masks.keep(setting.value)


# -- by a path -------------------------------------------------------------------------


def at_path(value: Any, path: str) -> Any:
    """What is at ``path`` in ``value``, which is that of the first name in it."""
    at, *parts = path.split(".")
    for part in parts:
        value = value_of(value)
        try:
            value = _step(value, part)
        except (LookupError, AttributeError, ValueError):
            has = ", ".join(_names_in(value)) or "nothing in it"
            raise Missing(
                f"there is no {part!r} in {at!r} of the config: it has {has}"
            ) from None
        at = f"{at}.{part}"
    return value


def _step(value: Any, part: str) -> Any:
    """What is called ``part`` in ``value``. An object is asked as Python asks it, and a
    mapping or a list by a key or a number."""
    if isinstance(value, Mapping):
        return next(each for key, each in value.items() if str(key) == part)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        if not part.isdecimal():
            raise LookupError(part)
        return value[int(part)]
    if part not in _names_in(value):
        raise LookupError(part)
    return getattr(value, part)


def _names_in(value: Any) -> list[str]:
    """What a path can go on with after ``value``."""
    if isinstance(value, Mapping):
        return list(map(str, value))
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [str(i) for i in range(len(value))]
    cls = type(value)
    if cls.__module__ == "builtins":
        return []
    names = names_in(cls) if is_setting_class(cls) else []
    own = [*getattr(cls, "model_fields", ()), *getattr(value, "__dict__", ())]
    # What a class works out of its settings, as `url` of a host and a port.
    for base in cls.__mro__[:-1]:
        own += [n for n, each in vars(base).items() if not callable(each)]
    hidden = ("_", "model_")
    return list(dict.fromkeys(n for n in (*names, *own) if not n.startswith(hidden)))
