"""``Field``, which gives a config item its names, and ``NoDecode``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from pydantic import Field as _PydanticField
from pydantic.errors import (
    PydanticInvalidForJsonSchema,
    PydanticSchemaGenerationError,
)
from pydantic_core import core_schema

# "No default given" for ``Field``, so ``None`` stays a usable default.
_UNSET: Any = object()
_OR = {"env": " or False", "arg": ", False, or the number of a word from 1 on"}


def Field(
    default: Any = _UNSET,
    *,
    doc: str | None = None,
    env: str | Literal[False] | None = None,
    arg: str | int | None = None,
    file: bool = True,
    sensitive: bool = False,
    references: bool | Literal["optional"] | None = None,
    **kwargs: Any,
) -> Any:
    """Pydantic's ``Field``, with the config item's metadata.

    ``doc`` is the field's description. ``env`` is the environment variable and ``arg``
    the command-line flag that set it, taken literally: nothing derives or prefixes
    them. ``arg=1`` is the first word of the line in place of a flag, for a key that is
    read by itself. ``env=False``, ``arg=False`` and ``file=False`` say that it has
    none, and that the config file can't set it. A sensitive item is one whose type is a
    secret type, ``SecretStr``, ``SecretBytes`` or ``Secret[T]``: pydantic masks it in
    ``repr``, ``str`` and every dump, ``get_secret_value()`` reads it, and the schema
    never writes its default. ``sensitive=True`` says so, and is refused at composition
    on a field with no secret type. ``references`` says whether the field follows
    references (CFG-7): ``None`` takes its type's default, and ``"optional"`` follows
    them and lets one be missing. They are written to the field's ``json_schema_extra``,
    and only the ones given. Every other keyword goes to pydantic.

    Raises:
        TypeError: ``env`` or ``arg`` isn't a non-empty ``str``, the number of a word or
            ``False``, ``file`` isn't a ``bool``, ``references`` isn't one of its four
            values, or ``description`` or ``json_schema_extra`` is passed, which
            ``doc=`` and the item keywords replace.
    """
    for name in ("description", "json_schema_extra"):
        if name in kwargs:
            raise TypeError(
                f"Field() takes doc=, env=, arg= and sensitive= in place of {name}="
            )
    extra: dict[str, Any] = {}
    for name, value in (("env", env), ("arg", arg)):
        if value is None:
            continue
        is_word = name == "arg" and type(value) is int and value > 0
        is_name = isinstance(value, str) and value != ""
        if not (value is False or is_word or is_name):
            raise TypeError(
                f"Field({name}=) must be a non-empty str{_OR[name]}, got a "
                f"{type(value).__qualname__}"
            )
        extra[name] = value
    if not isinstance(file, bool):
        raise TypeError(f"Field(file=) takes a bool, got a {type(file).__qualname__}")
    if not file:
        extra["file"] = False
    if sensitive:
        extra["sensitive"] = True
    if references is not None:
        if not (references is True or references is False or references == "optional"):
            raise TypeError(
                'Field(references=) takes None, True, False or "optional", got a '
                f"{type(references).__qualname__}"
            )
        extra["references"] = references
    if doc is not None:
        kwargs["description"] = doc
    if extra:
        kwargs["json_schema_extra"] = extra
    if default is _UNSET:
        return _PydanticField(**kwargs)
    return _PydanticField(default, **kwargs)


class NoDecode:
    """Marks a field whose env var or flag reaches its validators as the raw text.

    Written as ``Annotated[list[str], NoDecode]``. Without it, a list, tuple, set, dict
    or model field reads its env var or flag as JSON. With it, the text is passed as it
    is, so the field's own ``mode="before"`` validator can split it as it likes.
    """


class Reader:
    """Marks a field that is one value, whatever its type: nothing in it has an env var
    or a flag of its own. ``read`` turns a text from any source into that value, which
    is checked by the type afterwards. Without it the text is read as the type says."""

    def __init__(self, read: Callable[[str], Any] | None = None) -> None:
        self.read = read

    def __get_pydantic_core_schema__(self, source: Any, handler: Any) -> Any:
        if self.read is None:
            return handler(source)
        try:
            inner = handler(source)
        except PydanticSchemaGenerationError:  # a class that only its reader knows
            inner = core_schema.is_instance_schema(source)
        return core_schema.no_info_before_validator_function(self._value, inner)

    def __get_pydantic_json_schema__(self, schema: Any, handler: Any) -> Any:
        if self.read is None:
            return handler(schema)
        text = {"type": "string"}
        try:
            inner = handler(schema)
        except PydanticInvalidForJsonSchema:
            return text
        return inner if inner.get("type") == "string" else {"anyOf": [inner, text]}

    def _value(self, given: Any) -> Any:
        if isinstance(given, _AsItIs):
            return given.value
        if isinstance(given, str) and self.read is not None:
            return self.read(given)
        return given


class _AsItIs:
    """A value that code gave, and no text to be read."""

    def __init__(self, value: Any) -> None:
        self.value = value


class _Text(str):
    """A text that a source gave, which knows whose it is."""

    path: str
