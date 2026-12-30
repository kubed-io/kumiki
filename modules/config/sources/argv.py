"""Reading flags. ``argparse`` never prints or exits here."""

from __future__ import annotations

import argparse
import re
import typing
from collections.abc import Sequence
from collections.abc import Set as AbstractSet

from ..sections.items import _Item
from ..sections.names import _FLAG, _RESERVED
from .source import Source


class _ArgvError(Exception):
    """What argparse would have printed before exiting."""


class _Parser(argparse.ArgumentParser):
    """An ``ArgumentParser`` that raises where argparse would exit."""

    def error(self, message: str) -> typing.NoReturn:
        raise _ArgvError(message)


_POSITIONAL = "  the arguments (arg): no item takes a positional argument, got {}; {}"


def _flag_in(token: str) -> str | None:
    """A token's text up to any ``=`` when that has a flag's shape, else ``None``.

    A flag holds no space either, so a token argparse kept whole is cut there too.
    """
    flag = re.split(r"[=\s]", token, maxsplit=1)[0]
    return flag if _FLAG.fullmatch(flag) else None


def _read_argv(
    items: Sequence[_Item],
    argv: Sequence[str],
    commands: AbstractSet[str] = frozenset(),
) -> tuple[dict[int, str], str | None, list[str], bool]:
    """Parse ``argv`` into each item's raw flag value, by item index.

    Returns the values, the ``--config-file`` value, the argv errors and whether
    argparse itself failed. A leftover with a flag's shape up to any ``=`` is an
    unknown flag, reported by that text. Without an ``=``, the token after it is its
    value when that has no flag's shape, even one starting with ``-``, and is never
    shown. Every other leftover, a short flag or a bare ``-`` included, is counted
    with the positionals and never quoted. So is every token after a bare ``--``,
    which argparse never sees, whatever its version does with one.
    """
    argv = list(argv)
    end = argv.index("--") if "--" in argv else len(argv)
    argv, after = argv[:end], argv[end + 1 :]
    parser = _Parser(
        prog="server",  # never read from sys.argv
        add_help=False,
        allow_abbrev=False,
        argument_default=argparse.SUPPRESS,
    )
    for index, item in enumerate(items):
        if item.arg is not None:
            parser.add_argument(item.arg, dest=f"item{index}")
    parser.add_argument(_RESERVED["arg"], dest="config_file")
    try:
        parsed, extras = parser.parse_known_args(argv)
    except _ArgvError as exc:
        return {}, None, [f"  the arguments ({Source('arg')}): {exc}"], True

    found = vars(parsed)
    values = {
        index: found[f"item{index}"]
        for index in range(len(items))
        if f"item{index}" in found
    }
    errors: list[str] = []
    positionals = len(after)
    hint = "a server passes argv=sys.argv[1:]"
    at = 0
    while at < len(extras):
        token = extras[at]
        at += 1
        flag = _flag_in(token)
        if flag is None:
            positionals += 1
            # Only registered command names can be shown, never a flag's value or
            # anything after --. Both have already been set aside.
            if token in commands:
                hint = f"{token} is a command: put it first"
            continue
        errors.append(
            f"  the arguments ({Source('arg', flag)}): no item takes this flag"
        )
        if "=" not in token and at < len(extras) and _flag_in(extras[at]) is None:
            at += 1  # its value, never shown
    if positionals:
        errors.append(_POSITIONAL.format(positionals, hint))
    return values, found.get("config_file"), errors, False
