"""The env vars and flags that items declare, and the checks of them."""

from __future__ import annotations

import re
import typing
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from ..errors.errors import _SectionError
from ..plain.names import _RESERVED
from .annotations import _models_in, _parts
from .items import _is_hooked, _is_top, _Item
from .secrets import _is_secret
from .section import Config

# The keywords ``Field`` writes that only mean something on the field itself.
_ITEM_KEYWORDS = ("env", "arg", "file", "sensitive", "references")
_PLACES = ("env", "arg", "file")  # where a value can come from


def _check_item_keywords(
    cls: type[BaseModel], name: str, path: str, any_secret: bool = False
) -> None:
    """Refuse item keywords that would silently do nothing, or a false ``sensitive``,
    unless ``any_secret`` says that whoever reads it goes by that and not by the type.

    A name on a field whose alias isn't a ``str`` is refused too: the name's value is
    written under one key, and such a field takes its value under others.
    """
    info = cls.model_fields[name]
    alias = info.validation_alias
    named = [
        k
        for k in ("env", "arg")
        if isinstance(info.json_schema_extra, dict) and k in info.json_schema_extra
    ]
    if named and not (alias is None or isinstance(alias, str)):
        written = " and ".join(f"{k}=" for k in named)
        raise _SectionError(
            f"{path}: a named item takes a plain string alias or none, not an "
            f"{type(alias).__name__}: drop its {written} or its validation_alias"
        )
    for part in _parts(info.annotation):
        if isinstance(part, FieldInfo) and isinstance(part.json_schema_extra, dict):
            given = [k for k in _ITEM_KEYWORDS if k in part.json_schema_extra]
            if given:
                written = " and ".join(f"{k}=" for k in given)
                raise _SectionError(
                    f"{path}: {written} in a Field inside the annotation is never "
                    "read: put Field(...) on the field itself"
                )
    extra = info.json_schema_extra
    if (
        isinstance(extra, dict)
        and extra.get("sensitive")
        and not any_secret
        and not any(_is_secret(part) for part in _parts(info.annotation))
    ):
        raise _SectionError(
            f"{path}: sensitive=True needs a secret type: use SecretStr, "
            "SecretBytes or Secret[T]"
        )
    _check_inherited_names(cls, name, path)


def _names_of(info: FieldInfo) -> dict[str, Any]:
    """The ``env``, ``arg`` and ``file`` a field was given, by keyword."""
    extra = info.json_schema_extra
    if not isinstance(extra, dict):
        return {}
    return {k: extra[k] for k in _PLACES if k in extra}


def _check_inherited_names(cls: type[BaseModel], name: str, path: str) -> None:
    """Refuse a field that drops an ``env``, ``arg`` or ``file`` a model base's gave it.

    Pydantic drops a parent field's metadata when a subclass redefines the field, so
    a bare redefinition would lose the names that set it, at any depth of the chain.
    Each keyword is compared on its own, with the nearest model base whose field of
    the same name has that keyword. The error lists every keyword dropped and names
    the nearest base that has any of them. Restating either under another name is
    allowed.
    """
    kept = _names_of(cls.model_fields[name])
    dropped: dict[str, Any] = {}
    nearest: type[BaseModel] | None = None
    for base in cls.__mro__[1:]:
        if not (isinstance(base, type) and issubclass(base, BaseModel)):
            continue
        field = base.model_fields.get(name)
        given = {} if field is None else _names_of(field)
        for kind in _PLACES:
            if kind in kept or kind in dropped or kind not in given:
                continue
            dropped[kind] = given[kind]
            nearest = nearest or base
    if nearest is None:
        return
    # In the keyword order, whichever base each one came from.
    dropped = {k: dropped[k] for k in _PLACES if k in dropped}
    written = " and ".join(f"{k}={v!r}" for k, v in dropped.items())
    restated = ", ".join(f"{k}={v!r}" for k, v in dropped.items())
    them = "them" if len(dropped) > 1 else "it"
    raise _SectionError(
        f"{path}: redefines {nearest.__qualname__}.{name} without its "
        f"{written}: restate Field(..., {restated}) to keep {them}"
    )


# A flag is ``--`` and a name that doesn't start with ``-``, with no space or ``=``.
_FLAG = re.compile(r"--[^-\s=][^\s=]*")
_NAME_KIND = {"env": "env var", "arg": "flag", "word": "word"}


def _check_names(
    items: Iterable[_Item],
    hooked: AbstractSet[str],
    builtins: Sequence[str],
    top: type[Config],
    reserved: Mapping[str, str] = _RESERVED,
) -> None:
    """Refuse a malformed name, one of quick-mcp's own, or one declared twice.

    The items under a hooked key are skipped, as their names are never read, but
    for one check: the config's own items' names, composed first, are taken whatever
    is hooked, so a hooked item declaring one is still refused. A name declared twice
    where one side is under a built-in's key says to hook that built-in, which takes
    its names out of the check. Where one side is the config's own item, which no
    hook supplies, it says to drop the other's name instead. ``reserved`` is the names
    that are refused whoever declares them.
    """
    declared: dict[tuple[str, Any], _Item] = {}
    for item in items:
        skipped = _is_hooked(item, hooked)
        if not item.leaf and (off := sorted(item.off & {"env", "arg"})):
            raise _SectionError(
                f"{item.path}: {' and '.join(f'{k}=False' for k in off)} is for one "
                "value, and each field of this one has its own"
            )
        for kind, name in (("env", item.env), ("arg", item.arg), ("word", item.word)):
            if name is None:
                continue
            if skipped:
                taken = declared.get((kind, name)) if isinstance(name, str) else None
                if taken is not None and _is_top(taken, top):
                    _refuse_clash(kind, name, taken, item, builtins, top)
                continue
            if kind == "arg" and not (isinstance(name, str) and _FLAG.fullmatch(name)):
                raise _SectionError(
                    f"{item.path}: arg={name!r} isn't a flag: a flag starts with '--', "
                    "then a name with no space or '='. The first word is arg=1"
                )
            if kind == "env" and not (
                isinstance(name, str) and name and "=" not in name and "\0" not in name
            ):
                raise _SectionError(
                    f"{item.path}: env={name!r} isn't an env var name: it must be a "
                    "non-empty str with no '=' or NUL character"
                )
            if name == reserved.get(kind):
                raise ValueError(
                    f"{item.path}: the {_NAME_KIND[kind]} {name} is quick-mcp's own: "
                    "it reads it for the config file"
                )
            first = declared.setdefault((kind, name), item)
            if first.path != item.path:
                _refuse_clash(kind, name, first, item, builtins, top)


def _refuse_clash(
    kind: str,
    name: Any,
    first: _Item,
    item: _Item,
    builtins: Sequence[str],
    top: type[Config],
) -> typing.NoReturn:
    """Raise for a name declared by both items, with a hint at how to settle it."""
    own = next((i for i in (first, item) if _is_top(i, top)), None)
    built_in = next((i.loc[0] for i in (first, item) if i.loc[0] in builtins), None)
    if own is not None:
        other = item if own is first else first
        hint = (
            f"; the top-level item {own.path} takes no hook: drop "
            f"{other.path}'s {kind}={name!r}"
        )
    elif built_in is None:
        hint = ""
    else:
        hint = f"; to keep your own, hook the built-in: hooks={{{built_in!r}: ...}}"
    raise ValueError(
        f"The {_NAME_KIND[kind]} {name!r} is declared by both {first.path} "
        f"and {item.path}{hint}"
    )


def _check_held(held_in: dict[type, str], direct: set[type]) -> None:
    """Refuse a name on a field of a model reached only through a container or union.

    Such a field has no one path a value could be set at. A model also reached as a
    model-typed field keeps its names, which set it there. The models below a held
    model, at any depth, are held too.
    """
    queue = list(held_in)
    while queue:
        cls = queue.pop(0)
        for info in cls.model_fields.values():
            for model in _models_in(info.annotation):
                if issubclass(model, BaseModel) and model not in held_in:
                    held_in[model] = held_in[cls]
                    queue.append(model)
    for cls, path in held_in.items():
        if cls in direct:
            continue
        for name, info in cls.model_fields.items():
            extra = info.json_schema_extra
            if not isinstance(extra, dict):
                continue
            for kind in ("env", "arg"):
                if kind in extra:
                    raise _SectionError(
                        f"{path}: {cls.__qualname__}.{name} can't be set by name, as "
                        f"{cls.__qualname__} is reached only through a list, dict, "
                        f"tuple or union: drop its {kind}={extra[kind]!r}"
                    )
