"""What a request asks for: the calling client, its inputs and what they resolve to.

Each name is imported on first use, so ``client`` loads without FastMCP.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .delivery import (  # noqa: F401  (re-exported)
        BinaryPointer,
        Delivery,
        DeliveryDefault,
        Found,
        Instructions,
        Level,
        Resolved,
        SkillCount,
        current,
    )

__all__ = [
    "BinaryPointer",
    "Delivery",
    "DeliveryDefault",
    "Instructions",
    "Resolved",
    "SkillCount",
    "current",
]

# Names of ``delivery`` that ``*`` leaves out.
_UNLISTED = ("Found", "Level")


# Hidden from type checkers, so an unknown name stays an error to them.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        if name not in __all__ and name not in _UNLISTED:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(import_module(".delivery", __name__), name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__, *_UNLISTED})
