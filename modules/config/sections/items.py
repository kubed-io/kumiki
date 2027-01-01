"""The items of a config: each field reached from the top, by its path."""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import Literal, NamedTuple

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from .annotations import _model_typed, _models_in, _reader_of, _takes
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
    ``env_by_default`` says nobody stated ``env``: it follows from the place. ``word``
    is the number of the word on the line that sets it, and ``off`` has those of
    ``env``, ``arg`` and ``file`` that it was said not to have.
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
    word: int | None = None
    off: frozenset[str] = frozenset()


def _walk_items(
    cls: type[BaseModel],
    loc: tuple[str, ...],
    attrs: tuple[str, ...],
    on_path: frozenset[type],
    items: list[_Item],
    direct: set[type],
    held_in: dict[type, str],
    above: frozenset[str] = frozenset(),
) -> None:
    """Add an item for each of ``cls``'s fields, descending into model-typed ones.

    ``direct`` collects the models descended into. ``held_in`` collects, for each model
    a leaf's annotation reaches, the path of the first leaf that holds it. ``above`` has
    ``file`` when the config file can't set the model that the fields are in.
    """
    for name, info in cls.model_fields.items():
        here = (*loc, _key(cls, name, info))
        names = (*attrs, name)
        path = ".".join(here)
        inner = _model_typed(info.annotation)
        leaf = inner is None or inner in on_path or _reader_of(info) is not None
        extra = info.json_schema_extra
        if not isinstance(extra, dict):
            extra = {}
        off = above.union(k for k in ("env", "arg", "file") if extra.get(k) is False)
        env, arg = (None if k in off else extra.get(k) for k in ("env", "arg"))
        word = arg if type(arg) is int else None
        items.append(
            _Item(
                loc=here,
                attrs=names,
                path=path,
                leaf=leaf,
                env=env,
                arg=arg if word is None else None,
                sensitive=name in _sensitive_fields(cls)
                or (leaf and _holds_secret(info.annotation)),
                takes=_takes(info),
                references=extra.get("references"),
                info=info,
                word=word,
                off=off,
            )
        )
        if inner is not None and not leaf:
            direct.add(inner)
            path_to, file = on_path | {inner}, off & {"file"}
            _walk_items(inner, here, names, path_to, items, direct, held_in, file)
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
