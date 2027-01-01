"""``SecretStr``: pydantic's, without loading pydantic before there is one.

A module that every command loads says with it that a setting is a secret. What is got
is pydantic's own ``SecretStr``, and ``isinstance`` and calling this go by that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic import SecretStr as SecretStr
else:

    class _Later(type):
        def __instancecheck__(cls, thing: Any) -> bool:
            return isinstance(thing, real(cls))

        def __subclasscheck__(cls, other: type) -> bool:
            return other is cls or issubclass(other, real(cls))

        def __call__(cls, text: str) -> Any:
            return real(cls)(text)

    class SecretStr(metaclass=_Later):
        """A text that doesn't print itself. ``get_secret_value()`` gives it."""

        def get_secret_value(self) -> str: ...

        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return handler.generate_schema(real(cls))


def real(kind: Any) -> Any:
    """``kind``, or pydantic's own for this one."""
    if kind is SecretStr and not TYPE_CHECKING:
        from pydantic import SecretStr as found

        return found
    return kind
