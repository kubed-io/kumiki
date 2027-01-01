"""``Config``, the base of a section, and ``@config``, which marks one with its key."""

from __future__ import annotations

import keyword
from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel, ConfigDict

M = TypeVar("M", bound=BaseModel)

# The stamp ``config`` leaves on a class. A dunder name, so pydantic leaves it alone,
# and read from the class's own ``vars()``, so a subclass never inherits a key.
_STAMP = "__kubed_config_key__"


class Config(BaseModel):
    """The base a section may subclass. It refuses unknown keys.

    ``Inject[Config]`` resolves to the whole loaded config.
    """

    model_config = ConfigDict(extra="forbid")


def _check_key(key: object, *, any_name: bool = False) -> None:
    """``any_name`` is for who gives a model's attribute another name than the key."""
    if not isinstance(key, str):
        raise TypeError(f"A config key must be a str, got a {type(key).__qualname__}")
    if (
        not key.isidentifier()
        or keyword.iskeyword(key)
        or key.startswith(("_", "model_"))
        or (hasattr(BaseModel, key) and not any_name)
    ):
        raise ValueError(
            f"{key!r} can't be a config key: it must be an identifier that isn't a "
            "Python keyword, doesn't start with '_' or 'model_', and isn't an "
            "attribute of a pydantic model"
        )


def config(key: str | None = None) -> Callable[[type[M]], type[M]]:
    """Mark a pydantic model as a section of the server's config.

    ``@config()`` marks the root section, whose fields sit at the top of the config.
    ``@config("recording")`` marks a keyed section, which sits under that key. The class
    is returned unchanged, and the server picks it up through ``sections=``.

    A subclass doesn't inherit its parent's mark: a subclass that should replace its
    parent carries its own ``@config(key)``. A section may be any ``BaseModel`` that
    forbids unknown keys, and ``Config`` is one.

    The composed top level is frozen, and so a ``mode="after"`` validator on the root
    section can't assign to ``self``. Keyed sections aren't frozen, so their validators
    can.

    Args:
        key: The section's key, an identifier that isn't a Python keyword, doesn't
            start with ``_`` or ``model_`` and isn't an attribute of ``BaseModel``.
            ``None`` is the root.

    Raises:
        TypeError: The key isn't a ``str``, the decorator was written without
            parentheses, or the decorated class isn't a ``BaseModel`` subclass.
        ValueError: The key can't name a section.
    """
    if isinstance(key, type):
        raise TypeError(
            f"Write @config(), with parentheses, to mark {key.__qualname__} "
            "as the root section"
        )
    if key is not None:
        _check_key(key)

    def stamp(cls: type[M]) -> type[M]:
        if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
            kind = cls.__qualname__ if isinstance(cls, type) else type(cls).__qualname__
            raise TypeError(
                f"@config marks a pydantic BaseModel subclass, got {kind}"
                f"{'' if isinstance(cls, type) else ' (an instance)'}"
            )
        setattr(cls, _STAMP, key)
        return cls

    return stamp


class _Top(Config):
    """The top of the composed config: frozen, whatever the root section says.

    A library that gives every config items of its own, which no section supplies,
    hands in a frozen top that has them.
    """

    model_config = ConfigDict(frozen=True)
