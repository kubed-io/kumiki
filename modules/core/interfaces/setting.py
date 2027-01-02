"""``Setting``: one setting of an app with its value, as the container gives it."""

from __future__ import annotations

import json
from collections.abc import Container, Iterable, Iterator, Mapping, Sized
from typing import TYPE_CHECKING, Any, Generic, TypeVar

T = TypeVar("T", covariant=True)
V = TypeVar("V")

MASK = "**********"


class About:
    """What there is to say of a setting beside its value. This one is for what somebody
    made by hand, or what code set and nothing declares."""

    type: Any = None
    default: Any = None
    doc: str = ""
    sensitive: bool | None = None  # when it isn't told by the value
    hidden: frozenset[tuple[str, ...]] = frozenset()  # the paths in it that are secret

    async def again(self, setting: Setting[Any]) -> None:
        """Has it read anew."""

    async def check(self, setting: Setting[Any]) -> None:
        """Raises what is wrong with its value."""

    def schema(self) -> dict[str, Any]:
        return {}


_BY_HAND = About()


class Setting(Generic[T]):
    """One setting: its value, and what is known of it.

        def report(hosts: Setting[list[str]], debug: Setting[bool]):
            for host in hosts:
                print(f"{host}: {debug}")

    A parameter asks for it by its own name, or by another with
    ``Annotated[Setting[str], Label("region")]``. ``setting(...)`` declares one.

    It behaves like its value: in a loop, in ``len``, ``in`` and ``[...]``, when it is
    compared and when it is asked whether it is true. As a text it is its value too, and
    one with several parts is JSON. A secret is printed as ``**********``. An attribute
    of the value isn't one of the setting.

    ``value`` is the real thing, for whatever takes a ``str`` and no less. Python lets
    nobody change what ``is`` means, so ``maybe is None`` is never true, in silence:
    write ``maybe.value is None``, or ``not maybe``.

    A test makes one by hand: ``Setting("region", "north")``.
    """

    __slots__ = ("__weakref__", "_about", "_name", "_source", "_value")

    __kubed_called__ = "the setting"  # as messages say it, before the name
    __kubed_label__ = staticmethod(str)  # a parameter asks by its own name

    def __init__(
        self, name: str, value: T, source: str = "code", *, about: About | None = None
    ) -> None:
        self._name, self._value, self._source = name, value, source
        self._about = about or _BY_HAND

    @property
    def name(self) -> str:
        return self._name

    @property
    def value(self) -> T:
        return self._value

    @property
    def source(self) -> str:
        """What set it: an env var, a flag, a word of the line, the config file, code,
        or its default. For one with several parts it is all of those that set any."""
        return self._source

    @property
    def type(self) -> Any:
        given = self._about.type
        return type(self._value) if given is None else given

    @property
    def default(self) -> Any:
        """Its default, for a person to read. That of a secret is hidden. None is also
        for one that has none, or that has one for each part."""
        return self._about.default

    @property
    def doc(self) -> str:
        return self._about.doc

    @property
    def sensitive(self) -> bool:
        """Whether it is a secret, or has one in it."""
        from ..settings.walk import secrets_in

        known = self._about.sensitive
        return bool(secrets_in(self._value)) if known is None else known

    async def resolve(self) -> T:
        """Asks anew for each secret in it that was given as a reference, such as
        ``op://...``, and gives the value. A password may have changed, and whoever
        holds this has the new one from then on. Anything else stays as it was read,
        since somebody may have gone by it."""
        await self._about.again(self)
        return self._value

    async def validate(self) -> None:
        """Raises what is wrong with the value as it is now, when code has changed
        something in it. What the config gave was checked when it was read."""
        await self._about.check(self)

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of this setting. It reads nothing."""
        return self._about.schema()

    def __str__(self) -> str:
        from ..settings.walk import is_whole, told

        value = told(self._value, self._about.hidden)
        if is_whole(self._value):
            return str(value)
        return json.dumps(
            value, default=_plain, separators=(",", ":"), ensure_ascii=False
        )

    def __repr__(self) -> str:
        return f"Setting({self._name!r}, from {self._source})"  # never the value

    def __format__(self, spec: str) -> str:
        from ..settings.walk import is_whole, told

        value = told(self._value, self._about.hidden)
        whole = spec and is_whole(self._value)
        return format(value if whole else str(self), spec)

    def __iter__(self: Setting[Iterable[V]]) -> Iterator[V]:
        return iter(self._value)

    def __len__(self: Setting[Sized]) -> int:
        return len(self._value)

    def __contains__(self: Setting[Container[Any]], each: object) -> bool:
        return each in self._value

    def __getitem__(self, key: Any) -> Any:
        return self._value[key]  # type: ignore[index]

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        return bool(self._value == value_of(other))

    def __hash__(self) -> int:
        return hash(self._value)

    if not TYPE_CHECKING:

        def __getattr__(self, name: str) -> Any:
            if not name.startswith("_") and hasattr(self._value, name):
                raise AttributeError(
                    f"{self._name} is a Setting, and {name!r} is of its value: "
                    f"{self._name}.value.{name}",
                    name=name,
                    obj=self,
                )
            raise AttributeError(
                f"a Setting has no attribute {name!r}", name=name, obj=self
            )


def value_of(thing: Any) -> Any:
    """``thing``, or its value when it is a ``Setting``."""
    return thing._value if isinstance(thing, Setting) else thing


def hidden_in(thing: Any) -> frozenset[tuple[str, ...]]:
    """The paths in a ``Setting`` that are said to be secret."""
    return thing._about.hidden if isinstance(thing, Setting) else frozenset()


def _plain(value: Any) -> Any:
    """What ``json`` can't write, as pydantic does."""
    if isinstance(value, Mapping):
        return dict(value)
    from pydantic_core import to_jsonable_python

    return to_jsonable_python(value, fallback=str)
