"""The positions that follow references, and the defaults refused (CFG-23)."""

from __future__ import annotations

import typing
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, Secret, SecretBytes, SecretStr
from pydantic.fields import FieldInfo

from ..errors.errors import _SectionError
from ..sections.annotations import _members
from ..sections.keys import _key
from .held import _Referenced
from .positions import (
    _REREAD_KINDS,
    _SECRET_KINDS,
    _below,
    _positions,
    _ref_kind,
    _RefKind,
)
from .resolver import PREFIXES, SCHEME


def _setting(info: FieldInfo) -> bool | Literal["optional"] | None:
    """A field's ``references`` as given."""
    extra = info.json_schema_extra
    return extra.get("references") if isinstance(extra, dict) else None


def _follows(
    setting: bool | Literal["optional"] | None, kind: _RefKind
) -> Literal[False, True, "optional"]:
    """Whether a position of ``kind`` follows references under a field's setting
    (CFG-23). Only a secret that reads again may be missing (CFG-28)."""
    if setting is None:
        return kind != "plain"
    if setting == "optional" and kind not in _REREAD_KINDS:
        return True
    return setting


def _field_follows(info: FieldInfo) -> Literal[False, True, "optional"]:
    """Whether any of a field's own positions follows, and as what (CFG-15)."""
    setting = _setting(info)
    kinds = {_ref_kind(node) for _, node, _ in _positions(info.annotation)}
    if not any(_follows(setting, k) for k in kinds if k is not None):
        return False
    return "optional" if setting == "optional" else True


def _text(value: Any) -> str | None:
    """The text a value written in code holds, to be checked for a reference, or
    ``None`` when it holds none. A referenced secret is never read here."""
    if isinstance(value, _Referenced):
        return None
    if isinstance(value, (SecretStr, SecretBytes, Secret)):
        value = value.get_secret_value()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else None


def _is_reference(
    text: str, kind: _RefKind, prefixes: tuple[str, ...] = PREFIXES
) -> bool:
    """Whether text at a following position is a reference: on a secret kind, any
    scheme is one (CFG-25); elsewhere, only a prefix a connection answers (CFG-23)."""
    if kind in _SECRET_KINDS:
        return SCHEME.match(text) is not None
    return text.startswith(prefixes)


_DEFAULT_REFERENCE = (
    "{}: a default can't be a reference; write it in the config file, an env var or "
    "a flag"
)


def _refuse_reference_default(
    annotation: object,
    setting: bool | Literal["optional"] | None,
    value: Any,
    path: str,
) -> None:
    """Refuse a default written as a reference, at any depth (CFG-24)."""
    for below, node, held in _positions(annotation, value):
        kind = _ref_kind(node)
        if kind is None:  # models, each entered by its own fields
            if isinstance(held, BaseModel):
                models: tuple[Any, ...] = (type(held),)
            else:
                models = tuple(
                    typing.get_origin(m) or m for m in _members(node) or (node,)
                )
            for model in models:
                for name, info in model.model_fields.items():
                    key = _key(model, name, info)
                    if isinstance(held, BaseModel):
                        inner = getattr(held, name, None)
                    elif isinstance(held, Mapping) and key in held:
                        inner = held[key]
                    else:
                        continue
                    _refuse_reference_default(
                        info.annotation,
                        _setting(info),
                        inner,
                        f"{path}{_below(below)}.{key}",
                    )
        elif _follows(setting, kind):
            text = _text(held)
            if text is not None and _is_reference(text, kind):
                raise _SectionError(_DEFAULT_REFERENCE.format(f"{path}{_below(below)}"))


_OPTIONAL_REFUSED = (
    '{}: references="optional" takes an item holding SecretStr or SecretBytes, alone, '
    "with a plain type or in a collection"
)


def _check_references(info: FieldInfo, path: str) -> None:
    """Refuse ``"optional"`` where no secret reads again (CFG-28), and a default
    written as a reference (CFG-24)."""
    setting = _setting(info)
    if setting == "optional":
        kinds = {_ref_kind(node) for _, node, _ in _positions(info.annotation)}
        if not kinds & _REREAD_KINDS:
            raise _SectionError(_OPTIONAL_REFUSED.format(path))
    if info.default_factory is None and not info.is_required():
        _refuse_reference_default(info.annotation, setting, info.default, path)
