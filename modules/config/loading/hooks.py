"""Hooks: callables that supply a built-in section from the loaded config."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from pydantic import BaseModel, ValidationError

from ..composition.compose import _Composition
from ..errors.message import _message
from ..sections.builtins import _builtin_keys, _check_hooks
from ..sections.keys import _key
from ..sections.paths import _path
from ..sections.section import Config
from ..sources.merge import _merge
from ..sources.source import Source

_BAD_HOOKS = "hooks= takes a mapping of built-in keys to callables"


def _check_hook_mapping(
    hooks: Mapping[str, Callable[[Config], BaseModel]] | None,
    builtins: Iterable[type[BaseModel]],
) -> dict[str, Callable[[Config], BaseModel]]:
    """``hooks=`` as a dict, each key a built-in's and each value callable."""
    if hooks is None:
        return {}
    if not isinstance(hooks, Mapping):
        raise TypeError(_BAD_HOOKS)
    _check_hooks(hooks.keys(), "hooks=", builtins)
    for key, hook in hooks.items():
        if not callable(hook):
            raise TypeError(f"hooks[{key!r}] must be callable")
    return dict(hooks)


def _run_hooks(
    composition: _Composition,
    hooks: Mapping[str, Callable[[Config], BaseModel]],
    loaded: Config,
    builtins: Iterable[type[BaseModel]],
) -> tuple[dict[str, BaseModel], list[str]]:
    """Each hook's section, validated as its own class, and the errors of those that
    don't validate.

    The hooks run in built-in order, each given ``loaded``. A hook that raises
    propagates as it is. A field a result doesn't hold, as ``model_construct`` can
    leave one, is ``Field required``, whatever its default.
    """
    validated: dict[str, BaseModel] = {}
    lines: list[str] = []
    for key in (k for k in _builtin_keys(builtins) if k in hooks):
        holder = composition.held[key]
        result = hooks[key](loaded)
        if not isinstance(result, holder):
            raise TypeError(
                f"hooks[{key!r}] returned a {type(result).__qualname__}, "
                f"not an instance of {holder.__qualname__}"
            )
        cls = type(result)
        missing = [
            f"  {key}.{_path((_key(cls, name, info),), cls)} ({Source('hook')}): "
            "Field required"
            for name, info in cls.model_fields.items()
            if name not in vars(result)
        ]
        if missing:
            lines += missing
            continue
        try:
            validated[key] = cls.model_validate(_merge(result, {}))
        except ValidationError as exc:
            lines += [
                f"  {key}"
                + (f".{_path(error['loc'], cls)}" if error["loc"] else "")
                + f" ({Source('hook')}): {_message(error)}"
                for error in exc.errors(include_input=False, include_url=False)
            ]
    return validated, lines
