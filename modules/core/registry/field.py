"""``Field``: says where an input of a command comes from."""

from __future__ import annotations

from typing import Any, Literal

UNSET: Any = object()
_OF_A_SETTING = {"file", "sensitive", "references"}


def Field(
    default: Any = UNSET,
    *,
    doc: str | None = None,
    env: str | Literal[False] | None = None,
    arg: str | Literal[False] | None = None,
    **kwargs: Any,
) -> Any:
    """Pydantic's ``Field``, with the places that a parameter has its value from:

        async def scale(name: Annotated[str, Field(arg="name")],
                        to: Annotated[int, Field(arg="-n --to", ge=0)] = 1): ...

    ``arg`` is a flag, or a name for a word in its place, and ``env`` an env var. The
    ``doc`` is what ``--help`` says. All else is pydantic's own."""
    from pydantic import Field as theirs

    if wrong := {"description", "json_schema_extra"} & kwargs.keys():
        raise TypeError(f"Field takes doc=, env= and arg=, and not {min(wrong)}=")
    extra = {n: each for n, each in (("env", env), ("arg", arg)) if each is not None}
    # What the type of a setting can have beside it, for who reads that.
    extra |= {n: kwargs.pop(n) for n in _OF_A_SETTING & kwargs.keys()}
    given = {} if default is UNSET else {"default": default}
    return theirs(**given, description=doc, json_schema_extra=extra or None, **kwargs)
