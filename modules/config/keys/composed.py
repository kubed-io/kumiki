"""Composing keys into the model that checks them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, create_model
from pydantic.errors import PydanticSchemaGenerationError

from ..composition.compose import _Composition
from ..composition.strict import _check_strict
from ..errors.errors import _SectionError
from ..sections.default_names import _with_default_names
from ..sections.items import _Item, _walk_items
from ..sections.names import _check_names
from ..sections.section import _Top


def _composed(fields: Mapping[str, tuple[Any, Any]]) -> _Composition:
    """The model of the keys in ``fields``, each given as its type and its field, with
    every setting under its env var and flag, stated or by default.

    A name stated in a model that only a list or a dict reaches is let be, and never
    read: who puts another library's model in a dict can't take its names away.
    """
    try:
        model = create_model(
            "Config", __base__=_Top, __module__=__name__, **dict(fields)
        )
    except PydanticSchemaGenerationError:
        raise _SectionError(
            f"{', '.join(fields)}: its type isn't one that a config can hold"
        ) from None
    if not model.__pydantic_complete__ and not model.model_rebuild(raise_errors=False):
        raise _SectionError(f"{', '.join(fields)}: a name in its type doesn't resolve")
    _check_strict(model, "the root section", set(), any_secret=True)
    items: list[_Item] = []
    direct: set[type] = {model}
    held: dict[type[BaseModel], str] = {}
    _walk_items(model, (), (), frozenset({model}), items, direct, held)
    named = _with_default_names(items)
    _check_names(named, frozenset(), (), _Top, reserved={})
    return _Composition(model, {}, {}, named)
