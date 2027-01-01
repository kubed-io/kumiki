"""Going through a value, with what is secret in it kept aside."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import Enum
from typing import Any

from .fields import is_setting_class, sensitive_in
from .held import MASK, Setting, hidden_in, value_of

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
    from .fields import names_in

    return {name: getattr(value, name) for name in names_in(type(value))}


def secrets_in(value: Any, hidden: Paths = frozenset()) -> list[Any]:
    """Each secret in ``value``, as it is."""
    found: list[Any] = []
    told(value, hidden, found.append)
    return found


def as_json(value: Any) -> Any:
    """For what writes JSON, and finds a ``Setting`` or an object of a class of them."""
    if isinstance(value, Setting) or is_setting_class(type(value)):
        return told(value_of(value), hidden_in(value))
    raise TypeError(f"a {type(value).__qualname__} can't be written as JSON")
