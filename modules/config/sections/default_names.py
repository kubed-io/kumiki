"""The env var and flag of a setting that states none, from its place in the config."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..errors.errors import _SectionError
from .items import _Item
from .names import _RESERVED

# What a login, a shell, a terminal or the system sets by itself, so a setting that
# happened to have such a default name would get a value that nobody gave it. From
# POSIX, the manuals of bash, zsh and tcsh, and what Windows sets for each process.
_SYSTEM_ENV = frozenset(
    """
    PATH HOME USER LOGNAME SHELL SHLVL PWD OLDPWD MAIL MANPATH TZ LANG LANGUAGE LC_ALL
    LC_CTYPE TERM COLORTERM COLUMNS LINES DISPLAY TMPDIR TMP TEMP EDITOR VISUAL PAGER
    HOSTNAME HOST HOSTTYPE MACHTYPE OSTYPE VENDOR GROUP
    OS USERNAME USERDOMAIN USERPROFILE COMPUTERNAME HOMEDRIVE HOMEPATH APPDATA
    LOCALAPPDATA PROGRAMDATA PROGRAMFILES PUBLIC PROMPT COMSPEC PATHEXT SYSTEMDRIVE
    SYSTEMROOT WINDIR SESSIONNAME
    """.split()  # noqa: SIM905 - one name a line would be fifty lines
)


def _default_env(loc: Sequence[str]) -> str:
    return "_".join(re.sub(r"\W", "_", part) for part in loc).upper()


def _default_arg(loc: Sequence[str]) -> str:
    return "--" + "-".join(re.sub(r"[\W_]", "-", part) for part in loc)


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
                if env in _SYSTEM_ENV:
                    raise _taken(item, "env", env, "the system or a shell sets")
                if env == _RESERVED["env"]:
                    raise _taken(item, "env", env, "names the config file")
            if arg is None and "arg" not in item.off and item.word is None:
                arg = _default_arg(item.loc)
                if arg == _RESERVED["arg"]:
                    raise _taken(item, "arg", arg, "names the config file")
            by_default = item.env is None
            item = item._replace(env=env, arg=arg, env_by_default=by_default)
        named.append(item)
    return tuple(named)


def _taken(item: _Item, keyword: str, name: str, why: str) -> _SectionError:
    return _SectionError(
        f"{item.path}: its default name would be {name}, which {why}: state "
        f"another with {keyword}="
    )
