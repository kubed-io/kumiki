"""What stands for the value of a setting: its class, as ``server: Server``, and its
definition, as ``region: REGION``."""

from __future__ import annotations

import inspect
from typing import Annotated, Any

from ..registry.registry import Classifier
from ..registry.symbols import SINGLETON, Label, name_of
from ..settings.declared import Declared
from ..settings.definition import Definition
from ..settings.held import Setting


def named_ones(made: Any) -> list[Any]:
    """The class or the definition that stands for what ``made`` declares."""
    return [] if made.definition is None else [made.definition]


class Stands(Classifier):
    """Gives the value of the setting ``name`` to whoever asks for it by ``kind``."""

    stands_for = False

    def __init__(self, kind: Any, name: str, declared: Declared) -> None:
        by = kind if isinstance(kind, Definition) else Annotated[kind, Label(name)]
        super().__init__(_Value(kind, name, declared), by, SINGLETON)


class _Value:
    def __init__(self, kind: Any, name: str, declared: Declared) -> None:
        self.__module__, self.__qualname__ = declared.file, name_of(kind)
        self.__firstlineno__ = declared.made.__firstlineno__
        asked = Any if isinstance(kind, Definition) else kind
        self._of = (kind, name)
        self.asks = f"whoever needs {name_of(kind)}"
        self.__signature__ = inspect.Signature(
            [
                inspect.Parameter(
                    "setting",
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=Annotated[Setting[asked], Label(name)],
                )
            ]
        )

    def __call__(self, *, setting: Setting[Any]) -> Any:
        return setting.value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Value) and self._of == other._of

    def __hash__(self) -> int:
        return hash(self._of)
