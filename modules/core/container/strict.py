"""A type of which not all that is imported counts, as a command is, or what serves."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..registry.registry import Classifier


class Strict:
    """``modules`` is whether those of a loaded module count beside the app's and the
    core's. ``implies`` makes what is there because labels begin with a word."""

    def __init__(
        self, modules: bool, implies: Callable[[str], Classifier] | None
    ) -> None:
        self.modules, self.implies = modules, implies
        self._implied: dict[str, Classifier] = {}

    def implied(self, prefix: str) -> Classifier:
        """Always the same one, since what is built is told by what it is built from."""
        assert self.implies is not None
        if prefix not in self._implied:
            self._implied[prefix] = self.implies(prefix)
        return self._implied[prefix]


def implied_by(labels: Iterable[str]) -> list[str]:
    """Every name that stands before one of ``labels`` and isn't one itself."""
    labels = dict.fromkeys(labels)
    words = [each.split() for each in labels]
    every = {" ".join(each[:n]): None for each in words for n in range(1, len(each))}
    return [each for each in every if each not in labels]
