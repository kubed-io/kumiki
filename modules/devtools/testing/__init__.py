"""``testing``: the fixture for a test with an app in it. Installing ``kubed-devtools``
is all that it takes, and nothing of the core is imported before a test asks for it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tested import Tested, Testing

__all__ = ["Tested", "Testing"]


def __getattr__(name: str):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from . import tested

    return getattr(tested, name)
