"""The check that a section, and every model it reaches, refuses unknown keys."""

from __future__ import annotations

import dataclasses

from pydantic import BaseModel, RootModel
from pydantic.errors import PydanticUndefinedAnnotation, PydanticUserError

from ..errors.errors import _SectionError
from ..references.rules import _check_references
from ..sections.annotations import _is_typed_dict, _models_in
from ..sections.names import _check_item_keywords


def _check_strict(
    cls: type,
    path: str,
    seen: set[type],
    any_secret: bool = False,
) -> None:
    if cls in seen:
        return
    seen.add(cls)
    if isinstance(cls, type) and issubclass(cls, BaseModel):
        if issubclass(cls, RootModel):
            raise _SectionError(
                f"{cls.__qualname__} at {path} is a RootModel, which can't forbid "
                "unknown keys: use a model with named fields"
            )
        if cls.model_config.get("extra") != "forbid":
            raise _SectionError(
                f"{cls.__qualname__} at {path} allows unknown keys: "
                "give it model_config = ConfigDict(extra='forbid')"
            )
        if not cls.__pydantic_complete__:
            try:
                cls.model_rebuild(raise_errors=True)
            except (PydanticUndefinedAnnotation, PydanticUserError) as exc:
                raise _SectionError(
                    f"{cls.__qualname__} at {path} has an annotation that doesn't "
                    "resolve, so its fields can't be checked"
                ) from exc
        prefix = "" if path == "the root section" else f"{path}."
        for name, info in cls.model_fields.items():
            _check_item_keywords(cls, name, f"{prefix}{name}", any_secret)
            _check_references(info, f"{prefix}{name}")
            for inner in _models_in(info.annotation):
                _check_strict(inner, f"{prefix}{name}", seen, any_secret)
    elif dataclasses.is_dataclass(cls) or _is_typed_dict(cls):
        raise _SectionError(
            f"{cls.__qualname__} at {path} is a dataclass or TypedDict, which doesn't "
            "refuse unknown keys: make it a pydantic model that forbids them"
        )
