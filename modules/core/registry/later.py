"""A key of the config that is declared without loading what reads it.

``@config`` needs the class, and so pydantic, which takes longer to import than all of
the core. A module that is loaded for every command says its settings here instead. The
class is loaded once somebody asks for the key.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any, NamedTuple

from . import registry
from .keys import Declared, check_the_top

if TYPE_CHECKING:
    from kubed.config import Key


class Setting(NamedTuple):
    """One setting, with what ``kubed.config.Setting`` has. ``None`` for ``env`` or
    ``arg`` is that it has none."""

    path: str
    type: Any
    env: str | None
    arg: str | None
    doc: str
    default: Any
    kind: str = "value"
    required: bool = False
    word: int | None = None
    file: bool = True


class _Key:
    """The ``Key``, which is made once more is asked of it than its settings."""

    def __init__(self, name: str, later: Later) -> None:
        self.name, self.settings, self._later = name, later.settings, later
        self.file = later._load_type is not None or later.settings[0].file

    @cached_property
    def _key(self) -> Key:
        from kubed.config import Key

        return Key(self.name, self._later.type, **self._later.alone)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._key, name)


class Later(Declared):
    """The key ``name``, declared in the file that makes this. ``load`` gives its
    class, whose settings have to be these. A key that is one value has none."""

    def __init__(
        self,
        name: str,
        settings: Sequence[Setting],
        load: Callable[[], type] | None,
        caller: Any = None,
    ) -> None:
        self.settings, self._load_type = settings, load
        super().__init__(name, None, {}, caller or sys._getframe(1))
        del self.type  # it is looked up below, once somebody asks

    def is_a(self, cls: Any) -> bool:
        # A section is a model of pydantic's, so most classes are told without its own.
        if self._load_type and not hasattr(cls, "__pydantic_validator__"):
            return False
        return self.type is cls

    def called(self, name: str) -> Any:
        return self._named.setdefault(name, _Key(name, self))  # type: ignore[arg-type]

    @cached_property
    def type(self) -> Any:  # type: ignore[override]
        return self._load_type() if self._load_type else self.settings[0].type

    @property
    def alone(self) -> dict[str, Any]:
        """What the ``Key`` of one value has beside its type."""
        if self._load_type:
            return {}
        (one,) = self.settings
        given = {} if one.required else {"default": one.default}
        arg = one.word or one.arg or False
        its = {"doc": one.doc, "env": one.env or False, "arg": arg, "file": one.file}
        return {**given, **its}


def later(
    name: str, settings: Sequence[Setting], load: Callable[[], type] | None = None
) -> None:
    """Declares a top-level key as ``@config(name)`` does, and loads its class when
    somebody asks for the key: ``load`` gives it. ``settings`` are those of the class,
    said here, so that the command line and ``--help`` have them without it.

        later("broker", (Setting("broker.url", str, "BROKER_URL", ...),), load)

    With no ``load`` it is one value, as ``key(name, ...)`` declares, and ``settings``
    has that alone: ``later("region", (Setting("region", str, "REGION", ...),))``.
    """
    caller = sys._getframe(1)
    check_the_top(caller, "later", name)
    registry.CLASSIFIERS.append(Later(name, settings, load, caller))
