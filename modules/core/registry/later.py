"""A key of the config that is declared without loading what reads it.

``@config`` needs the class, and so pydantic, which takes longer to import than all of
the core. A plugin that is loaded for every command says its settings here instead. The
class is loaded once somebody asks for the key.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any, NamedTuple

from .keys import Declared

if TYPE_CHECKING:
    from kubed.config import Key


class Setting(NamedTuple):
    """One setting, with what ``kubed.config.Setting`` has."""

    path: str
    type: Any
    env: str
    arg: str
    doc: str
    default: Any
    kind: str = "value"
    required: bool = False


class _Key:
    """The ``Key``, which is made once more is asked of it than its settings."""

    def __init__(self, name: str, later: Later) -> None:
        self.name, self.settings, self._later = name, later.settings, later

    @cached_property
    def _key(self) -> Key:
        from kubed.config import Key

        return Key(self.name, self._later.type)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._key, name)


class Later(Declared):
    """The key ``name``, declared in the module that makes this. ``load`` gives its
    class, whose settings have to be these."""

    def __init__(
        self, name: str, settings: Sequence[Setting], load: Callable[[], type]
    ) -> None:
        self.settings, self._load_type = settings, load
        super().__init__(name, None, {}, sys._getframe(1))
        del self.type  # it is looked up below, once somebody asks

    def called(self, name: str) -> Any:
        return self._named.setdefault(name, _Key(name, self))  # type: ignore[arg-type]

    @cached_property
    def type(self) -> Any:  # type: ignore[override]
        return self._load_type()
