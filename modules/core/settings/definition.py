"""``setting``: what declares one, in each of its forms, and the definition it gives.

A definition is one for all apps of a process, and holds no value. An app's container
has the ``Setting`` with the value (``held.py``).
"""

from __future__ import annotations

import inspect
import keyword
import re
import sys
from collections.abc import Callable, Mapping
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    NewType,
    Protocol,
    TypedDict,
    TypeVar,
    overload,
)

from ..errors import Missing
from ..waiting import never_awaited
from .names import _default_arg, _default_env, _why_taken

if TYPE_CHECKING:
    from typing_extensions import TypeForm, Unpack

T = TypeVar("T")
C = TypeVar("C")

UNSAID: Any = object()


class How(TypedDict, total=False):
    """What can be said of a setting beside its type and its default."""

    doc: str
    env: str | Literal[False]
    arg: str | int | Literal[False]
    file: bool
    read: Callable[[str], Any]
    sensitive: bool
    references: bool | Literal["optional"]
    ge: float
    gt: float
    le: float
    lt: float
    multiple_of: float
    min_length: int
    max_length: int
    pattern: str


LIMITS = ("ge", "gt", "le", "lt", "multiple_of", "min_length", "max_length", "pattern")
_OF_A_CLASS = frozenset({"doc", "file"})  # all else is for one value


class NotSet(Missing, AttributeError):
    """A setting that somebody made by hand has no value, and no default either."""


class Definition(NewType):
    """What ``setting(...)`` gives: the name of one setting, and a type.

    As a type it is that of the value, as with any ``NewType``. So a parameter
    ``region: REGION`` is given the value, and whatever else reads the annotation finds
    a ``str``. In the body of a class it is a setting of that class: there a name is the
    definition, and in an object of the class it is the value.
    """

    def __init__(self, name: str, kind: Any, how: Mapping[str, Any], caller: Any):
        # Not by NewType's own, as the type can be one that isn't there yet.
        self.__name__ = self.__qualname__ = self.name = name
        self.__module__ = caller.f_globals.get("__name__", "")
        self.kind, self.how = kind, dict(how)
        self.owner: type | None = None
        self.place = f"{caller.f_code.co_filename}:{caller.f_lineno}"
        self._waits: Callable[[Any], Any] | None = None  # for what it is a decorator of
        self.declared: Any = None  # as the config has it, when it is a part of that

    @property
    def __supertype__(self) -> Any:  # type: ignore[override]
        from .fields import said_by, said_of

        if self.owner is not None:
            return said_by(self.owner)[self.name].type
        return said_of(self).type

    def __repr__(self) -> str:
        return f"setting({self._called()!r})"

    def _called(self) -> str:
        owner = f"{self.owner.__qualname__}." if self.owner else ""
        return f"{owner}{self.name}" or "this"

    def __call__(self, made: Any) -> Any:
        """Takes what it is a decorator of. Otherwise it gives back what it is given, as
        a ``NewType`` does."""
        if self._waits is None or not callable(made):
            return made
        waits, self._waits = self._waits, None
        return waits(made)

    # -- in a class --------------------------------------------------------------------

    def __set_name__(self, owner: type, name: str) -> None:
        if self.owner is not None and self.owner is not owner:
            raise TypeError(f"{self!r} is a setting of another class already")
        check_name(name)
        self.owner = owner
        self.__name__ = self.__qualname__ = self.name = name

    def __get__(self, thing: Any, owner: type | None = None) -> Any:
        if thing is None:
            return self
        try:
            return thing.__dict__[self.name]
        except KeyError:
            from .fields import by_hand

            value = by_hand(type(thing), self.name)
            return thing.__dict__.setdefault(self.name, value)

    def __set__(self, thing: Any, value: Any) -> None:
        # A dataclass hands on what it took for the default. That is as good as none.
        if value is not self:
            thing.__dict__[self.name] = value


class Named(Protocol):
    """``setting("server")``, for the class or the function that is under it."""

    @overload
    def __call__(self, made: type[C], /) -> type[C]: ...
    @overload
    def __call__(self, made: Callable[[], T], /) -> type[T]: ...


@overload
def setting(name: type[C], /) -> type[C]: ...
@overload
def setting(name: Callable[[], T], /) -> type[T]: ...
@overload
def setting(name: str, /, *, default: T, **how: Unpack[How]) -> type[T]: ...
@overload
def setting(name: str, /, *, make: Callable[[], T], **how: Unpack[How]) -> type[T]: ...
@overload
def setting(
    name: str, type: TypeForm[T], /, *, default: T = ..., **how: Unpack[How]
) -> type[T]: ...
@overload
def setting(
    name: str, type: TypeForm[T], /, *, make: Callable[[], T], **how: Unpack[How]
) -> type[T]: ...
@overload
def setting(name: str, /, **how: Unpack[How]) -> Named: ...
@overload
def setting(*, default: T, **how: Unpack[How]) -> T: ...
@overload
def setting(*, make: Callable[[], T], **how: Unpack[How]) -> T: ...
@overload
def setting(**how: Unpack[How]) -> Any: ...
def setting(
    name: Any = None,
    type: Any = UNSAID,
    /,
    *,
    default: Any = UNSAID,
    make: Any = UNSAID,
    **how: Any,
) -> Any:
    """Declares a setting: what the config file, an env var or a flag can tell an app.

        REGION = setting("region", default="north")    # region, REGION, --region

        @setting
        def workers() -> int:                          # what it is when nobody says
            return os.cpu_count() or 1

        @setting("server")
        class Server:                                  # SERVER_PORT, --server-port
            port: int = setting(default=8080, ge=1)
            tls: Tls = setting()                       # another class with @setting

            @property
            def url(self) -> str: ...

    Nothing is read here. Whatever needs one says so: ``server: Server`` is given the
    object, ``region: REGION`` the plain value, and ``region: Setting[str]`` the
    ``Setting``, which knows what set it. A ``setting`` at the top of a file has a name,
    and is a part of the config. In a class it has none, and is a part of that class. A
    class without a name is for use in others.

    The type is that of the annotation, or of the default. ``setting("token", str)``
    has no default, so it has to be given. ``make`` is a function that makes one.

    - ``doc`` is what ``--help`` and the schema say. ``env`` and ``arg`` state other
      names, and ``arg="-f --file"`` has a short one too. ``arg=1`` is the first word
      that the app is started with, and ``False`` there or for ``file`` says that it
      can't be set that way. With all three, code does.
    - ``read`` is called with a text from any of them and gives the value: a function of
      your own, or ``file``, for what is in a file. ``ge``, ``gt``, ``le``, ``lt``,
      ``multiple_of``, ``min_length``, ``max_length`` and ``pattern`` are limits.
    - A class checks several of its settings in its constructor, where they are there
      already, and has other things injected there. A ``ValueError`` is all it takes.
    - ``sensitive`` is for a secret of any type. It is never printed by what prints a
      ``Setting``, nor quoted in an error, and the log masks it. In a class the value is
      still the plain ``str``, which prints itself when somebody prints that. One of the
      type ``SecretStr`` is sensitive by itself, and guarded there too.
    - ``references`` says whether ``env://...`` and the like stand for what is there. By
      default they do in a secret, and nowhere else.

    An app says one thing of a module's setting again by its path, and the rest stays:
    ``setting("server.port", default=9000)``. So does a class that extends another.

    In a function it declares nothing by itself. ``config.register(setting(...))`` has
    it for that app alone.
    """
    caller = sys._getframe(1)
    how = {
        **how,
        **{k: v for k, v in (("default", default), ("make", make)) if v is not UNSAID},
    }
    check_how(name if isinstance(name, str) else "a setting", how)
    from .declared import declare_class, declare_function, declare_line

    if inspect.isclass(name):
        only_of_a_class(name, how, frozenset())
        return declare_class(name, None, how, caller)
    if callable(name) and not isinstance(name, Definition):
        return declare_function(name, None, how, caller)
    if name is None:
        made = Definition("", type, how, caller)
        if "default" not in how and "make" not in how:
            made._waits = lambda it: decorated(it, None, how, caller)
        return made
    if not isinstance(name, str):
        raise TypeError(f"setting takes a name, a class or a function, not {name!r}")
    return declare_line(name, type, how, caller)


def decorated(made: Any, name: str | None, how: dict[str, Any], caller: Any) -> Any:
    from .declared import declare_class, declare_function

    if inspect.isclass(made):
        only_of_a_class(made, how, _OF_A_CLASS if name else frozenset())
        return declare_class(made, name, how, caller)
    return declare_function(made, name, how, caller)


def only_of_a_class(
    made: type, how: Mapping[str, Any], good: frozenset[str] = _OF_A_CLASS
) -> None:
    """An error for what is said of a class and makes sense of one value alone."""
    if wrong := sorted(how.keys() - good):
        raise TypeError(
            f"{', '.join(f'{each}=' for each in wrong)} is for one value, and each "
            f"setting in {made.__qualname__} has its own"
        )


_FLAG = re.compile(r"(?:(-[^-\s=\d]) )?(--[^-\s=][^\s=]*)")


def flags_of(arg: str) -> tuple[str | None, str]:
    """The two ways to write the flag in ``arg``: with one letter, if it has that, and
    with its name."""
    found = _FLAG.fullmatch(arg)
    assert found is not None
    return found[1], found[2]


def check_how(whose: str, how: Mapping[str, Any]) -> None:
    """Says at once what is wrong with what was said of a setting."""
    known = {*How.__annotations__, "default", "make"}
    if unknown := sorted(how.keys() - known):
        raise TypeError(
            f"{whose}: setting takes no {', '.join(f'{e}=' for e in unknown)}. It has "
            f"{', '.join(f'{each}=' for each in sorted(known))}"
        )
    if "default" in how and "make" in how:
        raise TypeError(f"{whose}: it has default= and make=, and can only have one")
    env, arg = how.get("env"), how.get("arg")
    if not (env is None or env is False or _is_env(env)):
        raise TypeError(f"{whose}: env={env!r} is no name of an env var")
    if not (arg is None or arg is False):
        number = type(arg) is int and arg > 0
        if not number and not (isinstance(arg, str) and _FLAG.fullmatch(arg)):
            raise TypeError(
                f"{whose}: arg={arg!r} is neither a flag, such as '--host' or "
                "'-H --host', nor the number of a word, where the first is 1"
            )
        if not number and {*flags_of(str(arg))} & {"-h", "--help", "--version"}:
            raise ValueError(
                f"{whose}: the flag {arg} is the app's own: state another with arg="
            )
    for name in ("file", "sensitive"):
        if not isinstance(how.get(name, True), bool):
            raise TypeError(f"{whose}: {name}= is True or False, not {how[name]!r}")
    if how.get("references") not in (None, True, False, "optional"):
        raise TypeError(f'{whose}: references= is True, False or "optional"')
    for name in ("read", "make"):
        if name in how and not callable(how[name]):
            raise TypeError(f"{whose}: {name}= is a function, not {how[name]!r}")
        never_awaited(how.get(name), f"{whose}: {name}=")


def _is_env(name: Any) -> bool:
    return isinstance(name, str) and bool(name.strip()) and not {"=", "\0"} & {*name}


def check_name(name: str) -> None:
    """Says at once when a setting can't be called ``name``."""
    if not name.isidentifier() or keyword.iskeyword(name) or name.startswith("_"):
        raise ValueError(
            f"{name!r} can't be a setting's name: it has to be one word, as a variable "
            "has, that doesn't begin with _"
        )


def check_defaults(path: tuple[str, ...], how: Mapping[str, Any]) -> None:
    """Says when the env var or the flag that one value has by default isn't free."""
    its = {"env": _default_env(path), "arg": _default_arg(path)}
    for kind, name in its.items():
        if how.get(kind) is None and (why := _why_taken(kind, name)):
            raise TypeError(f"{'.'.join(path)}: {why}")
    if how.get("arg") is None and its["arg"] in ("--help", "--version"):
        raise ValueError(
            f"{'.'.join(path)}: the flag {its['arg']} is the app's own: state another "
            "with arg="
        )


def at_the_top(caller: Any, said: str) -> bool:
    """Whether what is called there is for every app. In a function it is for whoever
    registers it, or it would stay for every app in the process, each time that runs."""
    where = caller.f_code.co_name
    if where == "<module>":
        return True
    if "__qualname__" in caller.f_locals and "__module__" in caller.f_locals:
        raise TypeError(
            f"{said} is in the class {where}, where a setting has the name that it is "
            "given there: setting(default=...)"
        )
    return False
