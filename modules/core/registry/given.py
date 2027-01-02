"""``AppArguments``: what an app was started with, whatever its commands are given.

The config takes its own out of it, as it comes to know what that is: a flag of a
setting, and a word for the one that says which word it is: ``setting("entrypoint", str,
arg=1)``. Everything else is left, for the main function to hand to a command, or for
nobody.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from ..errors import Invalid, Miswired
from .inputs import HELP, Arguments, Owned, is_flag, without_values


class AppArguments(Arguments):
    """The arguments of the process, or those that ``App(args=...)`` was given."""

    def __init__(self, words: Sequence[str] = ()) -> None:
        super().__init__(words)
        # No setting and no word is one of these.
        self.help = any(each in HELP for each in self.left)
        self.left = [each for each in self.left if each not in HELP]
        self.runs: list[str] = []  # every word that a run was given
        self._places: dict[int, bool] = {}  # those of settings, and whether it has all
        self._read: list[tuple[int, list[str], str]] = []  # by whom, when one was
        # Says how the app is started and leaves, if somebody asked for that.
        self.explain: Callable[[], None] = lambda: None

    def less(self, owned: Mapping[str, Owned]) -> AppArguments:
        """These without the flags in ``owned``, which are still here."""
        found = AppArguments()
        found.left, found._literal = [*self.left], self._literal
        found.settings, found.runs = {**self.settings}, self.runs
        found._read = self._read
        found.lift(owned)
        return found

    def at(self, number: int, many: bool, whose: str) -> str | list[str] | None:
        """The word with this ``number``, and with ``many`` all from there on. What
        comes after a flag that nobody knows may be its value, so it is an error there.
        """
        words, unsure = self._words()
        found = words[number - 1 :] if many else words[number - 1 : number]
        if unsure and (many or not found):
            flags = [each for each in self.left if is_flag(each)]
            raise Invalid(
                f"{without_values(flags[:1])} is no flag of a setting, so "
                f"nobody can tell which word is the one for {whose}: words go before it"
            )
        if _shared(found, self.runs):
            raise _both(number, whose)
        self._read.append((number, found, whose))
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

    def place(self, number: int, many: bool) -> None:
        """The word with this ``number`` is a setting's, or all from there on."""
        self._places[number] = many

    def _of_a_setting(self, number: int) -> bool:
        return any(
            number == at or (many and number > at) for at, many in self._places.items()
        )

    @property
    def spare(self) -> list[str]:
        """The words that are no setting's."""
        words = enumerate(self._words()[0], 1)
        return [each for number, each in words if not self._of_a_setting(number)]

    def unused(self) -> list[str]:
        """What is left: no setting has taken it, and no run was given it."""
        sure, theirs = len(self._words()[0]), [*self.runs]
        found = []
        for number, each in enumerate([*self.left, *self._literal], 1):
            if number <= sure and self._of_a_setting(number):
                continue
            if each in theirs:
                theirs.remove(each)
            else:
                found.append(each)
        return found

    def hand_over(self, words: Sequence[str]) -> None:
        """A run is given ``words``. An error when one of them is a setting that was
        read already: it can't be both."""
        if not self.words:
            return
        self.runs += words
        for number, found, whose in self._read:
            # Of one letter, all are the same.
            if any(len(each) > 1 for each in _shared(found, words)):
                raise _both(number, whose)


def _shared(found: Sequence[str], words: Sequence[str]) -> list[str]:
    """Those of ``found`` that are in ``words``. The very one, and not one that reads
    alike: the main function may name a command that somebody has typed too."""
    return [each for each in found if any(each is word for word in words)]


def _both(number: int, whose: str) -> Miswired:
    return Miswired(
        f"word {number} of the line is the setting {whose!r}, and app.run was given "
        "it as part of a command too. Run what the setting says, as in "
        f"app.run(app.config.{whose}), or give the setting a flag in place of "
        f"arg={number}"
    )
