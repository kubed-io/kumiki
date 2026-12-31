"""Loading one top-level key from its sources, by the steps of a whole load."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..composition.compose import _Composition
from ..references.markers import _spot
from ..references.resolver import Resolver
from ..sections.section import Config
from ..sources.env import _read_env
from ..sources.file import ConfigFile, _key_layer
from ..sources.layers import _source
from ..sources.named import _named_layer
from ..sources.source import Source
from .in_code import _references_in_code
from .merged import _merged
from .resolve import _resolve
from .validate import _validate


def _load_key(
    composition: _Composition,
    key: str,
    file: ConfigFile | Mapping[str, Any] | None,
    environ: Mapping[str, str],
    flags: Mapping[str, str | bool | Sequence[str]],
    resolver: Resolver,
) -> tuple[Config | None, dict[str, Source], list[str]]:
    """A config that holds ``key`` alone, with each setting's source, or the error lines
    in place of the config.

    A value that can't even be taken from its source is said alone: checking the rest
    without it would say that it is missing.
    """
    items = composition.items
    from_file, trouble = _key_layer(key, file)
    from_env, env_errors = _read_env(items, environ)
    from_flags, flag_errors = _named_layer(
        "arg",
        (
            (index, item, item.arg, _raw(flags[item.arg]))
            for index, item in enumerate(items)
            if item.arg is not None and item.arg in flags
        ),
    )
    lines = [*([trouble] if trouble else []), *env_errors, *flag_errors]
    prefixes = resolver.prefixes
    data, layers, shape_errors = _merged(
        composition,
        [
            _spot(composition.model, layer, prefixes)
            for layer in (from_file, from_env, from_flags)
        ],
    )
    lines += shape_errors
    if lines:
        return None, {}, lines
    resolved = _resolve(composition, data, resolver, layers, starts=False)
    loaded, errors = _validate(composition, resolved.data, layers, resolved)
    lines = [*resolved.lines, *errors]
    if loaded is not None:
        lines += _references_in_code(loaded, layers, resolved, prefixes)
    sources = {item.path: _source(item.loc, layers) for item in items if item.leaf}
    return None if lines else loaded, sources, lines


def _raw(given: Any) -> Any:
    """What was given for a flag, with the texts of a repeated one as a list."""
    return list(given) if isinstance(given, tuple) else given
