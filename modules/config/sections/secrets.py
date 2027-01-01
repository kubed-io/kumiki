"""Which fields are sensitive: a secret type is in the annotation, at any depth, or the
field says so."""

from __future__ import annotations

import typing
import weakref

from pydantic import BaseModel, Secret, SecretBytes, SecretStr
from pydantic.fields import FieldInfo

from .annotations import _models_in, _parts


def _is_secret(annotation: object) -> bool:
    """Whether an annotation is a secret type, which pydantic masks wherever it prints.

    That is ``SecretStr``, ``SecretBytes``, ``Secret[T]``, or a subclass of any of them.
    """
    origin = typing.get_origin(annotation) or annotation
    return isinstance(origin, type) and issubclass(
        origin, (SecretStr, SecretBytes, Secret)
    )


def _says_so(info: FieldInfo) -> bool:
    extra = info.json_schema_extra
    return isinstance(extra, dict) and extra.get("sensitive") is True


# Per class, as pydantic's own per-class data is. Weak, so a composed model that's
# dropped isn't kept alive.
_SENSITIVE: weakref.WeakKeyDictionary[type, frozenset[str]] = (
    weakref.WeakKeyDictionary()
)


def _sensitive_fields(cls: type[BaseModel]) -> frozenset[str]:
    """The names of ``cls``'s fields with a secret type anywhere in the annotation.

    ``SecretStr | None``, ``list[SecretStr]`` and ``dict[str, SecretStr]`` all count. A
    field that holds another model isn't sensitive for that model's fields.
    """
    names = _SENSITIVE.get(cls)
    if names is None:
        names = frozenset(
            name
            for name, info in cls.model_fields.items()
            if any(_is_secret(part) for part in _parts(info.annotation))
            or _says_so(info)
        )
        _SENSITIVE[cls] = names
    return names


def _holds_secret(annotation: object) -> bool:
    """Whether an annotation reaches a model with a secret field, at any depth.

    Such a model is dumped by its own serializer, which may write its secret as
    anything, so a leaf holding it is shown as a secret.
    """
    queue = [m for m in _models_in(annotation) if issubclass(m, BaseModel)]
    seen = set(queue)
    while queue:
        cls = queue.pop()
        if _sensitive_fields(cls):
            return True
        for info in cls.model_fields.values():
            for model in _models_in(info.annotation):
                if issubclass(model, BaseModel) and model not in seen:
                    seen.add(model)
                    queue.append(model)
    return False
