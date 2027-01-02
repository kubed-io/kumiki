"""What was removed and moved in one container, and what became of each thing by that.

A change goes by layers, as registering does: each layer changes what those below it
brought, and a module what another module did too. Within a layer it goes by file, and
in a file as it is written.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple

from ..errors import KubedError, Miswired, TooLate
from ..registry import changes
from ..registry.changes import Change
from ..registry.module import BRINGING
from ..registry.registry import Classifier, read_of
from ..registry.symbols import Label, fits, label_of, name_of, place_of, same, type_of
from .plain import is_candidate

if TYPE_CHECKING:
    from .meanings import Meaning, Meanings

CORE, MODULE, APP, OWN = range(4)  # the layers. The last is what was done to it alone


class Step(NamedTuple):
    """A change, as it is for the things of one type in one container."""

    change: Change
    rank: int
    words: bool  # what a label's words begin goes with it, as a command's do
    taken: frozenset[Any] = frozenset()  # where it may not move anything

    def of(self, symbol: Any, file: str = "") -> Any:
        """What ``symbol``, which ``file`` registers, is after it: another one, or None
        when it is removed."""
        new, old = self.change.new, label_of(self.change.old)
        if symbol != self.change.old and not fits(old, label_of(symbol), file):
            label = label_of(symbol) or ""
            if not self.words or old is None or not label.startswith(f"{old} "):
                return symbol
            if new is not None:
                label = f"{label_of(new)}{label.removeprefix(old)}"
                new = Annotated[type_of(symbol), Label(label)]
        return symbol if new in self.taken else new

    def __str__(self) -> str:
        who = "a module" if self.rank == MODULE else "the app"
        did = "removed" if self.change.new is None else "moved"
        return f"{who} {did} it, in {self.change.place}"


class Traced(NamedTuple):
    """Something that is registered, and what became of it: each symbol that it had, up
    to the one that it has now, what gave it that one, and what removed it."""

    made: Classifier
    had: tuple[Any, ...]
    moved: Step | None = None
    gone: Step | None = None

    @property
    def symbol(self) -> Any:
        return self.had[-1]


class Changes:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self.own: list[Change] = []  # done to this container
        self._steps: dict[Any, list[Step]] = {}
        self._state: Any = None

    def forget(self, module: type) -> None:
        self.own = [each for each in self.own if each.module is not module]

    def changed(self) -> None:
        self._steps, self._state = {}, None

    # -- what they do to a thing -----------------------------------------------------

    def of(self, bare: Any) -> list[Step]:
        """The changes of the type ``bare``, in the order that they go in."""
        if not self.own and not changes.CHANGES:
            return []  # as for most apps, and every need of every call asks
        if self._state != (state := self.meanings.state()):
            self._steps, self._state = {}, state
        try:
            known = bare in self._steps
        except TypeError:  # an unhashable annotation is never a key
            return []
        if not known:
            self._steps[bare] = self._sorted(bare)
        return self._steps[bare]

    def _sorted(self, bare: Any) -> list[Step]:
        meanings = self.meanings
        there = [
            each
            for each in list(changes.CHANGES)
            if type_of(each.old) == bare and each.live and meanings.counts(each.file)
        ]
        there += [each for each in self.own if type_of(each.old) == bare]
        if not there:
            return []
        words, apps = meanings.in_words(bare), meanings.apps_own(bare)
        found = []
        for each in there:
            if words and each.new is not None and label_of(each.new) is None:
                raise Miswired(
                    f"{name_of(each.old)} is moved to no label in {each.place}, and a "
                    f"{name_of(bare)} is only ever asked for by its name"
                )
            done_here = each.own and each.module is None
            rank = OWN if done_here else meanings.layer(each.file)
            # The app wins, so a module moves nothing to where the app has its own.
            taken = apps if rank <= MODULE else frozenset()
            found.append(Step(each, rank, words, taken))
        # What was done to the container goes as it was done, from wherever that was.
        return sorted(found, key=lambda s: (s.rank, s.rank != OWN and s.change.file))

    def trace(self, made: Classifier) -> Traced:
        """What became of ``made``."""
        traced = Traced(made, (read_of(made),))
        for step in self.of(type_of(traced.symbol)):
            if not self._reaches(step, made.file):
                continue
            if (symbol := step.of(traced.symbol, made.file)) is None:
                return traced._replace(gone=step)
            if symbol != traced.symbol:
                traced = traced._replace(had=(*traced.had, symbol), moved=step)
        return traced

    def _reaches(self, step: Step, file: str) -> bool:
        """Whether ``step`` is about what ``file`` registers: what is in a layer below
        it, or another module's."""
        layer = self.meanings.layer(file)
        if step.rank != layer or layer != MODULE:
            return step.rank > layer
        owner = self.meanings.owner
        return owner(step.change.file) != owner(file)

    # -- what they do to whoever asks --------------------------------------------------

    def follow(self, key: Any) -> Any:
        """The symbol that what had ``key`` has now, or None when it was removed."""
        for step in self.of(type_of(key)):
            if (key := step.of(key)) is None:
                return None
        return key

    def now(self, key: Any) -> Any:
        """``key``, or where it was moved to when nothing else has it by now."""
        if not self.of(type_of(key)):
            return key
        own, found = self.meanings.there_are(type_of(key))
        return key if key in own or key in found else self.follow(key) or key

    def lost(self, key: Any) -> list[Traced]:
        """What was removed that had the symbol ``key``."""
        if not self.of(bare := type_of(key)):
            return []
        traces = map(self.trace, self.meanings.registered(bare))
        return [traced for traced in traces if traced.gone and key in traced.had]

    def removed(self, key: Any) -> str:
        """Who removed what ``key`` stood for, and whose it was, to add to an error, or
        nothing."""
        lost = self.lost(key)
        steps = [traced.gone for traced in lost if traced.gone]
        now = key
        for step in self.of(type_of(key)):
            if (after := step.of(now)) is not None:
                now = after
            elif step.rank > MODULE or self._keeps_from(step, key):
                steps.append(step)
        if not steps:
            return ""
        whose = " and ".join(traced.made.place for traced in lost)
        last = max(steps, key=lambda step: step.rank)
        return f"{last}. It was {whose}" if whose else str(last)

    def why(self, key: Any) -> str:
        """What was removed or moved that has to do with ``key``, which nothing fills,
        to add to an error."""
        if said := self.removed(key):
            return f": {said}"
        came = [s.change for s in self.of(type_of(key)) if s.change.new == key]
        return "".join(
            f". {name_of(each.old)} is moved there in {each.place}, and there is none"
            for each in came
        )

    def class_removed(self, cls: Any) -> Any:
        """What removed ``cls``, or what it was registered as, so that it isn't built by
        itself, and the symbol that it had. None when nothing did."""
        for step in self.of(cls):
            if step.of(cls) is None and self._keeps_from(step, cls):
                return cls, step
        for each in self.meanings.made_from(cls):
            if gone := (traced := self.trace(each)).gone:
                return traced.had[0], gone
        return None

    def _keeps_from(self, step: Step, cls: Any) -> bool:
        """Whether ``step`` is for the class ``cls`` too when nothing registers it. An
        app's is for its own ones."""
        if not is_candidate(cls):
            return False
        layer = self.meanings.layer(cls.__module__)
        return self._reaches(step, cls.__module__) or step.rank == layer == APP

    # -- and to what is built ----------------------------------------------------------

    def trace_of(self, meaning: Meaning) -> Traced | None:
        """What became of ``meaning``. None when nothing of its type was changed."""
        symbol, base = meaning.symbol, meaning.steps[0]
        if base is None or symbol in self.meanings.recipes:
            return None
        if not self.of(bare := type_of(symbol)):
            return None
        for traced in map(self.trace, self.meanings.registered(bare)):
            if symbol in traced.had and same(base, traced.made.recipe):
                return traced
        return None

    def since(self, was: Meaning) -> Step | None:
        """What removed or moved ``was`` after it was built."""
        from .each import one_of  # which needs this file

        if (one := one_of(was)) is not None:
            return self.meanings.eaches.since(one)
        if (traced := self.trace_of(was)) is not None:
            return traced.gone or (
                traced.moved if traced.symbol != was.symbol else None
            )
        base = was.steps[0]
        if base is None or base.factory is not was.symbol:
            return None
        if was.symbol in self.meanings.recipes or not self.of(was.symbol):
            return None
        found = self.class_removed(was.symbol)
        return found and found[1]

    def do(self, change: Change, building: Iterable[Any]) -> None:
        """Removes or moves something in this container alone, or for the module that is
        being loaded. An error when the app would change what was built, or is
        ``building``, and then nothing is changed."""
        meanings, bare, module = self.meanings, type_of(change.old), BRINGING.get()
        if module is not None:
            change.module, change.file = module, module.__module__
        busy: list[Any] = []
        if module is None or meanings.layer(change.file) > MODULE:
            busy = [k for k in (*meanings.built, *building) if type_of(k) == bare]
        before = {key: self._stands_for(key) for key in busy}
        its_own = meanings.values, meanings.recipes
        kept = [dict(things) for things in its_own]
        step = Step(change, OWN, meanings.in_words(bare))
        own, found = meanings.there_are(bare)
        after = {} if module else {s: step.of(s) for s in (*own, *found)}
        moves = {symbol: new for symbol, new in after.items() if new != symbol}
        self.own.append(change)
        try:
            for things in its_own:
                had = {s: things.pop(s) for s in moves if s in things}
                for symbol in moves.values():
                    things.pop(symbol, None)
                things |= {moves[s]: v for s, v in had.items() if moves[s] is not None}
            meanings.changed()
            self.of(bare)  # which refuses one that makes no sense
            for key in busy:
                if self._stands_for(key) != before[key]:
                    was = meanings.built.get(key)
                    raise too_late(key, was) if was else being_built(key)
        except BaseException:
            self.own.remove(change)
            for things, had in zip(its_own, kept, strict=True):
                things.clear()
                things |= had
            meanings.changed()
            raise

    def _stands_for(self, key: Any) -> Any:
        """What tells whether ``key`` stands for the same as before."""
        try:
            return self.meanings.anew(key) or self.class_removed(key)
        except KubedError:  # for whoever asks
            return None


def being_built(symbol: Any) -> TooLate:
    return TooLate(
        f"{name_of(symbol)} is being built, so it can't stand for something else now"
    )


def too_late(key: Any, was: Meaning, now: Any = "") -> TooLate:
    return TooLate(
        f"{name_of(key)} is built already, from {place_of(was.recipe.factory)}, so it "
        "can't stand for something else now" + (f": {now}" if now else "")
    )
