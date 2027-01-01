"""Composing the sections into one config model."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, NamedTuple

from pydantic import BaseModel, create_model
from pydantic import Field as _PydanticField

from ..errors.errors import _SectionError
from ..sections.builtins import _builtin_keys
from ..sections.items import _Item, _walk_items
from ..sections.names import _check_held, _check_names
from ..sections.section import _STAMP, Config, _Top
from .strict import _check_strict


class _Composition(NamedTuple):
    """What ``_compose`` returns: the model, who holds and lost each key, its items."""

    model: type[Config]
    held: dict[str | None, type[BaseModel]]
    replaced: dict[str | None, tuple[type[BaseModel], ...]]
    items: tuple[_Item, ...]


def _where(key: str | None) -> str:
    return "the root section" if key is None else f"the section {key!r}"


def _register(
    cls: Any,
    held: dict[str | None, type[BaseModel]],
    replaced: dict[str | None, list[type[BaseModel]]],
) -> None:
    if not isinstance(cls, type):
        raise _SectionError(
            f"Sections are classes, got an instance of {type(cls).__qualname__}: "
            "values for the config go in config="
        )
    if _STAMP not in vars(cls):
        raise _SectionError(
            f"{cls.__qualname__} has no @config of its own: add @config(...) to it"
        )
    key = vars(cls)[_STAMP]
    holder = held.get(key)
    if holder is None:
        held[key] = cls
    elif cls is holder or cls in replaced.get(key, ()):
        return
    elif issubclass(cls, holder):
        replaced.setdefault(key, []).append(holder)
        held[key] = cls
    elif issubclass(holder, cls):
        replaced.setdefault(key, []).append(cls)
    else:
        raise ValueError(
            f"{_where(key)} is claimed by both {holder.__qualname__} and "
            f"{cls.__qualname__}; one must subclass the other"
        )


def _items(
    model: type[BaseModel],
    root: type[BaseModel] | None,
    hooked: AbstractSet[str],
    builtins: Sequence[str],
    top: type[Config],
) -> tuple[_Item, ...]:
    """The composed model's items, depth first in declaration order, checked.

    The names of the items under a hooked key aren't checked, as they aren't read.
    """
    items: list[_Item] = []
    direct: set[type] = {model} if root is None else {model, root}
    held_in: dict[type, str] = {}
    _walk_items(model, (), (), frozenset({model}), items, direct, held_in)
    if word := next((item for item in items if item.word is not None), None):
        raise _SectionError(
            f"{word.path}: arg={word.word} is a word of the line, which only a key "
            "that is read by itself can have"
        )
    _check_names(items, hooked, builtins, top)
    _check_held(held_in, direct)
    return tuple(items)


_NOT_ITERABLE = "sections= takes an iterable of section classes, such as a list"


def _compose(
    sources: Iterable[Iterable[type[BaseModel]]],
    *,
    hooked: frozenset[str] = frozenset(),
    builtins: Sequence[type[BaseModel]] = (),
    top: type[Config] = _Top,
) -> _Composition:
    """Register the sections of every source and compose them into one config model.

    The ``builtins`` come first, then each source in order. The most derived class
    wins a key. Every field reached through model fields is recorded as an item, and the
    names items declare are checked here, so ``config_schema`` refuses what a server
    refuses. The names under a ``hooked`` key aren't checked, as a hook supplies that
    section and they are never read. ``top`` is the frozen class the model is built on,
    and its fields are the config's own items.
    """
    held: dict[str | None, type[BaseModel]] = {}
    replaced: dict[str | None, list[type[BaseModel]]] = {}
    if not isinstance(sources, Iterable):
        raise TypeError(_NOT_ITERABLE)
    for source in (builtins, *sources):
        if isinstance(source, BaseModel):
            raise TypeError(
                f"sections= takes classes, got an instance of "
                f"{type(source).__qualname__}: values for the config go in config="
            )
        if isinstance(source, type):
            raise TypeError(
                "sections= takes classes in a sequence: write "
                f"sections=({source.__qualname__},)"
            )
        if not isinstance(source, Iterable):
            raise TypeError(_NOT_ITERABLE)
        for cls in source:
            _register(cls, held, replaced)

    seen: set[type] = set()
    for key, cls in held.items():
        _check_strict(cls, "the root section" if key is None else key, seen)

    root = held.get(None)
    for name in top.model_fields:
        if root is not None and name in root.model_fields:
            raise ValueError(
                f"The key {name!r} is a field of the root section "
                f"{root.__qualname__}, and the config's own item {name}"
            )
        if root is not None and hasattr(root, name):
            raise ValueError(
                f"The key {name!r} is an attribute of the root section "
                f"{root.__qualname__}, and the config's own item {name}"
            )
        if name in held:
            raise ValueError(
                f"The key {name!r} is the config's own item {name}, and the key of "
                f"{held[name].__qualname__}"
            )
    fields: dict[str, Any] = {}
    for key, cls in held.items():
        if key is None:
            continue
        if root is not None and key in root.model_fields:
            raise ValueError(
                f"The key {key!r} is a field of the root section "
                f"{root.__qualname__}, and the key of {cls.__qualname__}"
            )
        if root is not None and hasattr(root, key):
            raise ValueError(
                f"The key {key!r} is an attribute of the root section "
                f"{root.__qualname__}, and the key of {cls.__qualname__}"
            )
        if all(not f.is_required() for f in cls.model_fields.values()):
            # Validate ``{}`` rather than call ``cls()``, so a failing default is
            # reported under the key.
            fields[key] = (
                cls,
                _PydanticField(default_factory=dict, validate_default=True),
            )
        else:
            fields[key] = (cls, ...)

    bases = (root, top) if root is not None else (top,)
    model = create_model("Config", __base__=bases, __module__=__name__, **fields)
    return _Composition(
        model,
        held,
        {key: tuple(losers) for key, losers in replaced.items()},
        _items(model, root, hooked, _builtin_keys(builtins), top),
    )
