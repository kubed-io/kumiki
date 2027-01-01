"""The JSON Schema of a composed config."""

from __future__ import annotations

import typing
import warnings
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema, PydanticJsonSchemaWarning

from ..composition.compose import _compose, _Composition
from ..references.rules import _field_follows
from ..sections.annotations import _models_in
from ..sections.keys import _schema_key
from ..sections.secrets import _sensitive_fields
from .scrub import _scrub


class _Schema(GenerateJsonSchema):
    """Pydantic's schema, with ``"sensitive": true`` on every field of a secret type.

    Pydantic marks ``SecretStr`` and ``SecretBytes`` as ``writeOnly``, but not
    ``Secret[T]``, so the mark is written from each model's fields rather than read from
    pydantic's output. What the config file can't set is left out, and so is a name
    that is ``False``. ``references`` is written the same way, on each field with a
    position that follows them (CFG-15). ``_scrub`` then drops every marked property's
    default and examples. The properties of each class in ``unread`` lose their
    ``env`` and ``arg``, which a hooked section's items don't read.
    """

    unread: typing.ClassVar[frozenset[type]] = frozenset()

    def model_schema(self, schema: Any) -> Any:
        json_schema = super().model_schema(schema)
        cls = schema["cls"]
        properties = json_schema.get("properties")
        if not isinstance(properties, dict):
            return json_schema
        for name in _sensitive_fields(cls):
            prop = properties.get(_schema_key(name, cls.model_fields[name]))
            if isinstance(prop, dict):
                prop["sensitive"] = True
        for name, info in cls.model_fields.items():
            prop = properties.get(_schema_key(name, info))
            if isinstance(prop, dict):
                prop.pop("references", None)
                follows = _field_follows(info)
                if follows:
                    prop["references"] = follows
                _without_what_is_off(prop)
                if prop.pop("file", True) is False:
                    properties.pop(_schema_key(name, info))
        if cls in self.unread:
            for prop in properties.values():
                if isinstance(prop, dict):
                    prop.pop("env", None)
                    prop.pop("arg", None)
        return json_schema


def _without_what_is_off(prop: dict[str, Any]) -> None:
    for name in ("env", "arg"):
        if prop.get(name) is False:
            del prop[name]


def _reached(classes: Iterable[type[BaseModel]]) -> set[type[BaseModel]]:
    """The classes and every model their fields reach, at any depth."""
    queue = list(classes)
    seen = set(queue)
    while queue:
        cls = queue.pop()
        for info in cls.model_fields.values():
            for model in _models_in(info.annotation):
                if issubclass(model, BaseModel) and model not in seen:
                    seen.add(model)
                    queue.append(model)
    return seen


def _unread(composition: _Composition, hooked: AbstractSet[str]) -> frozenset[type]:
    """The models reached only through the hooked sections, whose names aren't read.

    A model a section that isn't hooked reaches too keeps its names, which are read
    there: the schema has one definition per class.
    """
    held = composition.held
    under = _reached(held[key] for key in hooked)
    read = _reached(cls for key, cls in held.items() if key not in hooked)
    return frozenset(under - read)


def config_schema(*sections: type[BaseModel]) -> dict[str, Any]:
    """The JSON Schema of the config that ``sections`` compose, without a server.

    Every registration rule applies, so a bad section raises. ``Field(doc=)`` appears as
    ``description``, ``env`` and ``arg`` as written, every field of a secret type as
    ``sensitive: true``, and a section that forbids unknown keys as
    ``additionalProperties: false``. The default of a sensitive field is left out, and
    so is any default that is a JSON object or sits on a model-typed field, which could
    hold one.

    Raises:
        TypeError: A section isn't a marked, strict pydantic model, or an item's name
            or ``sensitive=True`` can't be used.
        ValueError: Two sections claim one key, a key clashes with the root, or two
            items declare one name.
    """
    return _schema_of(_compose([sections]), frozenset())


_SCHEMA_LINE = {
    "type": "string",
    "description": "The URL of this schema, for an editor.",
}


def _schema_of(composition: _Composition, hooked: AbstractSet[str]) -> dict[str, Any]:
    """The JSON Schema of ``composition``, a new dict each call."""
    generator = type(
        "_HookedSchema", (_Schema,), {"unread": _unread(composition, hooked)}
    )
    with warnings.catch_warnings():
        # Pydantic's warning about a default it can't write prints the default, and
        # the scrub leaves every such default out of the schema anyway.
        warnings.simplefilter("ignore", PydanticJsonSchemaWarning)
        schema = composition.model.model_json_schema(schema_generator=generator)
    _scrub(schema)
    # OAS-13: a file may carry the URL of this schema, so the root declares it, first.
    props = schema.get("properties", {})
    schema["properties"] = {"$schema": dict(_SCHEMA_LINE), **props}
    return schema
