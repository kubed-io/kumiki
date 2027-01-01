"""Resolving the references a load found, once its sources have merged."""

from __future__ import annotations

import typing
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated, Any, NamedTuple

from pydantic import Secret, SecretBytes, SecretStr, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo

from ..composition.compose import _Composition
from ..errors.errors import ConfigError
from ..errors.message import _message
from ..masking.urls import _userinfo_masked
from ..references.held import Held, _ReferencedBytes, _ReferencedStr
from ..references.markers import _model_positions, _ref_path, _with
from ..references.positions import _REREAD_KINDS, _container, _Marker
from ..references.readers import _ReadFailed
from ..references.record import _Ref
from ..references.resolver import _NO_CONNECTION, Resolver
from ..references.rules import _follows, _setting
from ..sections.annotations import _members, _reader_of, _strip
from ..sources.layers import _Layer, _source
from ..sources.source import Source


def _has_reader(info: FieldInfo) -> bool:
    """Whether what is behind a reference is a text that is still to be read, so that
    no secret can hold it as it is."""
    reader = _reader_of(info)
    return reader is not None and reader.read is not None


def _secret_type(member: object, secret: type) -> bool:
    stripped = _strip(member)
    return isinstance(stripped, type) and issubclass(stripped, secret)


def _secret_check(
    node: object, metadata: Sequence[Any]
) -> tuple[bool, Callable[[str], None]]:
    """Whether a secret position holds bytes, and the check of the text each read
    gives: its secret member's type, with ``metadata``, refusing as pydantic does but
    never with the text (CFG-28)."""
    # Each member as written, so its own Annotated metadata is kept.
    members = _members(node) or (node,)
    strs = [m for m in members if _secret_type(m, SecretStr)]
    as_bytes = not strs
    member = (
        strs[0] if strs else next(m for m in members if _secret_type(m, SecretBytes))
    )
    annotation = Annotated[member, *metadata] if metadata else member
    adapter = TypeAdapter(annotation)

    def check(text: str) -> None:
        try:
            adapter.validate_python(text.encode() if as_bytes else text)
        except ValidationError as exc:
            errors = exc.errors(include_input=False, include_url=False)
            raise ValueError(_message(errors[0])) from None

    return as_bytes, check


class _Resolved(NamedTuple):
    """What resolving a load's markers gives: the data with values in their place,
    each reference resolved, the error lines, the positions a value read once filled
    with their path, reference and source, and the positions that failed, each by its
    pattern of pydantic's error locs, and the positions a value read once filled by
    their keys."""

    data: dict[str, Any]
    refs: tuple[_Ref, ...]
    lines: list[str]
    filled: dict[tuple[Any, ...], tuple[str, str, Source]]
    failed: frozenset[tuple[Any, ...]]
    read: frozenset[tuple[int | str, ...]]


_MIXED = "the members of its union don't agree whether it follows references"
_COLLECTION_SECRET = "a Secret of a list, tuple, set or dict takes no reference"
_READ_ONCE_KINDS = frozenset({"read-once secret", "read-once union"})


def _strings(
    value: Any, below: tuple[int | str, ...] = ()
) -> Iterable[tuple[tuple[int | str, ...], str]]:
    """Each string inside a collection, at any depth, with its loc below it: a
    mapping's values and a list's, tuple's or set's items."""
    if isinstance(value, Mapping):
        items: Iterable[tuple[int | str, Any]] = value.items()
    elif isinstance(value, (list, tuple, AbstractSet)) and not isinstance(
        value, _Marker
    ):
        items = enumerate(value)
    else:
        return
    for key, item in items:
        if isinstance(item, str):
            yield (*below, key), item
        else:
            yield from _strings(item, (*below, key))


def _secret_of_collection(node: object) -> bool:
    """Whether ``node``, past a ``None``, is a ``Secret[T]`` whose ``T`` is a list,
    tuple, set or dict, which takes no reference (CFG-23)."""
    node = _strip(node)
    for member in _members(node) or (node,):
        member = _strip(member)
        args = typing.get_args(member)
        if typing.get_origin(member) is Secret and args:
            inner = _strip(args[0])
            if _container(typing.get_origin(inner) or inner) is not None:
                return True
    return False


def _least_length(node: object, metadata: Sequence[Any]) -> int:
    """The least length a secret position's constraints admit: the largest
    ``min_length`` in ``metadata`` and its members' own, or 0."""
    pending = list(metadata)
    for member in _members(node) or (node,):
        if typing.get_origin(member) is Annotated:
            pending += typing.get_args(member)[1:]
    least = 0
    while pending:
        meta = pending.pop()
        if isinstance(meta, FieldInfo):
            pending += meta.metadata
        found = getattr(meta, "min_length", None)
        if isinstance(found, int):
            least = max(least, found)
    return least


def _resolve(
    composition: _Composition,
    data: dict[str, Any],
    resolver: Resolver,
    layers: Sequence[_Layer],
    *,
    starts: bool = True,
) -> _Resolved:
    """Read each marker the merge left (CFG-26, CFG-27). A secret that reads again
    holds a ``_Referenced*``, and one whose prefix isn't ``env://`` or ``file://``
    holds it unread until the server starts (CON-6); any other position takes the
    text, to be validated as if written there. A reference that fails is an error
    line, and its position holds ``None``, whose own errors aren't reported. So does a
    ``Secret[T]`` of a collection holding a reference, whole or inside it (CFG-23),
    with an error line at each one. Without ``starts`` no server start will come, so
    nothing is held for it, and a prefix that nothing answers is an error line."""
    items = {item.loc: item.path for item in composition.items}
    refs: list[_Ref] = []
    lines: list[str] = []
    filled: dict[tuple[Any, ...], tuple[str, str, Source]] = {}
    failed: set[tuple[Any, ...]] = set()
    read: set[tuple[int | str, ...]] = set()
    for at in list(_model_positions(composition.model, data)):
        if not isinstance(at.value, _Marker):
            if at.kind in _READ_ONCE_KINDS and _follows(_setting(at.info), at.kind):
                inside = [
                    f"  {_ref_path((*at.keyed, *below))} "
                    f"({_source((*at.loc, *below), layers)}): {_COLLECTION_SECRET}"
                    for below, text in _strings(at.value)
                    if text.startswith(resolver.prefixes)
                ]
                if inside:
                    lines += inside
                    failed.add(at.pattern)
                    data = _with(data, at.loc, None)
            continue
        loc, info = at.loc, at.info
        path, (reference, source) = _ref_path(at.keyed), at.value
        item = next(
            items[at.keyed[:n]]
            for n in range(len(at.keyed), 0, -1)
            if at.keyed[:n] in items
        )
        value: Any = None
        until_start = resolver.prefix_of(reference) is None
        if at.mixed:
            lines.append(f"  {path} ({source}): {_MIXED}")
        elif (
            not until_start
            and at.kind == "read-once secret"
            and _secret_of_collection(at.node)
        ):
            lines.append(f"  {path} ({source}): {_COLLECTION_SECRET}")
        elif until_start and (at.kind != "secret" or not starts):
            # A Secret[T] is read while the config validates (CON-6).
            reason = _NO_CONNECTION.format(
                ", ".join(_userinfo_masked(p) for p in resolver.prefixes)
            )
            lines.append(f"  {path} ({source}): {reason}")
        elif at.kind in _REREAD_KINDS and not _has_reader(info):
            metadata = info.metadata if at.depth == len(loc) else ()
            as_bytes, check = _secret_check(at.node, metadata)
            held = Held(
                reference, path, item, source, resolver.reader(reference), check
            )
            held.optional = _setting(info) == "optional"
            if until_start:
                # Read when the server starts (CON-6); while the load validates,
                # len() gives the least length the type admits, reading nothing.
                held.while_loading = _least_length(at.node, metadata)
            else:
                try:
                    held.read()
                except ConfigError as exc:
                    # One that may be missing holds its reference, to read later
                    # (CFG-28).
                    if not (held.missing and held.optional):
                        lines.append(f"  {exc}")
                        held = None
            if held is not None:
                value = (_ReferencedBytes if as_bytes else _ReferencedStr)(held)
                refs.append(_Ref(path, item, reference, held, until_start))
        else:
            try:
                value = resolver.reader(reference)()
            except _ReadFailed as exc:
                lines.append(f"  {path} ({source}): {_userinfo_masked(exc.args[0])}")
            else:
                filled[at.pattern] = (path, reference, source)
                read.add(at.keyed)
                refs.append(_Ref(path, item, reference, None))
        if value is None:
            failed.add(at.pattern)
        data = _with(data, loc, value)
    return _Resolved(
        data, tuple(refs), lines, filled, frozenset(failed), frozenset(read)
    )
