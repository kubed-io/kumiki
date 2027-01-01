"""Reads what a factory needs and what it gives from its annotations."""

from __future__ import annotations

import functools
import inspect
import sys
import types
import typing
from collections.abc import Mapping
from typing import Any

from ..settings.held import Setting
from .symbols import by_name, is_asked, is_host, name_of, type_of

TRAITS = "__kubed_traits__"  # on a class: those that it has


def _globals_of(factory: Any) -> dict[str, Any]:
    """The globals of the function the signature is read from.

    A class reads, as ``inspect.signature`` does, the first of ``__new__`` and
    ``__init__`` its MRO defines in Python; any other callable that is not a function
    reads its class's ``__call__``.
    """
    seen = set()
    while id(factory) not in seen:
        seen.add(id(factory))
        if isinstance(factory, functools.partial):
            factory = factory.func
        elif hasattr(factory, "__wrapped__"):
            factory = factory.__wrapped__
        else:
            break
    else:
        raise ValueError(f"wrapper loop when unwrapping {name_of(factory)}")
    if inspect.isclass(factory):
        for base in factory.__mro__:
            for method in ("__new__", "__init__"):
                found = base.__dict__.get(method)
                found = inspect.unwrap(getattr(found, "__func__", found))
                if hasattr(found, "__globals__"):
                    return found.__globals__
        return {}
    if not (inspect.isroutine(factory) or hasattr(factory, "__globals__")):
        factory = type(factory).__call__
    return getattr(factory, "__globals__", {})


def file_of(factory: Any) -> str:
    """The file that ``factory``'s signature is written in: whoever asks for what it
    names. A class that inherits its ``__init__`` asks from where that is written."""
    if home := getattr(factory, "__kubed_home__", None):  # one of the core's own
        return home
    written = _globals_of(factory).get("__name__")
    return written or getattr(factory, "__module__", None) or ""


class Kit:
    """What a trait needs beside its host, found for it before the host is built. Each
    trait has a class of its own under this, which asks from where the trait is."""

    trait: type

    def __init__(self, **needs: Any) -> None:
        self.needs = needs


def is_kit(key: Any) -> bool:
    return inspect.isclass(key) and issubclass(key, Kit)


def kit_of(trait: type) -> type[Kit] | None:
    """The kit of ``trait``, or None when it needs nothing but its host."""
    if "__kubed_kit__" not in vars(trait):
        needs = [p for p in _parameters(trait) if not is_host(p.annotation)]
        named = {
            "__module__": trait.__module__,
            "__qualname__": trait.__qualname__,
            "__signature__": inspect.Signature(
                [p.replace(kind=p.KEYWORD_ONLY) for p in needs if not takes_the_rest(p)]
            ),
            "__kubed_home__": file_of(trait),
            "trait": trait,
        }
        kit = type(trait.__name__, (Kit,), named) if needs else None
        trait.__kubed_kit__ = kit  # type: ignore[attr-defined]
    return vars(trait)["__kubed_kit__"]


def _kits(cls: type) -> list[inspect.Parameter]:
    """The kits of the traits of ``cls``, as parameters of it. So what a trait needs is
    found as what the class itself needs is."""
    found = dict.fromkeys(kit_of(each) for each in getattr(cls, TRAITS, ()))
    return [
        inspect.Parameter(
            f"{kit.__name__}_{number}", inspect.Parameter.KEYWORD_ONLY, annotation=kit
        )
        for number, kit in enumerate(found)
        if kit is not None
    ]


def signature_of(factory: Any) -> inspect.Signature:
    """A factory's signature, its annotations as far as they can be read by now."""
    options: dict[str, Any] = {}
    if sys.version_info >= (3, 14):
        # PEP 649 defers annotations; evaluating them whole would read the return,
        # which may name a type that is gone. FORWARDREF leaves an unresolved name as
        # a ForwardRef.
        import annotationlib

        options["annotation_format"] = annotationlib.Format.FORWARDREF
    return inspect.signature(factory, **options)


def _parameters(factory: Any) -> list[inspect.Parameter]:
    """A factory's parameters, string annotations evaluated; never its return. A class
    with traits has their needs too."""
    try:
        found = list(signature_of(factory).parameters.values())
    except ValueError:  # a builtin with no signature takes nothing from us
        return []
    namespace = _globals_of(factory)
    found = [
        _marked(
            p.replace(annotation=by_name(_evaluated(p.annotation, namespace), p.name))
        )
        for p in found
    ]
    return found + _kits(factory) if inspect.isclass(factory) else found


def _marked(parameter: inspect.Parameter) -> inspect.Parameter:
    """``number: int = Field(arg="number")`` as ``Annotated`` has it, which is the same
    to whoever writes it. What is in the place of the default is none."""
    extra = getattr(parameter.default, "json_schema_extra", None)
    if not isinstance(extra, Mapping) or extra.keys().isdisjoint(("arg", "env")):
        return parameter
    marked = typing.Annotated[parameter.annotation, parameter.default]
    return parameter.replace(annotation=marked, default=parameter.empty)


def takes_the_rest(parameter: inspect.Parameter) -> bool:
    """Whether it is ``*args`` or ``**kwargs``, which nothing of ours can fill."""
    return parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)


def _evaluated(annotation: Any, namespace: dict[str, Any]) -> Any:
    """``annotation`` with a string, or a 3.14 ``ForwardRef``, evaluated in
    ``namespace``; an unknown name is a ``NameError``."""
    if isinstance(annotation, typing.ForwardRef):
        annotation = annotation.__forward_arg__
    if isinstance(annotation, str):
        annotation = eval(annotation, namespace)
    if is_asked(annotation) and annotation is not Setting:  # Setting["Later"]
        annotation = _of_a_setting(annotation, namespace)
    if isinstance(annotation, type):  # as most are
        return annotation
    origin = typing.get_origin(annotation)
    if origin is dict:  # dict[str, "Redis"]
        name, *kind = typing.get_args(annotation)
        if kind and isinstance(kind[0], str | typing.ForwardRef):
            annotation = dict[name, _evaluated(kind[0], namespace)]
    elif origin in (typing.Union, types.UnionType):
        held = typing.get_args(annotation)
        if any(isinstance(each, typing.ForwardRef) for each in held):
            read = tuple(_evaluated(each, namespace) for each in held)
            # Optional["Redis"]. There is no other way for a tuple.
            annotation = typing.Union[read]  # noqa: UP007
    return annotation


def _of_a_setting(annotation: Any, namespace: dict[str, Any]) -> Any:
    args = typing.get_args(type_of(annotation))
    if not args or not isinstance(args[0], str | typing.ForwardRef):
        return annotation
    read = Setting[_evaluated(args[0], namespace)]
    marks = getattr(annotation, "__metadata__", ())
    return typing.Annotated[(read, *marks)] if marks else read


def annotated(cls: type) -> set[str]:
    """The names that ``cls`` itself annotates. None of the types is read."""
    if sys.version_info >= (3, 14):
        import annotationlib

        forward = annotationlib.Format.FORWARDREF
        return set(annotationlib.get_annotations(cls, format=forward))
    return set(vars(cls).get("__annotations__", {}))


def returned(function: Any) -> Any:
    """``function``'s return annotation, evaluated; never its parameters, which may name
    types that can't be read. ``None`` when it has none."""
    if sys.version_info >= (3, 14):
        import annotationlib

        found = annotationlib.get_annotations(
            function, format=annotationlib.Format.FORWARDREF
        )
    else:
        found = getattr(function, "__annotations__", {})

    def alone() -> None: ...

    # get_type_hints also reads a string inside, as in Iterator["Redis"].
    alone.__annotations__ = {"return": found.get("return")}
    hint = typing.get_type_hints(alone, _globals_of(function), include_extras=True)
    return None if hint["return"] is type(None) else hint["return"]
