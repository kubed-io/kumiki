"""Loading one config from its sources."""

from __future__ import annotations

import os
import types
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel

from ..composition.compose import _compose
from ..errors.errors import ConfigError
from ..references.markers import _spot
from ..references.record import References, _references
from ..references.resolver import Resolver
from ..schema.schema import _schema_of
from ..sections.items import _is_hooked
from ..sections.names import _RESERVED
from ..sections.section import Config, _Top
from ..sources.argv import _read_argv
from ..sources.env import _read_env, _removed_env
from ..sources.file import _read_file
from ..sources.layers import _blank, _check_shapes, _Layer, _source, _without
from ..sources.merge import _merge, _over_defaults
from ..sources.named import _named_layer
from ..sources.source import Source
from .boot_line import _boot_line
from .given import _given
from .hooks import _check_hook_mapping, _run_hooks
from .in_code import _references_in_code
from .resolve import _resolve, _Resolved
from .validate import _validate


class _Loaded(NamedTuple):
    """What ``_load`` returns: the config, what to inject for each class, its sources
    and its boot line.

    ``sources`` maps each leaf item's path to where its value came from. ``boot_line``
    names each item not at its default, its value and its source: the server logs it
    each time serving starts. ``references`` is the record of the references the load
    resolved, with the line logged after the boot line. ``resolver`` is the load's,
    through which ``Connections`` reads ``env://``, and whose working directory a
    ``file://`` read takes (CON-8, CON-10).
    """

    config: Config
    provided: dict[type, object]
    sources: Mapping[str, Source]
    boot_line: str
    schema: Callable[[], dict[str, Any]]
    references: References
    resolver: Resolver


_BOTH = (
    "config= reads no flags or env vars: pass config=, or argv= and environ=, not both"
)
_BAD_ARGV = "argv= takes a list of strings, such as sys.argv[1:]"
_BAD_ENVIRON = "environ= takes a mapping of env var names to values, such as os.environ"


def _load(
    sources: Iterable[Iterable[type[BaseModel]]],
    values: Mapping[str, Any] | BaseModel | Iterable[BaseModel] | None,
    *,
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    hooks: Mapping[str, Callable[[Config], BaseModel]] | None = None,
    commands: AbstractSet[str] = frozenset(),
    builtins: Sequence[type[BaseModel]] = (),
    top: type[Config] = _Top,
    removed: Mapping[str, str] = types.MappingProxyType({}),
) -> _Loaded:
    """Compose the sections and load one config.

    Without ``values``, each source goes over the one below: the defaults, then the
    YAML file named by ``--config-file`` or ``CONFIG_FILE``, then each item's env var,
    then each item's flag. Mappings merge key by key at every depth, and anything else
    replaces what is below it whole. A blank value is unset. ``argv=None`` reads no
    flags, as nothing reads ``sys.argv``, and ``environ=None`` reads ``os.environ``.

    ``values`` is a mapping, one section instance, or an iterable of them, given in
    code: it goes over the defaults, and no file, env var or flag is read. Instances
    given are kept as given.

    Each leaf item's path maps, in item order and read-only, to the source its value
    came from. A load that validates builds its boot line, which names each item not at
    its default, its value and its source, with a sensitive item's value as ``***``.
    The load logs nothing: the server logs the line each time serving starts.

    A load error names each path and its source, and a path stops at a sensitive
    field. Pydantic's own texts never carry the input, but a server's own validator
    text is kept as written, so a validator should not put the value in it. The argv
    errors, the decode errors and every validation error are reported together. A
    named file that can't be used stops the load at once, alone.

    A root instance's fields are spread into the mapping and validated again with the
    rest, as are the values of a default model instance a source merges over, so a
    validator that isn't idempotent runs twice on them.

    ``builtins`` are the sections every config of the library that loads it has,
    composed before ``sources``, and ``top`` the frozen class holding the config's own
    items, which no hook supplies. ``removed`` maps each env var the config no longer
    reads to what replaced it: one that is set, which no item declares, is a load error
    naming that.

    ``hooks`` maps a built-in's key to a callable that supplies that section from the
    server's own config. A hooked key is left out of
    every source: its env vars aren't read, its flags aren't parsed, so passing one is
    an unknown flag, and the entries under it in the file or in ``values`` are dropped.
    It loads at its defaults, so a hooked section's every field needs a default, since
    its own sources aren't read, and its names aren't checked against the server's. Once
    the config validates, the hooks run in built-in order, each given that config, and
    each must return an instance of the class holding the key. Each result is validated
    again as its own class, its errors reported together under ``<key>.<path> (hook)``,
    and then the whole config is validated again with each validated section in place,
    so a root validator sees the hooked values and runs twice. Every leaf under a hooked
    key has the source ``hook``. A hook that raises propagates as it is.

    Raises:
        TypeError: ``values`` isn't a mapping or section instances, ``values`` is
            given with ``argv`` or ``environ``, ``argv`` isn't a sequence of ``str``,
            ``environ`` isn't a mapping, ``hooks`` isn't a mapping of callables, or a
            hook returns something other than an instance of its key's class.
        ValueError: Two instances for one key, a key of ``hooks`` isn't a built-in's,
            or the config doesn't load.
    """
    if values is not None and (argv is not None or environ is not None):
        raise TypeError(_BOTH)
    if argv is not None and (
        isinstance(argv, (str, bytes, bytearray))
        or not isinstance(argv, Sequence)
        or not all(isinstance(token, str) for token in argv)
    ):
        raise TypeError(_BAD_ARGV)
    if environ is not None and not isinstance(environ, Mapping):
        raise TypeError(_BAD_ENVIRON)
    hooks = _check_hook_mapping(hooks, builtins)
    hooked = frozenset(hooks)

    composition = _compose(sources, hooked=hooked, builtins=builtins, top=top)
    items = composition.items
    # The items whose names are read: one list for the env vars and the flags, so the
    # flags' indexes are into it.
    read = tuple(item for item in items if not _is_hooked(item, hooked))
    lines: list[str] = []
    layers: list[_Layer] = []
    if values is not None:
        code = _Layer("code", _given(composition, values), (((), None),))
        layers.append(_without(code, hooked))
    else:
        environ = os.environ if environ is None else environ
        flags: dict[int, str] = {}
        path: str | None = None
        failed = False
        if argv is not None:
            flags, path, lines, failed = _read_argv(read, argv, commands)
        if not failed:
            if _blank(path):
                path = environ.get(_RESERVED["env"])
            if not _blank(path):
                file, trouble = _read_file(path)
                if trouble is not None:
                    raise ConfigError("the config did not load:\n" + trouble)
                layers.append(_without(file, hooked))
        env, env_errors = _read_env(read, environ)
        arg, arg_errors = _named_layer(
            "arg",
            (
                (index, read[index], read[index].arg, raw)
                for index, raw in sorted(flags.items())
            ),
        )
        lines += env_errors + _removed_env(read, environ, removed) + arg_errors
        layers += [layer for layer in (env, arg) if layer.names]
        layers = [_spot(composition.model, layer) for layer in layers]

    layers, shape_errors = _check_shapes(items, layers)
    lines += shape_errors
    data: dict[str, Any] = {}
    for layer in layers:
        data = _merge(data, layer.data)
    data = _over_defaults(composition.model, data)
    resolver = Resolver(os.environ if environ is None else environ, Path.cwd())
    resolved: _Resolved | None = None
    if values is None:
        resolved = _resolve(composition, data, resolver, layers)
        data = resolved.data
        lines += resolved.lines
    # Built outside an ``except``, so no original error is on a chain.
    loaded, errors = _validate(composition, data, layers, resolved)
    lines += errors
    if not lines and hooks:
        assert loaded is not None
        validated, lines = _run_hooks(composition, hooks, loaded, builtins)
        if not lines:
            layers.append(
                _Layer("hook", validated, tuple(((key,), None) for key in validated))
            )
            loaded, lines = _validate(
                composition, {**data, **validated}, layers, resolved
            )
    if not lines:
        assert loaded is not None
        lines = _references_in_code(loaded, layers, resolved)
    if resolved is not None:
        # The load has validated: from here on len() reads (CFG-27).
        for ref in resolved.refs:
            if ref.held is not None:
                ref.held.while_loading = None
    if lines:
        raise ConfigError("the config did not load:\n" + "\n".join(lines))
    assert loaded is not None

    provided: dict[type, object] = {Config: loaded}
    for key, cls in composition.held.items():
        value = loaded if key is None else getattr(loaded, key)
        for each in (cls, *composition.replaced.get(key, ())):
            provided[each] = value
    leaves = [item for item in items if item.leaf]
    record = types.MappingProxyType(
        {item.path: _source(item.loc, layers) for item in leaves}
    )
    return _Loaded(
        loaded,
        provided,
        record,
        _boot_line(leaves, loaded, record),
        lambda: _schema_of(composition, hooked),
        _references(() if resolved is None else resolved.refs),
        resolver,
    )
