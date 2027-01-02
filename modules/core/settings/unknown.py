"""What nothing of an app knows, of what it was given: ``KubedConfig.unknown``."""

from __future__ import annotations

from dataclasses import dataclass

from ..registry.inputs import flag_of, is_flag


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
