"""The env var and flag of a setting that states none, from its place in the config."""

from __future__ import annotations

from collections.abc import Sequence

from ..errors.errors import _SectionError
from ..plain.names import _default_arg, _default_env, _why_taken
from .items import _Item


def _with_default_names(items: Sequence[_Item]) -> tuple[_Item, ...]:
    """The items, each leaf with a default name for the env var or flag it lacks.

    A setting under an alias that isn't a plain string gets none, as it can't state one
    either: there is no one key to write its value under. Nor does a model, whose own
    fields have theirs.

    Raises:
        TypeError: A default name is one that something else sets.
    """
    unwritable = [
        item.loc
        for item in items
        if not isinstance(item.info.validation_alias, (str, type(None)))
    ]
    named: list[_Item] = []
    for item in items:
        if item.leaf and not any(item.loc[: len(at)] == at for at in unwritable):
            env, arg = item.env, item.arg
            if env is None and "env" not in item.off:
                env = _default_env(item.loc)
                if why := _why_taken("env", env):
                    raise _SectionError(f"{item.path}: {why}")
            if arg is None and "arg" not in item.off and item.word is None:
                arg = _default_arg(item.loc)
                if why := _why_taken("arg", arg):
                    raise _SectionError(f"{item.path}: {why}")
            by_default = item.env is None
            item = item._replace(env=env, arg=arg, env_by_default=by_default)
        named.append(item)
    return tuple(named)
