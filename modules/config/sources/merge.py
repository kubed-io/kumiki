"""Merging one source's values over another's, and over the defaults."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from ..sections.annotations import _model_typed
from ..sections.keys import _accepts, _key


def _merge(low: Any, high: Any) -> Any:
    """``high`` over ``low``: mappings key by key at every depth, else ``high`` whole.

    A model instance under a mapping counts as its fields, keyed as it validates, so
    the keys the mapping doesn't set keep the instance's values. A field the mapping
    sets under another key it accepts takes the mapping's value alone, and one that
    accepts no key a value can be written under takes its class default.
    """
    if not isinstance(high, Mapping):
        return high
    if isinstance(low, BaseModel):
        instance, cls = low, type(low)
        low = {}
        for name, info in cls.model_fields.items():
            key, accepted = _key(cls, name, info), _accepts(cls, name, info)
            if key in accepted and not any(k in high for k in accepted if k != key):
                low[key] = getattr(instance, name)
    if not isinstance(low, Mapping):
        return high
    merged = dict(low)
    for key, value in high.items():
        merged[key] = _merge(merged[key], value) if key in merged else value
    return merged


def _default_instance(info: FieldInfo) -> BaseModel | None:
    """A field's default when it's a model instance, or a no-argument factory makes one.

    A ``default_factory`` that takes no argument is called, once. One that takes the
    validated data is never called.
    """
    if isinstance(info.default, BaseModel):
        return info.default
    if info.default_factory is None or info.default_factory_takes_validated_data:
        return None
    made = info.get_default(call_default_factory=True)
    return made if isinstance(made, BaseModel) else None


def _over_defaults(model: type[BaseModel], data: Mapping[str, Any]) -> dict[str, Any]:
    """``data`` over the defaults that are model instances, at every depth.

    A model-typed field whose data is a mapping, under any key the field accepts, and
    whose default is an instance, gets the instance's values for the keys the data
    leaves out. A ``default_factory`` that takes no argument is called once, only then,
    and its result merged over the same way when it is an instance. Pydantic calls it
    itself when the field is absent, so it runs once per load either way. A factory that
    takes the validated data is never called here.
    """
    merged = dict(data)
    for name, info in model.model_fields.items():
        inner = _model_typed(info.annotation)
        if inner is None:
            continue
        key = next((k for k in _accepts(model, name, info) if k in merged), None)
        if key is None or not isinstance(merged[key], Mapping):
            continue
        value = merged[key]
        default = _default_instance(info)
        if default is not None:
            value = _merge(default, value)
        merged[key] = _over_defaults(inner, value)
    return merged


def _nest(loc: tuple[str, ...], value: Any) -> dict[str, Any]:
    """``value`` under the keys of ``loc``, as one nested mapping."""
    for part in reversed(loc[1:]):
        value = {part: value}
    return {loc[0]: value}
