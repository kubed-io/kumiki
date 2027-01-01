"""The env var and the flag of a setting that states none, from its place."""

from __future__ import annotations

import re
from collections.abc import Sequence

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
# The names that are read for the config file itself.
_RESERVED = {"env": "CONFIG_FILE", "arg": "--config-file"}


def _default_env(loc: Sequence[str]) -> str:
    return "_".join(re.sub(r"\W", "_", part) for part in loc).upper()


def _default_arg(loc: Sequence[str]) -> str:
    return "--" + "-".join(re.sub(r"[\W_]", "-", part) for part in loc)


def _why_taken(kind: str, name: str) -> str | None:
    """What else has the default ``name``, an ``env`` or an ``arg``. None when it is
    free."""
    if kind == "env" and name in _SYSTEM_ENV:
        why = "the system or a shell sets"
    elif name == _RESERVED[kind]:
        why = "names the config file"
    else:
        return None
    return f"its default name would be {name}, which {why}: state another with {kind}="
