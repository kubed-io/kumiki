"""The keys a field's value is written under and read from: its aliases and its name."""

from __future__ import annotations

from pydantic import AliasChoices, AliasPath, BaseModel
from pydantic.fields import FieldInfo


def _by_alias(cls: type[BaseModel]) -> bool:
    return cls.model_config.get("validate_by_alias", True) is not False


def _alias_key(name: str, info: FieldInfo) -> str:
    """The one top-level key a field's value is written under, to be read by alias.

    That is its ``str`` alias, else the first of its alias choices that is a ``str``
    or an ``AliasPath`` of one ``str``, else its name.
    """
    alias = info.validation_alias
    choices = alias.choices if isinstance(alias, AliasChoices) else [alias]
    for choice in choices:
        if isinstance(choice, str):
            return choice
        if (
            isinstance(choice, AliasPath)
            and len(choice.path) == 1
            and isinstance(choice.path[0], str)
        ):
            return choice.path[0]
    return name


def _schema_key(name: str, info: FieldInfo) -> str:
    """The property a field is under in pydantic's schema.

    Pydantic's own rule: its ``str`` alias, else the first of its ``AliasChoices`` that
    is a ``str`` or an ``AliasPath`` of one ``str``, else its name. A bare
    ``AliasPath`` gives the name, even one of a single step.
    """
    alias = info.validation_alias
    if isinstance(alias, AliasChoices):
        return _alias_key(name, info)
    return alias if isinstance(alias, str) else name


def _key(cls: type[BaseModel], name: str, info: FieldInfo) -> str:
    """The one key a field of ``cls`` is written under, which it's read back from.

    A model that doesn't validate by alias takes the field's name.
    """
    return _alias_key(name, info) if _by_alias(cls) else name


def _accepts(cls: type[BaseModel], name: str, info: FieldInfo) -> tuple[str, ...]:
    """Every first key a field of ``cls`` takes its value under.

    That is its ``str`` alias, the first element of an ``AliasPath`` and of each
    ``AliasChoices`` choice, and its name when it has no alias or ``cls`` validates by
    name (``validate_by_name`` or ``populate_by_name``). A model that doesn't validate
    by alias takes the name alone.
    """
    alias = info.validation_alias
    if alias is None or not _by_alias(cls):
        return (name,)
    choices = alias.choices if isinstance(alias, AliasChoices) else [alias]
    keys = [c if isinstance(c, str) else c.path[0] for c in choices]
    settings = cls.model_config
    if settings.get("validate_by_name") or settings.get("populate_by_name"):
        keys.append(name)
    return tuple(dict.fromkeys(k for k in keys if isinstance(k, str)))
