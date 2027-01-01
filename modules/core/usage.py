"""What ``--help`` says: of the command that the words lead to, and of no other.

The line is followed word by word, as far as there are commands of that name. Nothing is
run for it: no hook is called and nothing is built, since the names, the signatures and
the docstrings say all of it. Only what the words lead to is imported.
"""

from __future__ import annotations

import enum
import inspect
import typing
from collections.abc import Iterable, Iterator
from typing import Annotated, Any

from .registry.inputs import Arguments, Input
from .registry.running import Command
from .registry.symbols import Label


async def usage(
    container: Any, program: str, words: Iterable[str]
) -> tuple[str, str | None]:
    """The help for ``words``, and the one of them that leads nowhere, if there is one.

    It ends at the last word that has a name. What comes after the name of a command is
    for that command, and isn't looked at.
    """
    line, path, name = Arguments(list(words)), [], ""
    names, keys = container.names(Command), container.meanings.keys
    while True:
        keys.lift(line)  # wherever they stand. A command may have brought more
        if path:
            for _, inputs in path[-1].takes():
                line.read(name, [each for each in inputs if each.flags])
        word = next((each for each in line.left if not each.startswith("-")), "")
        deeper = f"{name} {word}".strip()
        if not word or deeper not in names:
            break
        line.left.remove(word)
        name = deeper
        path.append(await container.get(Command, name))  # which builds nothing
    below = _next_words(names, name)
    takes_it = bool(path) and path[-1].takes_words
    lost = word if word and below and not takes_it else None
    full = {word: f"{name} {word}".strip() for word in below}
    commands = [(word, await _summary(container, full[word])) for word in below]
    return "\n".join(_said(program, name, path, commands, keys.inputs())), lost


async def _summary(container: Any, name: str) -> str:
    """The first sentence of what the command ``name`` says of itself, or nothing when
    it isn't imported yet: a list of commands is no reason to import them all."""
    if not container.meanings.is_imported(Annotated[Command, Label(name)]):
        return ""
    doc = (await container.get(Command, name)).doc
    first = " ".join(doc.partition("\n\n")[0].split())
    return first.partition(". ")[0].removesuffix(".")


def _next_words(names: Iterable[str], name: str) -> list[str]:
    """The words that can come after ``name``, each once."""
    start = f"{name} ".lstrip()
    after = (e.removeprefix(start) for e in names if e != name and e.startswith(start))
    return list(dict.fromkeys(each.split()[0] for each in after))


def _said(
    program: str,
    name: str,
    path: list[Command],
    commands: list[tuple[str, str]],
    of_keys: list[Input],
) -> Iterator[str]:
    leaf = path[-1] if path else None
    own = leaf.own_inputs() if leaf else []
    takes = [inputs for each in reversed(path) for _, inputs in each.takes()]
    every = {each.flags: each for inputs in takes for each in inputs if each.flags}
    mine = {each.flags for each in own}
    shared = [each for flags, each in every.items() if flags not in mine]
    places = [each for each in own if not each.flags]
    flags = [each for each in own if each.flags]
    everywhere = [each for each in of_keys if each.flags not in every]
    usual = [each.said + ("..." if each.many else "") for each in places]
    rest = ["<command>"] if commands else []
    ends = ["[flags]"] if flags or shared or everywhere else []
    yield " ".join(["usage:", program, *name.split(), *usual, *rest, *ends])
    if leaf and leaf.doc:
        yield f"\n{leaf.doc}"
    yield from _table("commands", commands)
    yield from _table("arguments", map(_row, places))
    yield from _table("flags", map(_row, flags))
    yield from _table("shared flags", map(_row, shared))
    yield from _table("global flags", map(_row, everywhere))


def _table(title: str, rows: Iterable[tuple[str, str]]) -> Iterator[str]:
    rows = list(rows)
    if rows:
        yield f"\n{title}:"
        width = max(len(name) for name, _ in rows)
        for name, text in rows:
            yield f"  {name.ljust(width)}  {text}".rstrip()


def _row(each: Input) -> tuple[str, str]:
    """An input as it is typed, and what it is for."""
    name = ", ".join(each.flags) or each.said
    if each.shape is bool:
        if each.default is True:  # so it is there to be turned off
            name = f"--no-{each.flags[-1].removeprefix('--')}" if each.flags else name
    elif each.flags:
        name = f"{name} {_kind(each.shape)}"
    notes = []
    if each.env:
        notes.append(f"env {each.env}")
    if each.default is inspect.Parameter.empty:
        notes.append("required")
    elif not (isinstance(each.default, bool) or each.default in _NOTHING):
        notes.append(f"default {getattr(each.default, 'value', each.default)}")
    return name, " ".join([each.doc, f"[{', '.join(notes)}]" if notes else ""]).strip()


_NOTHING = (None, "", [], (), {}, set(), frozenset())


def _kind(shape: Any) -> str:
    """What to write for a value of the type ``shape``."""
    if typing.get_origin(shape) is typing.Literal:
        return "|".join(map(str, typing.get_args(shape)))
    if inspect.isclass(shape) and issubclass(shape, enum.Enum):
        return "|".join(str(each.value) for each in shape)
    if typing.get_origin(shape) in (list, tuple, set):
        return f"{_kind(next(iter(typing.get_args(shape)), str))}..."
    if hasattr(shape, "get_secret_value"):
        return "SECRET"
    plain = {str: "TEXT", int: "NUMBER", float: "NUMBER"}
    return plain.get(shape, getattr(shape, "__name__", "VALUE").upper())
