"""A validation error's ``loc`` as the path a person reads, stopping at a secret."""

from __future__ import annotations

from pydantic import BaseModel

from .annotations import _models_in
from .keys import _accepts
from .secrets import _sensitive_fields


def _path(loc: tuple[int | str, ...], model: type[BaseModel]) -> str:
    """Join a pydantic ``loc``: names with ``.``, indexes as ``[i]``, up to a secret.

    The walk keeps a set of model classes that only grows, starting with ``model``. A
    ``str`` part that is a first key of a field of any class in the set (``_accepts``)
    is written. If that field is sensitive the path ends after it, so no dict key or
    index below a secret prints, at any depth. Otherwise the model classes the field's
    annotation reaches,
    through ``Optional``, ``Annotated``, unions, lists, tuples, sets and dict values,
    join the set. Any other part, an index, a dict key or a union tag, is written and
    leaves the set as it is. A dict key that is also a field's name is taken for the
    field, and the set never shrinks, so a path may stop early but never late.
    """
    if not loc:
        return "the root section"
    path = ""
    at: tuple[type[BaseModel], ...] = (model,)
    for part in loc:
        if isinstance(part, int):
            path += f"[{part}]"
            continue
        if part.startswith("["):  # pydantic's "[key]", for a bad dict key
            path += part
        else:
            path += f".{part}" if path else part
        fields = [
            (cls, name)
            for cls in at
            for name, info in cls.model_fields.items()
            if part in _accepts(cls, name, info)
        ]
        if not fields:
            continue
        if any(name in _sensitive_fields(cls) for cls, name in fields):
            break
        reached = (
            inner
            for cls, name in fields
            for inner in _models_in(cls.model_fields[name].annotation)
            if issubclass(inner, BaseModel)
        )
        at = tuple(dict.fromkeys((*at, *reached)))
    return path
