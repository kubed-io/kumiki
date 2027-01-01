"""The items of a config: each field reached from the top, by its path."""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import Literal, NamedTuple

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from .annotations import _model_typed, _models_in, _takes
from .keys import _key
from .secrets import _holds_secret, _sensitive_fields
from .section import Config


class _Item(NamedTuple):
    """One field of the composed config, reached from the top through model fields.

    ``loc`` is the keys its value is validated under, ``attrs`` the attribute names
    that read it back from the loaded config, and ``path`` the dotted ``loc``. A
    ``leaf`` is a field the walk doesn't descend into. ``env`` and ``arg`` are the names
    that set it, as written, ``sensitive`` says a secret type is in its annotation or,
    on a leaf, a model with a secret field at any depth, and ``takes`` says how a raw
    value from an env var or a flag decodes. ``references`` is the field's setting as
    given (CFG-7). ``info`` is the field itself, for its default and its description.
    ``env_by_default`` says nobody stated ``env``: it follows from the place.
    """

    loc: tuple[str, ...]
    attrs: tuple[str, ...]
    path: str
    leaf: bool
    env: str | None
    arg: str | None
    sensitive: bool
    takes: Literal["string", "array", "object"]
    references: bool | Literal["optional"] | None
    info: FieldInfo
    env_by_default: bool = False


def _walk_items(
    cls: type[BaseModel],
    loc: tuple[str, ...],
    attrs: tuple[str, ...],
    on_path: frozenset[type],
    items: list[_Item],
    direct: set[type],
    held_in: dict[type, str],
) -> None:
    """Add an item for each of ``cls``'s fields, descending into model-typed ones.

    ``direct`` collects the models descended into. ``held_in`` collects, for each model
    a leaf's annotation reaches, the path of the first leaf that holds it.
    """
    for name, info in cls.model_fields.items():
        here = (*loc, _key(cls, name, info))
        names = (*attrs, name)
        path = ".".join(here)
        inner = _model_typed(info.annotation)
        leaf = inner is None or inner in on_path
        extra = info.json_schema_extra
        if not isinstance(extra, dict):
            extra = {}
        items.append(
            _Item(
                loc=here,
                attrs=names,
                path=path,
                leaf=leaf,
                env=extra.get("env"),
                arg=extra.get("arg"),
                sensitive=name in _sensitive_fields(cls)
                or (leaf and _holds_secret(info.annotation)),
                takes=_takes(info),
                references=extra.get("references"),
                info=info,
            )
        )
        if inner is not None and not leaf:
            direct.add(inner)
            _walk_items(inner, here, names, on_path | {inner}, items, direct, held_in)
        else:
            for model in _models_in(info.annotation):
                if issubclass(model, BaseModel):
                    held_in.setdefault(model, path)


def _is_hooked(item: _Item, hooked: AbstractSet[str]) -> bool:
    """Whether an item sits under a hooked key, so no name of it is read."""
    return item.loc[0] in hooked


def _is_top(item: _Item, top: type[Config]) -> bool:
    """Whether an item is one of the config's own, a field of ``top``."""
    return len(item.loc) == 1 and item.loc[0] in top.model_fields
