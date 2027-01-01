"""``@command`` and ``@worker``: what an app runs, beside its server.

Only the app's own count (SYS-9, SYS-20): a plugin's commands are named in the app's
extension group, and nothing that a plugin brings starts by itself.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar, overload

from ..errors import Missing, Miswired
from ..interfaces import Server
from ..run import Run
from . import registry
from .annotations import TRAITS, _parameters, kit_of
from .hooks import check_called_once, hooked
from .inputs import Arguments, Input, input_of
from .symbols import TRANSIENT, Label, label_of, name_of, need_of, place_of, symbol_of
from .traits import TRAIT, check_trait, is_trait, lent, trait_of

T = TypeVar("T", bound=Callable[..., Any])
C = TypeVar("C")
F = TypeVar("F")


@dataclass(frozen=True)
class CommandStarting:
    """A command is about to run, and nothing that it needs is built. When a hook fails,
    it doesn't run."""

    command: str


@dataclass(frozen=True)
class CommandEnded:
    """A command has run. ``error`` is why it failed."""

    command: str
    error: BaseException | None = None


class Command:
    """Something to call: a function, a method, or an object with ``__call__``. Whoever
    gets one doesn't care which, and calls it.

    What it is called with goes first. The rest is found: an input on the command line,
    in its env var or by its default, and a need in the container. The line is checked
    before anything else, so a mistake in it opens nothing. Then the hooks before it are
    called, and only then is what it needs built (RULE-77).
    """

    def __init__(
        self,
        function: Any,
        name: str,
        container: Any = None,
        *,
        builds: Iterable[type] = (),
        bind: Callable[[], Awaitable[Any]] | None = None,
        method: bool = False,
        stands_in: bool = False,
        stands_for: Iterable[type] = (),
        doc: str = "",
    ) -> None:
        self.function = function
        self.name = name
        self._container = container
        self._builds = builds  # the classes that are built for it
        self._bind = bind  # builds them, and gives what to call for ``function``
        self._method = method  # ``function`` has a parameter for its object
        self._stands_in = stands_in  # for others, so nobody's hook is about it
        self._stands_for = stands_for  # the classes whose commands come after it
        self.doc = doc

    async def __call__(self, *args: Any, **given: Any) -> Any:
        from ..container.moments import between

        parameters = self._parameters()
        if len(args) > len(parameters):
            raise TypeError(f"{self.name} takes {len(parameters)} arguments")
        given = {**dict(zip([p.name for p in parameters], args, strict=False)), **given}
        self._check_line(parameters, given)
        if self._stands_in:
            return await self._run(given)
        return await between(
            self._container,
            lambda: self._run(given),
            CommandStarting(self.name),
            lambda error=None: CommandEnded(self.name, error),
        )

    def _parameters(self) -> list[inspect.Parameter]:
        """Those that somebody fills: not the object that a method is called on."""
        found = _parameters(self.function)
        return found[1:] if self._method else found

    def own_inputs(self) -> list[Input]:
        return [each for p in self._parameters() if (each := input_of(p)) is not None]

    def takes(self) -> list[tuple[str, list[Input]]]:
        """Who takes what from the line for it: the classes that are built, and then
        itself. Builds nothing."""
        needs = [need_of(each.annotation)[0] for each in self._parameters()]
        builds = [*self._builds, *self._stands_for]
        theirs = self._container.meanings.takers(builds, needs)
        return [*theirs, (self.name, self.own_inputs())]

    @property
    def takes_words(self) -> bool:
        """Whether a word after its name can be a value of its own."""
        return any(not each.flags for each in self.own_inputs())

    def _check_line(
        self, parameters: list[inspect.Parameter], given: dict[str, Any]
    ) -> None:
        """Reads all that it takes from the line, which keeps it for whoever is built,
        and an error when some of it is wrong or something is left."""
        box = self._container
        line = box.values.get(Arguments) or Arguments()
        box.meanings.keys.take(line)  # a plugin that came since can have more
        left = [each for each in parameters if each.name not in given]
        needs = [need_of(each.annotation)[0] for each in left]
        for who, inputs in box.meanings.takers(self._builds, needs):
            line.take(who, inputs)
        line.take(self.name, [each for p in left if (each := input_of(p)) is not None])
        if all(need_of(each.annotation)[0] is not Arguments for each in parameters):
            line.end(self.name)

    async def _run(self, given: dict[str, Any]) -> Any:
        """What it gives. While one that isn't async runs, nothing else does, so a
        signal has to break into it."""
        box = self._container
        if (line := box.values.get(Arguments)) and not self._stands_in:
            line.running = True
            box.warn_of_the_file()
        function = await self._bind() if self._bind else self.function
        kwargs = await box._arguments(
            function, (), box._refuse_session, given=given, who=self.name
        )
        run = box.values.get(Run)
        if run is not None and run.told:  # while the loop was held up
            await asyncio.Event().wait()  # until this is cancelled
        inner = inspect.unwrap(getattr(function, "__func__", function))
        if run is None or inspect.iscoroutinefunction(inner):
            found = function(**kwargs)
        else:
            with run.breakable():
                found = function(**kwargs)
        return await found if inspect.isawaitable(found) else found


@dataclass(frozen=True)
class Worker:
    """A function that is called round after round."""

    function: Any
    name: str
    every: Any = None


def _is_method(function: Any) -> bool:
    return isinstance(function, (classmethod, staticmethod))


def classified(name: str, loaded: Any) -> list[registry.Classifier]:
    """What a plugin's entry point gives, under its name: a server, or the commands that
    a function or a class is."""
    if inspect.isclass(loaded) and issubclass(loaded, Server):
        return [registry.Classifier(loaded, Annotated[Server, Label(name)])]
    if inspect.isclass(loaded) and is_trait(loaded):
        check_trait(loaded)
        if "__call__" not in _own(loaded):
            raise TypeError(f"{place_of(loaded)} has no __call__, to be {name!r}")
        if " " not in name:
            raise TypeError(
                f"{place_of(loaded)} is a trait, and {name!r} doesn't say "
                "whose: its class's name goes first, as in 'service logs'"
            )
        return [_Made(loaded, name, None, trait=loaded)]
    if inspect.isclass(loaded) and "__call__" not in _own(loaded):
        return _methods(loaded, (name,))
    return _commands(loaded, (name,))


MARK = "__kubed_command__"  # on a method: the names that it has under its class


def _commands(made: Any, names: tuple[str, ...]) -> list[registry.Classifier]:
    """The one command that a function or a callable class is, under each name."""
    if inspect.isclass(made):
        if "__call__" not in _own(made):
            raise TypeError(
                f"{place_of(made)} has no __call__, so it isn't a command. A class "
                "whose methods are has @commands"
            )
        return [_Made(made, name, made, "__call__") for name in names]
    check_called_once(made, "@command")
    return [_Made(made, name, None) for name in names]


def _methods(cls: type, prefixes: tuple[str, ...]) -> list[registry.Classifier]:
    """Each method of ``cls`` that is marked, its bases' too, after each prefix."""
    subs: dict[str, str] = {}
    for name in _own(cls):
        for sub in _marked(cls, name):
            subs[sub] = name
    for sub, name in subs.items():
        _check_two_traits(cls, sub, name)
    if not subs:
        raise TypeError(f"no method of {place_of(cls)} has @command")
    return [
        _Made(cls, f"{prefix} {sub}".strip(), cls, name)
        for prefix in prefixes
        for sub, name in subs.items()
    ]


def _check_two_traits(cls: type, sub: str, chosen: str) -> None:
    """An error when ``chosen`` is the command ``sub`` only because its trait came after
    another one that has it too."""

    def origin(name: str) -> tuple[type | None, Any]:
        base = next((each for each in cls.__mro__ if name in vars(each)), None)
        return base, getattr(vars(base).get(name), TRAIT, None) if base else None

    where, trait = origin(chosen)
    for name in _own(cls) if trait else ():
        base, other = origin(name)
        if base is where and other not in (None, trait) and sub in _marked(cls, name):
            raise TypeError(
                f"{name_of(other)} and {name_of(trait)} both have a command {sub!r} "
                f"for {place_of(cls)}: write one of its own"
            )


def implied(prefix: str) -> registry.Classifier:
    """The command that is there because others have ``prefix`` before their names. It
    takes a word, gets the command of that name, and calls it. It is the core's, so
    whoever writes one of that name replaces it."""

    async def choose(box: Any, line: Any, **given: Any) -> Any:
        labels = [each for each in box.names(Command) if each.startswith(f"{prefix} ")]
        # What the classes take for all of their commands can stand before the word.
        for owner in box.meanings.owners(Command, prefix):
            line.read(prefix, box.meanings.flags_of(owner))
        word = line.word()
        label = f"{prefix} {word}"
        if label not in labels:
            label = box.meanings.followed(Command, label)
        if label == f"{prefix} {word}" and label not in labels:
            subs = dict.fromkeys(
                each.removeprefix(prefix).split()[0] for each in labels
            )
            asked = f"{prefix} {word}".strip()
            raise Missing(f"there is no command {asked!r}: it has {', '.join(subs)}")
        found = await box.get(Command, label)
        return await found(**given)

    choose.__annotations__ = {"box": registry.THE_CONTAINER, "line": Arguments}
    return _Made(choose, prefix, None, stands_in=True)


def _own(cls: type) -> list[str]:
    """The names in ``cls`` and its bases, but for ``object``. What goes first comes
    last: a base, then what traits gave a class, and then what it has itself."""
    found: list[str] = []
    for base in reversed(cls.__mro__[:-1]):
        members = vars(base)
        found += sorted(members, key=lambda name: not hasattr(members[name], TRAIT))
    return list(dict.fromkeys(reversed(found)))[::-1]


def _marked(cls: type, attribute: str) -> tuple[str, ...]:
    """The nearest mark, so that a method that overrides one is that command too."""
    if getattr(cls, attribute, None) is None:  # taken away
        return ()
    for base in cls.__mro__:
        method = vars(base).get(attribute)
        if marks := getattr(getattr(method, "__func__", method), MARK, None):
            return marks
    for trait in getattr(cls, TRAITS, ()):  # it is written over the trait's
        if marks := _marked(trait, attribute):
            return marks
    return ()


def _owner(container: Any, trait: type, label: str) -> type:
    """The class whose commands ``label`` is beside."""
    prefix = container.meanings.followed(Command, label.rpartition(" ")[0])
    if not (found := container.meanings.owners(Command, prefix)):
        # A plugin's class counts once it is loaded, and nothing asked for it yet.
        for each in container.names(Command):
            if each != label and prefix in (each, each.rpartition(" ")[0]):
                container.meanings.of(Annotated[Command, Label(each)])
        found = container.meanings.owners(Command, prefix)
    if len(found) != 1:
        has = f"those of {' and '.join(map(name_of, found))}" if found else "no class's"
        raise Miswired(
            f"{place_of(trait)} is a trait and is named {label!r}, and the commands of "
            f"{prefix!r} are {has}: it has to be one class's"
        )
    return found[0]


class _Made(registry.Classifier):
    """A command, whose factory needs the class when it is a method. So the class is
    built as anything else is, with what its constructor needs."""

    stands_for = False

    def __init__(
        self,
        made: Any,
        label: str,
        owner: type | None,
        attribute: str = "",
        trait: type | None = None,
        stands_in: bool = False,
    ) -> None:
        super().__init__(made, Annotated[Command, Label(label)], TRANSIENT)
        self.owner, self.attribute = owner, attribute

        def give(container: Any) -> Command:
            # By the name that it has there, which hooks and messages say.
            now = container.meanings.changes.trace(self).symbol
            name = label if stands_in else label_of(now) or label
            if trait is not None:  # a plugin adds it to a class of somebody else
                host = _owner(container, trait, label)

                async def lend() -> Any:
                    kit = kit_of(trait)
                    needs = await container._arguments(kit, ()) if kit else None
                    made_for = await container.resolve(host, (), host)
                    return lent(made_for, trait, needs)

                builds = [each for each in (host, kit_of(trait)) if each]
                call = trait.__call__  # type: ignore[operator]
                return Command(
                    call,
                    name,
                    container,
                    builds=builds,
                    bind=lend,
                    method=True,
                    doc=self.doc,
                )
            if owner is None:
                if not stands_in:
                    return Command(made, name, container, doc=self.doc)
                over = container.meanings.owners(Command, label)
                doc = _doc_of(over[0]) if len(over) == 1 else ""
                return Command(
                    made, name, container, stands_in=True, stands_for=over, doc=doc
                )

            async def bind() -> Any:
                thing = await container.resolve(owner, (), owner)
                function = getattr(thing, attribute)
                if (origin := getattr(function, TRAIT, None)) is not None:
                    function = getattr(trait_of(thing, origin), attribute)
                return function

            found = inspect.getattr_static(owner, attribute)
            return Command(
                getattr(owner, attribute),
                name,
                container,
                builds=[owner],
                bind=bind,
                method=not _is_method(found),
                doc=self.doc,
            )

        give.__annotations__ = {"container": registry.THE_CONTAINER}
        give.__kubed_builds__ = (owner,) if owner else ()  # type: ignore[attr-defined]
        # What the container asks a factory: where it is from, and for whom it asks.
        give.__kubed_home__ = made.__module__  # type: ignore[attr-defined]
        give.__module__ = made.__module__
        give.__qualname__ = f"{made.__qualname__}.{attribute}".rstrip(".")
        self.give = give

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self.give

    @property
    def doc(self) -> str:
        """What its docstring says: for a class that is called, the class's first."""
        if self.owner is None or self.attribute == "__call__":
            own = _doc_of(self.made)
            if own or not inspect.isclass(self.made):
                return own
        return _doc_of(getattr(self.owner or self.made, self.attribute or "__call__"))

    def is_made_of(self, made: Any) -> bool:
        if self.owner is None or self.attribute == "__call__":
            return self.made is made
        return getattr(self.owner, self.attribute, None) is made


def _doc_of(made: Any) -> str:
    """The docstring of ``made``, but for what Python or ``@dataclass`` wrote."""
    text = getattr(made, "__doc__", None) or ""
    of_ours = callable(made) and hasattr(made, "__qualname__")
    if not of_ours or text.startswith(f"{getattr(made, '__name__', '')}("):
        return ""
    return inspect.cleandoc(text)


def _thing(function: Any, label: str, thing: Any) -> registry.Classifier:
    """``thing`` as it is, under its type and ``label``."""

    def give() -> Any:
        return thing

    # What the container asks a factory: where it is from, and whether it is another.
    give.__module__, give.__qualname__ = function.__module__, function.__qualname__
    symbol = Annotated[type(thing), Label(label)]
    return _Thing(function, symbol, give)


class _Thing(registry.Classifier):
    def __init__(self, function: Any, symbol: Any, give: Any) -> None:
        super().__init__(function, symbol, TRANSIENT)
        self.give = give

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self.give


@overload
def command(made: T, /) -> T: ...
@overload
def command(*names: str) -> Callable[[T], T]: ...
def command(*given: Any) -> Any:
    """Makes a command that ``app.run(name)`` runs, out of a function or a class with
    ``__call__``. A method is one when its class has ``@commands``.

    Without a name it has its own, with hyphens, and a class its own in lower case. A
    name can have more than one word, ``ecs service``, and more names are other names
    for the same.

    One that needs ``Arguments`` keeps the rest of the line open: it can take a word,
    get the command of that name from the ``Container``, and call it.
    """

    def record(made: Any, names: tuple[str, ...]) -> Any:
        inner = made.__func__ if _is_method(made) else made
        if not hasattr(inner, "__qualname__"):
            raise TypeError(f"@command is for a function or a class, not {inner!r}")
        outer = inner.__qualname__.rpartition(".")[0]
        if outer.endswith("<locals>"):
            raise TypeError(
                f"{place_of(inner)} is defined inside a function, and @command is for "
                "what a module or a class defines"
            )
        names = names or (_plain(inner),)
        if outer and not inspect.isclass(inner):
            check_called_once(inner, "@command")
            setattr(inner, MARK, names)
        else:
            registry.CLASSIFIERS.extend(_commands(made, names))
        return made

    if given and all(isinstance(each, str) for each in given):
        return lambda made: record(made, given)
    if not given:
        return lambda made: record(made, ())
    return record(given[0], ())


def _plain(made: Any) -> str:
    name = name_of(made).rpartition(".")[2]
    return name.lower() if inspect.isclass(made) else name.replace("_", "-")


@overload
def commands(cls: type[C], /) -> type[C]: ...
@overload
def commands(*prefixes: str) -> Callable[[type[C]], type[C]]: ...
def commands(*given: Any) -> Any:
    """Makes a command of each method of a class that has ``@command``, its bases'
    methods too: ``service find`` for ``find`` of ``Service``. What the constructor
    takes from the command line is for all of them.

    ``@commands("")`` leaves the name of the class out.
    """

    def record(cls: type, prefixes: tuple[str, ...]) -> type:
        if not inspect.isclass(cls):
            raise TypeError(f"@commands is for a class, and not {place_of(cls)}")
        registry.CLASSIFIERS.extend(_methods(cls, prefixes or (_plain(cls),)))
        return cls

    if given and inspect.isclass(given[0]):
        return record(given[0], ())
    return lambda cls: record(cls, given)


def before(*commands: Any) -> Callable[[F], F]:
    """Has a function, or a method, called before a command runs: ``@before("serve")``,
    or by the function that is one, ``@before(serve)``. With none it is for every
    command.

    It is a hook on ``CommandStarting``, so its needs are filled. Nothing that the
    command needs is built yet, and when this fails, the command doesn't run.
    """
    return hooked(CommandStarting, _names_of(commands, "@before"), "@before")


def after(*commands: Any) -> Callable[[F], F]:
    """Has a function, or a method, called after a command ran, as ``before`` does. It
    is called when the command failed too: a parameter of the type ``CommandEnded`` has
    the ``error``."""
    return hooked(CommandEnded, _names_of(commands, "@after"), "@after")


def _names_of(commands: tuple[Any, ...], said: str) -> frozenset[str] | None:
    found: set[str] = set()
    for each in commands:
        if isinstance(each, str):
            found.add(each)
            continue
        there = [c for c in list(registry.CLASSIFIERS) if isinstance(c, _Made)]
        names = {label_of(c.given) or "" for c in there if c.is_made_of(each)}
        if not names:
            raise TypeError(
                f"{place_of(each)} is no command, so far: {said} takes the name of "
                "one, or what has @command above it"
            )
        found |= names
    return frozenset(found) or None


@overload
def worker(function: T, /) -> T: ...
@overload
def worker(*, every: float | Callable[..., Any] | None = ...) -> Callable[[T], T]: ...
def worker(function: Any = None, /, *, every: Any = None) -> Any:
    """Has a function called round after round for as long as the app serves, with its
    needs filled for each.

    ``every`` is the seconds from the start of one round to the next. When a setting
    says it, ``every`` is a function that needs the setting and returns it. Without it
    the function waits by itself for what it works on, and is cancelled when the app
    stops. With it, the round that has begun is finished first.
    """
    if every is not None and not callable(every) and not every > 0:
        raise ValueError(f"every is a number of seconds above 0, not {every!r}")

    def record(function: T) -> T:
        _check(function, "@worker")
        thing = Worker(function, name_of(function), every)
        label = f"{function.__module__}.{thing.name}"
        registry.CLASSIFIERS.append(_thing(function, label, thing))
        return function

    return record if function is None else record(function)


def _check(function: Any, decorator: str) -> None:
    check_called_once(function, decorator)
    if "." in getattr(function, "__qualname__", "."):
        raise TypeError(
            f"{place_of(function)} isn't a function of a module, and {decorator} is "
            "for one: what it works on is a parameter of it"
        )
