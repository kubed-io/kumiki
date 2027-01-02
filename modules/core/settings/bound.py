"""What ``kubed.config`` makes of a setting that is described: its ``Key``, which reads
and checks it, and what is known of it then."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from ..errors import Misconfigured, Miswired
from ..interfaces.setting import Setting
from ..registry.references import References
from .declared import Bound, Described
from .make import taken_apart

if TYPE_CHECKING:
    from kubed.config import Key, Merged
    from kubed.config.plain.parts import Part

    from ..container import Container


def key_of(it: Bound) -> Key:
    """Made once, with the models of its classes."""
    if it.key is None:
        from .model import key_of

        try:
            it.key = key_of(it.name, it.said, it.changes)
        except Miswired:
            raise
        except (TypeError, ValueError) as error:
            raise Miswired(f"{error}. It is from {it.declared.place}") from None
    return it.key


class Known(Described):
    """What is known of a setting that was read."""

    def __init__(self, box: Container, it: Bound) -> None:
        super().__init__(it)
        self._box, self._it = box, it
        self.merged: Merged | None = None  # when something in it was a reference

    @property
    def parts(self) -> list[Part]:
        return self._it.parts

    def schema(self) -> dict[str, Any]:
        with in_a_line():
            return key_of(self._it).schema()

    async def check(self, setting: Setting[Any]) -> None:
        with in_a_line():
            key_of(self._it).set_by_code((), taken_apart(setting.value))

    async def again(self, setting: Setting[Any]) -> None:
        if self.merged is None:
            return
        from .again import ask_again

        references = await self._box.resolve(References, (), type(setting))
        await ask_again(setting, self, references)


@contextmanager
def in_a_line() -> Iterator[None]:
    """What is wrong with a value, as an error for who runs the app."""
    from kubed.config import ConfigError

    try:
        yield
    except ConfigError as error:
        first, *wrong = str(error).splitlines()
        said = "; ".join(map(str.strip, wrong)) or first
        raise Misconfigured(said) from None
