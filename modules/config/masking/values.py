"""Masking a loaded value, at any depth, and writing it as JSON."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, RootModel, Secret, SecretBytes, SecretStr, TypeAdapter

from .urls import _userinfo_masked

_ANY = TypeAdapter(Any)


def _type_name(value: object) -> str:
    return f"<{type(value).__qualname__}>"


def _json(value: object) -> str:
    """A loaded value as JSON for the boot line, or its type's name where it has none.

    A field typed ``Any`` may hold an object pydantic can't write, and a load that
    validated must not fail on its log line, so such a value is named by its type and
    never shown.
    """
    try:
        return _ANY.dump_json(value, fallback=_type_name).decode()
    except ValueError:  # pydantic's serialization error, such as bytes not UTF-8
        return json.dumps(_type_name(value))


_MASK = "**********"


def _url_like(value: object) -> bool:
    """A value of pydantic's URL types, whichever module defines them."""
    module = type(value).__module__
    return module.startswith(("pydantic.networks", "pydantic_core"))


def _mask(value: object) -> object:
    if isinstance(value, (SecretStr, SecretBytes, Secret)):
        return _MASK
    if isinstance(value, RootModel):
        return _mask(value.root)
    if isinstance(value, BaseModel):
        fields = {name: getattr(value, name) for name in type(value).model_fields}
        return {k: _mask(v) for k, v in {**fields, **(value.model_extra or {})}.items()}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _mask(getattr(value, f.name)) for f in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {
            (_userinfo_masked(k) if isinstance(k, str) else k): _mask(v)
            for k, v in value.items()
        }
    if isinstance(value, (bytes, bytearray)):
        try:
            return _userinfo_masked(bytes(value).decode())
        except UnicodeDecodeError:
            return value
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_mask(v) for v in value]
    if isinstance(value, str) or _url_like(value):
        return _userinfo_masked(str(value))
    return value


def _masked(value: object) -> object:
    """``value`` with every secret in it written as ``**********``, wherever it sits.

    A model and a dataclass become a dict of its fields by attribute name, so its own
    serializers never run. A mapping's values and a list's, tuple's or set's items are
    masked in turn. A value nested too deep to walk is named by its type.
    """
    try:
        return _mask(value)
    except RecursionError:
        return _type_name(value)
