"""What code sets of a key, which goes over every source."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Annotated, Any

from pydantic import BaseModel, PydanticUserError, TypeAdapter, ValidationError
from pydantic.errors import PydanticSchemaGenerationError

from ..composition.compose import _Composition
from ..errors.message import _message
from ..sections.annotations import _reader_of
from ..sections.field import _AsItIs
from ..sections.items import _Item
from ..sources.layers import _drop, _Layer
from ..sources.merge import _merge, _nest
from .in_code import _reference_in_code


def _set_by_code(
    composition: _Composition,
    loc: tuple[str, ...],
    value: Any,
    prefixes: tuple[str, ...],
) -> tuple[dict[tuple[str, ...], tuple[Any, Any]], list[str]]:
    """What ``value`` sets at ``loc``, for each setting in it, and the error lines. A
    mapping for a model sets what it has, and a model all of its fields. Any other value
    is a setting's whole value.

    Each is as it was given, and as its type has it. The first is what is merged, so
    that no validator has its own result to check."""
    items = {item.loc: item for item in composition.items}
    path, item = ".".join(loc), items.get(loc)
    if item is None:
        above = next(items[loc[:n]] for n in range(len(loc), 0, -1) if loc[:n] in items)
        if above.leaf:
            return {}, [f"  {path} (code): {above.path} is one value, and is set whole"]
        return {}, [_unknown(composition, above, path)]
    if item.leaf or not isinstance(value, (Mapping, BaseModel)):
        reader = _reader_of(item.info)
        if isinstance(value, str) and reader is not None and reader.read is not None:
            value = _AsItIs(value)  # what code gives is no text to be read
        checked, wrong = _checked(item, value, prefixes)
        return {loc: (value, checked)}, wrong
    within = [i for i in composition.items if i.loc[:-1] == loc]
    found: dict[tuple[str, ...], tuple[Any, Any]] = {}
    lines: list[str] = []
    if isinstance(value, BaseModel):
        _, lines = _checked(item, value, ())  # whether it is of the right class
        value = (
            {} if lines else {i.loc[-1]: getattr(value, i.attrs[-1]) for i in within}
        )
    for name, each in value.items():
        if (*loc, name) not in items:
            lines.append(_unknown(composition, item, f"{path}.{name}"))
            continue
        inner, wrong = _set_by_code(composition, (*loc, name), each, prefixes)
        found |= inner
        lines += wrong
    return found, lines


def _unknown(composition: _Composition, above: _Item, path: str) -> str:
    has = [i.loc[-1] for i in composition.items if i.loc[:-1] == above.loc]
    return f"  {path} (code): there is none in {above.path}, which has {', '.join(has)}"


def _checked(
    item: _Item, value: Any, prefixes: tuple[str, ...]
) -> tuple[Any, list[str]]:
    """``value`` as the type of ``item`` has it, and what is wrong with it. What a class
    checks by itself is checked when the key is read."""
    info = item.info
    try:
        kind: Any = info.annotation
        if info.metadata:
            kind = Annotated[(kind, *info.metadata)]
        adapter: TypeAdapter[Any] = TypeAdapter(kind)
    except (PydanticSchemaGenerationError, PydanticUserError):
        return value, []  # its class says how it is checked
    try:
        checked = adapter.validate_python(value)
    except ValidationError as error:
        errors = error.errors(include_input=False, include_url=False)
        return value, [f"  {item.path} (code): {_message(each)}" for each in errors]
    return checked, _reference_in_code(item, checked, prefixes)


def _code_layer(
    sets: Mapping[tuple[str, ...], Any], layers: Sequence[_Layer]
) -> list[_Layer]:
    """``layers`` without what code sets, and then the layer of that. So a mapping takes
    the place of another one, where two sources would be merged."""
    if not sets:
        return list(layers)
    data: dict[str, Any] = {}
    for loc, value in sets.items():
        layers = [
            each._replace(data=_drop(each.data, loc)) if _has(each.data, loc) else each
            for each in layers
        ]
        data = _merge(data, _nest(loc, value))
    return [*layers, _Layer("code", data, tuple((loc, None) for loc in sets))]


def _has(data: Any, loc: Sequence[str]) -> bool:
    for part in loc:
        if not isinstance(data, Mapping) or part not in data:
            return False
        data = data[part]
    return True
