"""Which class is built though nothing registers it (RULE-32).

One that only has parts that can be built too, for someone in its own package. Without
these limits a missing module's client would be built from its defaults, as a Redis on
``localhost``.
"""

from __future__ import annotations

import enum
import inspect
import sys
from typing import TYPE_CHECKING, Any

from ..registry.annotations import _parameters, file_of, is_kit, takes_the_rest
from ..registry.inputs import input_of
from ..registry.symbols import name_of, need_of, type_of

if TYPE_CHECKING:
    from .meanings import Meanings


def package_of(file: str) -> str:
    """The topmost package of ``file`` that is a regular one: ``kubed.hotline`` for
    ``kubed.hotline.hub``, since many distributions share the namespace ``kubed``."""
    parts = file.split(".")
    tops = (".".join(parts[:end]) for end in range(1, len(parts)))
    return next((top for top in tops if not _is_namespace(top)), file)


def _is_namespace(name: str) -> bool:
    module = sys.modules.get(name)
    return hasattr(module, "__path__") and getattr(module, "__file__", None) is None


def is_candidate(key: Any) -> bool:
    """Whether ``key`` is a class that somebody defined, so that there is a reason to
    give when it isn't built."""
    if not inspect.isclass(key) or key is inspect.Parameter.empty:
        return False
    return key.__module__ not in ("builtins", "typing")


def why_not(
    cls: Any, package: str, who: str, meanings: Meanings, seen: set[Any] | None = None
) -> str | None:
    """Why ``cls`` isn't built for someone in ``package``, and what its author can do.
    None when it is built. ``who`` says who asks. ``seen`` is what was found to be good
    on the way, or is being looked at."""
    seen = set() if seen is None else seen
    seen.add(cls)
    name = name_of(cls)
    register = f"Register {name} with @provide"
    if is_kit(cls):
        register = "Give it a default, or make it an input with Field(...)"
    if key := meanings.keys.of_type(cls):
        return f"{name} is a config key. Ask for it as {key}: Property[{name}]"
    if kind := _kind(cls):
        return f"{name} is {kind}. Register what gives it with @provide"
    if (symbol := meanings.registered_as(cls)) is not None:
        return f"{name} is registered as {name_of(symbol)}. Ask for that"
    if removed := meanings.changes.class_removed(cls):
        return meanings.changes.removed(removed[0])
    anyone = is_kit(cls) or meanings.has_commands(cls)  # whoever has the trait asks
    if meanings.home(cls.__module__) != package and not anyone:
        return f"{name} is in {meanings.home(cls.__module__)}, and {who}. {register}"
    try:
        parameters = _parameters(cls)
    except Exception as error:  # noqa: BLE001 - its author reads why
        return f"what {name} needs can't be read: {error}. {register}"
    if file_of(cls) in ("typing", "typing_extensions"):
        return None  # a protocol gives (*args, **kwargs) to a class with no __init__
    parameters = [p for p in parameters if input_of(p) is None]
    needs = [need_of(p.annotation) for p in parameters]
    # Without one need that it can't do without, a class whose values may all be left
    # out looks the same, such as the body of a request.
    is_part = (
        is_kit(cls)
        or len(parameters) < len(_parameters(cls))
        or any(
            not optional
            and (
                is_candidate(each) or (not _says_nothing(each) and meanings.knows(each))
            )
            for each, optional in needs
        )
    )
    for parameter, (wanted, optional) in zip(parameters, needs, strict=True):
        fills = meanings.has if optional else meanings.knows
        rest = takes_the_rest(parameter)
        if not rest and not _says_nothing(wanted) and fills(wanted):
            continue
        if optional and is_part and may_be_missing(wanted):
            continue  # as it is without the module that would fill it (RULE-24)
        if is_kit(cls) and parameter.default is not parameter.empty:
            continue  # for code alone, which a trait has none of
        required = not optional and parameter.default is parameter.empty
        if rest or not required or not is_candidate(wanted):
            return f"nothing fills {_written(parameter)!r} of {name}. {register}"
        if wanted in seen:  # for a loop too, which the build names step by step
            continue
        asks = meanings.home(file_of(cls))
        who = f"{name} of {asks} asks for it"
        if why := why_not(wanted, asks, who, meanings, seen):
            return why
    return None


def _says_nothing(wanted: Any) -> bool:
    """Whether ``wanted`` is a bare ``str`` or the like. That some text is registered
    doesn't make it the name of a card in a request."""
    return inspect.isclass(wanted) and wanted.__module__ == "builtins"


def may_be_missing(wanted: Any) -> bool:
    """Whether ``wanted`` is something that a module may fill, and not a value that was
    left out: a ``datetime`` is a class too."""
    wanted = type_of(wanted)
    if not is_candidate(wanted) or _kind(wanted) not in (
        None,
        "a protocol",
        "abstract",
    ):
        return False
    return wanted.__module__.partition(".")[0] not in sys.stdlib_module_names


def is_interface(wanted: Any) -> bool:
    """Whether something has to fill ``wanted``, so that no request can have one."""
    return may_be_missing(wanted) and _kind(wanted) is not None


def _kind(cls: Any) -> str | None:
    """What ``cls`` is, when that is nothing to build from its needs alone."""
    if getattr(cls, "_is_protocol", False):
        return "a protocol"
    if inspect.isabstract(cls):
        return "abstract"
    if isinstance(cls, enum.EnumMeta):
        return "an enum"
    if hasattr(cls, "__pydantic_validator__"):  # so that pydantic isn't imported here
        return "a pydantic model"
    if issubclass(cls, BaseException):
        return "an exception"
    if any(b.__module__ == "builtins" and b is not object for b in cls.__mro__):
        return "a plain value"  # as a str is, and a NamedTuple
    return None


def _written(parameter: inspect.Parameter) -> str:
    stars = {parameter.VAR_POSITIONAL: "*", parameter.VAR_KEYWORD: "**"}
    named = stars.get(parameter.kind, "") + parameter.name
    if parameter.annotation is parameter.empty:
        return named
    return f"{named}: {name_of(parameter.annotation)}"
