"""Loading one top-level key from its sources, by the steps of a whole load."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..composition.compose import _Composition
from ..references.held import Reference
from ..references.markers import _model_positions, _ref_path, _spot, _with
from ..references.positions import _Marker
from ..references.resolver import Resolver
from ..sections.annotations import _reader_of
from ..sections.field import _Text
from ..sections.items import _Item
from ..sections.section import Config
from ..sources.env import _read_env
from ..sources.file import ConfigFile, _key_layer, _not_for_the_file
from ..sources.layers import _Layer, _source
from ..sources.named import _named_layer
from ..sources.source import Source
from .by_code import _code_layer
from .in_code import _references_in_code
from .merged import _merged
from .resolve import _resolve
from .validate import _validate


def _merge_key(
    composition: _Composition,
    key: str,
    file: ConfigFile | Mapping[str, Any] | None,
    environ: Mapping[str, str],
    flags: Mapping[str | int, str | bool | Sequence[str]],
    prefixes: tuple[str, ...],
    code: Mapping[tuple[str, ...], Any],
) -> tuple[dict[str, Any], list[_Layer], list[str]]:
    """What the sources say of ``key``, each over the one before, with a marker for
    each reference, and the layers it came from, or the error lines.

    A value that can't even be taken from its source is said alone: checking the rest
    without it would say that it is missing. What ``code`` sets isn't even looked for
    in the others.
    """
    items = [each for each in composition.items if not _is_set(each.loc, code)]
    from_file, trouble = _key_layer(key, None if (key,) in code else file)
    from_file, not_for_it = _not_for_the_file(composition.model, from_file)
    from_env, env_errors = _read_env(items, environ)
    from_flags, flag_errors = _named_layer(
        "arg",
        (
            (index, item, item.arg, _raw(flags[item.arg]))
            for index, item in enumerate(items)
            if item.arg is not None and item.arg in flags
        ),
    )
    from_words, word_errors = _named_layer(
        "word",
        (
            (index, item, str(item.word), _raw(flags[item.word]))
            for index, item in enumerate(items)
            if item.word is not None and item.word in flags
        ),
    )
    lines = [trouble] if trouble else []
    lines += [
        # One at the top is as a name that no key has: no error, and not read.
        *(line for loc, line in not_for_it if len(loc) > 1),
        *(*env_errors, *flag_errors, *word_errors),
    ]
    spotted = [
        _spot(composition.model, layer, prefixes)
        for layer in (from_file, from_env, from_words, from_flags)
    ]
    data, layers, shape_errors = _merged(composition, _code_layer(code, spotted))
    return data, layers, [*lines, *shape_errors]


def _is_set(loc: tuple[str, ...], code: Mapping[tuple[str, ...], Any]) -> bool:
    return any(loc[:n] in code for n in range(1, len(loc) + 1)) if code else False


def _references_of(
    composition: _Composition, data: Mapping[str, Any]
) -> Iterator[Reference]:
    """Each reference in what was merged. One that two models of a union take
    differently is an error later, and isn't worth asking anyone for."""
    for at in _model_positions(composition.model, data):
        if isinstance(at.value, _Marker) and not at.mixed:
            uri, source = at.value
            yield Reference(_ref_path(at.keyed), source, uri)


def _load_key(
    composition: _Composition,
    data: dict[str, Any],
    layers: Sequence[_Layer],
    resolver: Resolver,
) -> tuple[Config | None, dict[str, Source], list[str]]:
    """A config that holds the one key alone, out of what was merged, with each
    setting's source, or the error lines in place of the config."""
    resolved = _resolve(composition, data, resolver, layers, starts=False)
    own = {item.loc: item for item in composition.items}
    texts = resolved.data
    for item in composition.items:  # so that a reader can say whose a text is
        reader = _reader_of(item.info)
        if reader is not None and reader.read is not None:
            texts = _named_text(texts, item)
    loaded, errors = _validate(composition, texts, layers, resolved, own)
    lines = [*resolved.lines, *errors]
    if loaded is not None:
        lines += _references_in_code(loaded, layers, resolved, resolver.prefixes)
    items = composition.items
    sources = {item.path: _source(item.loc, layers) for item in items if item.leaf}
    return None if lines else loaded, sources, lines


def _named_text(data: dict[str, Any], item: _Item) -> dict[str, Any]:
    value: Any = data
    for part in item.loc:
        if not isinstance(value, Mapping) or part not in value:
            return data
        value = value[part]
    if type(value) is not str:
        return data
    text = _Text(value)
    text.path = item.path
    return _with(data, item.loc, text)


def _raw(given: Any) -> Any:
    """What was given for a flag, with the texts of a repeated one as a list."""
    return list(given) if isinstance(given, tuple) else given
