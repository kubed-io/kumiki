"""The JSON Schema of keys, each setting with the names that are read for it."""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from ..composition.compose import _Composition
from ..references.resolver import SCHEME
from ..sections.keys import _schema_key
from .schema import _schema_of
from .scrub import _DATA, _NAME_MAPS

_DEFS = "#/$defs/"
# What a schema says of a value without narrowing it, so it stays beside an ``anyOf``.
_NOTES = frozenset(
    (
        *("title", "description", "default", "examples", "deprecated"),
        *("readOnly", "writeOnly", "env", "arg", "sensitive", "references"),
    )
)
_ANY_TEXT = ({}, {"type": "string"}, {"type": "string", "format": "password"})


def _schema_of_keys(composition: _Composition) -> dict[str, Any]:
    """The JSON Schema of the keys in ``composition``, a new dict each call.

    A model that settings are read into is written where it stands, not once under
    ``$defs``: two keys may have one class, and each has env vars and flags of its own.
    Under ``$defs`` are the models that only a list, a dict or a union reaches, and
    those are read as one value, so no name in them is.
    """
    schema = _schema_of(composition, frozenset())
    defs = schema.pop("$defs", {})
    for each in list(_schemas([schema, *defs.values()])):
        each.pop("required", None)  # it may come from an env var or a flag (RULE-18)
        for prop in each.get("properties", {}).values():
            if isinstance(prop, dict) and prop.get("references"):
                _allow_reference(prop, defs)
    _write_in_place(schema, composition, defs)
    for each in _schemas(list(defs.values())):
        for prop in each.get("properties", {}).values():
            if isinstance(prop, dict):
                prop.pop("env", None)
                prop.pop("arg", None)
    if used := _used(schema, defs):
        schema["$defs"] = used
    return schema


def _schemas(node: Any, *, names: bool = False) -> Iterable[dict[str, Any]]:
    """Each schema in ``node`` at any depth, itself too, and none of its data."""
    if isinstance(node, list):
        for item in node:
            yield from _schemas(item)
    elif isinstance(node, dict):
        if not names:
            yield node
        for key, value in node.items():
            if names or key not in _DATA:
                yield from _schemas(value, names=not names and key in _NAME_MAPS)


def _write_in_place(
    schema: dict[str, Any], composition: _Composition, defs: Mapping[str, Any]
) -> None:
    """Write each item's names on its property, and each model that items are in."""
    at: dict[tuple[str, ...], dict[str, Any]] = {(): schema}
    for item in composition.items:
        properties = at.get(item.attrs[:-1], {}).get("properties", {})
        prop = properties.get(_schema_key(item.attrs[-1], item.info))
        if not isinstance(prop, dict):  # a schema that the model writes itself
            continue
        for keyword, name in (("env", item.env), ("arg", item.arg or item.word)):
            if name is not None:
                prop[keyword] = name
        if not item.leaf:
            at[item.attrs] = _entered(prop, defs)


def _entered(prop: dict[str, Any], defs: Mapping[str, Any]) -> dict[str, Any]:
    """The schema of the model that ``prop`` refers to, now written inside ``prop``."""
    holder = next((m for m in (prop, *prop.get("anyOf", ())) if "$ref" in m), None)
    if holder is None:
        return prop
    model = defs[holder.pop("$ref").removeprefix(_DEFS)]
    for keyword, value in copy.deepcopy(model).items():
        holder.setdefault(keyword, value)
    return holder


def _used(schema: dict[str, Any], defs: Mapping[str, Any]) -> dict[str, Any]:
    """The definitions that ``schema`` refers to, itself or through another one."""
    used: set[str] = set()
    pending: list[Any] = [schema]
    while pending:
        for each in _schemas(pending.pop()):
            name = str(each.get("$ref", "")).removeprefix(_DEFS)
            if name in defs and name not in used:
                used.add(name)
                pending.append(defs[name])
    return {name: definition for name, definition in defs.items() if name in used}


def _allow_reference(node: dict[str, Any], defs: Mapping[str, Any]) -> None:
    """Let a reference stand wherever ``node`` takes a value that isn't a collection
    or a model, whose own fields say it for themselves."""
    if not _is_end(node, defs):
        return
    narrowed = {k: node.pop(k) for k in list(node) if k not in _NOTES}
    node["anyOf"] = [narrowed, _a_reference()]


def _is_end(node: dict[str, Any], defs: Mapping[str, Any]) -> bool:
    """Whether ``node`` is a value that refuses a reference. The ends inside a
    collection or a union are allowed theirs on the way."""
    if "$ref" in node:
        named = defs.get(node["$ref"].removeprefix(_DEFS), {})
        return named.get("type") != "object"  # else a model; this is an enum
    if "anyOf" in node:
        ends = [_is_end(member, defs) for member in node["anyOf"]]  # visits them all
        if any(ends):
            node["anyOf"].append(_a_reference())
        return False
    if node.get("type") == "array":
        inner = [node.get("items"), *node.get("prefixItems", ())]
    elif node.get("type") == "object":
        inner = [
            node.get("additionalProperties"),
            *node.get("patternProperties", {}).values(),
        ]
    else:
        narrowed = {k: v for k, v in node.items() if k not in _NOTES}
        return "oneOf" not in node and narrowed not in (*_ANY_TEXT, {"type": "null"})
    for each in inner:
        if isinstance(each, dict):
            _allow_reference(each, defs)
    return False


def _a_reference() -> dict[str, Any]:
    return {
        "type": "string",
        "pattern": f"^{SCHEME.pattern}",
        "description": "A reference, such as env://NAME.",
    }
