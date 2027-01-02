"""``Hooks``: calls what there is by a name, and gives no name a meaning."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterator
from typing import Any

from ..container.container import Container
from ..leaving import held
from ..registry.annotations import _parameters, takes_the_rest
from ..registry.hooks import Hook
from ..registry.inputs import input_of
from ..registry.marks import SELF
from ..registry.registry import provide
from ..registry.symbols import THE_CONTAINER, fits, label_of, need_of


class Found:
    """One hook, as it is in one container. To call it fills its needs. ``file`` is
    where it is from, and is empty for one that was put in the container itself."""

    def __init__(self, box: Container, label: str, made: Any, hook: Hook) -> None:
        self.label, self.hook = label, hook
        self.file: str = getattr(made, "file", "")
        self._box, self._made = box, made
        self._takes: dict[type, str | None] = {}

    @property
    def name(self) -> str:
        return self.label.rpartition(":")[2]

    async def __call__(self, value: Any = None) -> Any:
        if (kind := type(value)) not in self._takes:
            self._takes[kind] = self._for(value)
        name = self._takes[kind]
        given = {} if name is None else {name: value}
        return await self._box.call(self.hook.function, **given)

    def _for(self, value: Any) -> str | None:
        """The parameter that ``value`` is for. One that names another class isn't: what
        it asks for is missing, and that has to be said."""
        function, left = self.hook.function, None
        for each in _parameters(function):
            if takes_the_rest(each) or each.name == getattr(function, SELF, None):
                continue
            wanted, optional = need_of(each.annotation)
            if is_one := _is_one(value, wanted):
                return each.name
            if is_one is False and not (optional and value is None):
                continue
            ours = self._box.meanings.need(each, function) is not None
            if left is None and not ours and input_of(each) is None:
                left = each.name
        return left


def _is_one(value: Any, kind: Any) -> bool | None:
    """None when ``kind`` can't say: there is none, or it is ``Any`` or a protocol."""
    if not inspect.isclass(kind) or kind is inspect.Parameter.empty:
        return None
    try:
        return isinstance(value, kind)
    except TypeError:
        return None


@provide
class Hooks:
    """Calls the hooks that there are by a name. What has something to tell looks for
    them, and so gives the name its meaning:

        @command
        async def buy(hooks: Hooks, orders: Orders):
            order = await hooks.run("order:placed", await orders.place())

        @hook("order:placed")
        async def mail(order: Order, post: Post): ...

    First come those of this container alone, then the core's, the modules' and the
    app's, in each by file and as they are written there. ``at`` can be several names of
    one thing, as a command has.
    """

    def __init__(self, container: THE_CONTAINER) -> None:  # type: ignore[valid-type]
        self._box: Container = container  # type: ignore[assignment]

    def find(self, at: str | tuple[str, ...]) -> list[Found]:
        """Those that are called at ``at``, in that order. They are worked out once,
        until something is registered, loaded or removed."""
        names = (at,) if isinstance(at, str) else at
        return self._box.meanings.kept((Hooks, names), lambda: self._sorted(names))

    def _sorted(self, names: tuple[str, ...]) -> list[Found]:
        found = [one for one in self._there(names) if one[1].hook is not None]
        found.sort(key=lambda one: (one[0], one[1].hook.number))
        return [each for _, each in found]

    def _there(self, names: tuple[str, ...]) -> Iterator[tuple[Any, Found]]:
        box, meanings = self._box, self._box.meanings
        own, registered = meanings.there_are(Hook)
        for symbol in dict.fromkeys((*own, *registered)):
            label = label_of(symbol) or ""
            if not any(fits(label.rpartition(":")[0], each) for each in names):
                continue
            if symbol in own:
                thing = box._now(symbol, (), None)
                yield (-1, ""), Found(box, label, symbol, thing)
            # Two packages can have one of the same name, and each is called.
            for made in (traced.made for traced in registered.get(symbol, ())):
                assert made.recipe is not None
                thing = box.build_now(made.recipe.factory)
                yield meanings.place(made.file), Found(box, label, made, thing)

    async def run(self, at: str | tuple[str, ...], value: Any = None) -> Any:
        """One after another. What one gives is what the next one gets, and the end of
        that is given here. One that loads a module may bring more, which are called
        too. The first error ends it, and comes out as it was raised."""
        called: set[Any] = set()
        found: list[Found] | None = None
        while found is not (now := self.find(at)):
            found = now
            for each in found:
                if each._made in called:
                    continue
                called.add(each._made)
                if (given := await each(value)) is not None:
                    value = given
                if self.find(at) is not found:
                    break
        return value

    async def all(self, at: str | tuple[str, ...], value: Any = None) -> list[Any]:
        """All at the same time, each in a call of its own, and what each gives. Every
        one of them ends before an error comes out: as it was raised when it is the only
        one, and several in an ``ExceptionGroup``."""

        async def alone(each: Found) -> Any:
            async with self._box.in_call():
                return await each(value)

        calls = (held(alone(each)) for each in self.find(at))
        ended: list[Any] = await asyncio.gather(*calls, return_exceptions=True)
        errors = [e[1] if isinstance(e, tuple) else e for e in ended]
        if errors := [each for each in errors if each is not None]:
            several = BaseExceptionGroup(f"hooks at {at} failed", errors)
            raise errors[0] if len(errors) == 1 else several
        return [given for given, _ in ended]
