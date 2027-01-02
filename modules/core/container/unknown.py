"""What nothing of an app knows, of what it was given: ``ConfigService.unknown``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..registry.inputs import flag_of, is_flag
from ..settings.declared import KeyFile
from ..settings.held import Setting

if TYPE_CHECKING:
    from .container import Container


@dataclass(frozen=True, repr=False)
class Unknown:
    """What no setting has taken so far. It is false when there is nothing. As a text it
    has no value of the line, since that can be a secret."""

    args: tuple[str, ...] = ()
    """The words that the app was started with, but for those of a setting and those
    that a command was given."""
    file: tuple[str, ...] = ()
    """The names at the top of the config file that no setting of it has."""
    code: tuple[str, ...] = ()
    """Where code says something again of a setting that isn't there."""

    def __bool__(self) -> bool:
        return bool(self.args or self.file or self.code)

    def __str__(self) -> str:
        flags = dict.fromkeys(flag_of(each) for each in self.args if is_flag(each))
        said = [", ".join(flags)] if flags else []
        if self.args and not flags:
            said = [f"{len(self.args)} of the words that the app was started with"]
        if self.file:
            said.append(f"{', '.join(map(repr, self.file))} in the config file")
        return "; ".join([*said, *self.code])

    __repr__ = __str__


def unknown(container: Container) -> Unknown:
    """Reads the config file for it, and no setting."""
    keys = container.meanings.settings
    given, args = keys.given(), []
    if given is not None:
        places = keys.there().words
        every = any(each.many for those in places.values() for each in those.values())
        args = given.unused(None if every else max(places, default=0))
    file = container._now(KeyFile, (), None)
    names = [n for n in keys.meanings.labels(Setting) if not keys.by_code.is_closed(n)]
    return Unknown(tuple(args), file.unknown(names), tuple(keys.said_of_nothing()))
