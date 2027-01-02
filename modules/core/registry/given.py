"""``AppArguments``: what an app was started with, whatever its commands are given.

The flags of settings among them count for the whole life of the app, and a word for
the setting that says which one it is: ``setting("entrypoint", str, arg=1)``. Everything
else is left, for the main function to hand to a command, or for nobody.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..errors import Invalid, Miswired
from .inputs import HELP, Arguments, is_flag, without_values


class AppArguments(Arguments):
    """The arguments of the process, or those that ``App(args=...)`` was given."""

    def __init__(self, words: Sequence[str] = ()) -> None:
        super().__init__(words)
        # No setting and no word is one of these.
        self.help = any(each in HELP for each in self.left)
        self.left = [each for each in self.left if each not in HELP]
        # The words that a run was given too. They are the run's then, and no setting's.
        self._handed: list[str] = []
        self.runs: list[str] = []  # every word that a run was given

    @property
    def flags(self) -> list[str]:
        """Those that aren't known, or not yet."""
        return [each for each in self.left if is_flag(each)]

    def at(self, number: int, many: bool, whose: str) -> str | list[str] | None:
        """The word with this ``number``, and with ``many`` all from there on. What
        comes after a flag that nobody knows may be its value, so it is an error there.
        """
        words, unsure = self._words()
        found = words[number - 1 :] if many else words[number - 1 : number]
        if unsure and (many or not found):
            raise Invalid(
                f"{without_values(self.flags[:1])} is no flag of a setting, so "
                f"nobody can tell which word is the one for {whose}: words go before it"
            )
        if any(each is word for each in found for word in self._handed):
            raise _both(number, whose)
        # Copies, so that a run that is given the value isn't taken for one that is
        # given the line.
        copies = [f"{each} "[:-1] for each in found]
        return (copies if many else copies[0]) if copies else None

    def _words(self) -> tuple[list[str], bool]:
        """The words that are known to be some, and whether others may be."""
        at = next((i for i, each in enumerate(self.left) if is_flag(each)), None)
        if at is None:
            return [*self.left, *self._literal], False
        rest = [each for each in self.left[at:] if not is_flag(each)]
        return self.left[:at], bool(rest or self._literal)

    def more_than(self, places: int) -> int:
        """How many words there are after the first ``places``, when no run has them."""
        return 0 if self._handed else max(0, len(self._words()[0]) - places)

    def unused(self, places: int | None) -> list[str]:
        """What is left when the first words, as many as ``places``, are settings, or
        all with None, and what a run was given is that one's."""
        words, _ = self._words()
        mine = len(words) if places is None else min(places, len(words))
        left = [*self.left, *self._literal][mine:]
        theirs = [*self.runs]
        found = []
        for each in left:
            if each in theirs:
                theirs.remove(each)
            else:
                found.append(each)
        return found

    def hand_over(self, words: Sequence[str], number: int, whose: str | None) -> None:
        """A run is given ``words``. An error when the one with this ``number`` is among
        them and a setting, ``whose``, was read from it: it can't be both."""
        found = self._words()[0][number - 1 : number]
        # The very one, and not one that reads alike: the main function may name a
        # command that somebody has typed too. Of one letter, all are the same.
        theirs = [each for each in found if any(each is word for word in words)]
        if whose and any(len(each) > 1 for each in theirs):
            raise _both(number, whose)
        self._handed += theirs


def _both(number: int, whose: str) -> Miswired:
    return Miswired(
        f"word {number} of the line is the setting {whose!r}, and app.run was given "
        "it as part of a command too. Run what the setting says, as in "
        f"app.run(app.config.{whose}), or give the setting a flag in place of "
        f"arg={number}"
    )
