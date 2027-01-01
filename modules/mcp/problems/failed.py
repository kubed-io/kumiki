"""The table from a kind of error to its answer, and what looks an error up in it.

It is done around the function, and not in a middleware: FastMCP writes its line before
any of those sees the error, with the URI that was sent, and would say what a bug says.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, NamedTuple

from fastmcp.exceptions import (
    DisabledError,
    FastMCPError,
    NotFoundError,
    PromptError,
    ResourceError,
    ToolError,
    ValidationError,
    to_mcp_error,
)
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS, MISSING_REQUIRED_CLIENT_CAPABILITY
from pydantic import ValidationError as WrongArguments

from kubed.core.errors import (
    Conflict,
    Denied,
    Invalid,
    KubedError,
    NotFound,
    SetupError,
    Unavailable,
    known,
    level_of,
)
from mcp.shared.exceptions import MCPError

log = logging.getLogger("kubed.mcp")

NOTHING = "It failed, and why is in the server's log"

# What FastMCP says of an argument, up to where it quotes what was sent.
_QUOTES = re.compile(r"Invalid \w+ value for \w+|Could not convert argument '[^']+'")


class Row(NamedTuple):
    number: int  # of the protocol, for what isn't a tool
    level: int
    said: bool = True


UNSAID = Row(INTERNAL_ERROR, logging.ERROR, said=False)

ANSWERS: Mapping[type[KubedError], Row] = {
    Invalid: Row(INVALID_PARAMS, logging.DEBUG),
    NotFound: Row(INVALID_PARAMS, logging.DEBUG),
    Conflict: Row(INTERNAL_ERROR, logging.DEBUG),
    Denied: Row(INTERNAL_ERROR, logging.DEBUG),
    Unavailable: Row(INTERNAL_ERROR, logging.ERROR),
    SetupError: UNSAID,
    KubedError: Row(INTERNAL_ERROR, logging.ERROR),
}


class Failed(ToolError, ResourceError, PromptError):
    """What a client may have of an error, once that is in the log. It is each of
    FastMCP's, for whoever calls a tool from another one and catches that."""

    def __init__(
        self,
        said: str = NOTHING,
        number: int = INTERNAL_ERROR,
        data: Any = None,
        *,
        protocol: bool = False,
    ) -> None:
        super().__init__(said, log_level=logging.DEBUG)  # of the line of FastMCP's own
        self.number, self.data = number, data
        self.protocol = protocol  # an error of the protocol, for a tool too


@contextmanager
def answered(
    asked: str, *, tool: bool = False, outside: bool = False
) -> Iterator[None]:
    """Has whatever is raised in it come out as ``Failed``. ``asked`` is what the log
    calls it: a tool's name, or a URI as it was written and never as it was sent.
    ``outside`` is around FastMCP's own work on the arguments and on what came back."""
    try:
        yield
    except Failed:
        raise
    except Exception as error:
        raise _failed(error, asked, tool, outside) from error


def failure(error: Exception, asked: str) -> Failed:
    """``answered``, for who has the error in hand: what to raise in its place."""
    return error if isinstance(error, Failed) else _failed(error, asked, False, False)


def _failed(error: Exception, asked: str, tool: bool, outside: bool) -> Failed:
    if outside:
        if isinstance(error, MCPError):  # its time was up, and FastMCP has logged that
            return Failed(str(error))
        if isinstance(error, (ValidationError, WrongArguments)):
            return _wrong(error, asked)
        error = _beneath(error)
    if not getattr(error, "building", None):
        if isinstance(error, MCPError):
            if answer := _of_the_protocol(error, asked, tool):
                return answer
        elif isinstance(error, (FastMCPError, NotFoundError, DisabledError)):
            return _as_they_said(error, asked)
    return _looked_up(error, asked)


def _looked_up(error: Exception, asked: str) -> Failed:
    """By its kind. What failed while something shared was built is never their fault
    (RULE-60), so nothing is said of it, nor of several that are of different kinds."""
    foreseen = known(error)
    rows = {_kind(each) for each in foreseen}
    alone = len(rows) == 1 and not any(each.building for each in foreseen)
    row = ANSWERS[rows.pop()] if alone else UNSAID
    level = max((level_of(each, row.level) for each in foreseen), default=row.level)
    log.log(level, "%s failed", asked, exc_info=error)
    if not row.said:
        return Failed()
    # One without a message says the name of its class, which is for the log.
    said = [str(each) for each in foreseen if str(each) != type(each).__name__]
    code, *others = {each.code for each in foreseen}
    text = "; ".join(dict.fromkeys(said)) or f"It failed: {code}"
    return Failed(text, row.number, None if others else {"code": code})


def _kind(error: KubedError) -> type[KubedError]:
    return next(each for each in type(error).__mro__ if each in ANSWERS)


def _as_they_said(error: Exception, asked: str) -> Failed:
    """One of FastMCP's that an author raised, whose text is meant for the client."""
    level = getattr(error, "log_level", logging.ERROR)
    log.log(level, "%s failed: %s", asked, error, exc_info=error.__cause__)
    return Failed(str(error), to_mcp_error(error).error.code)


def _of_the_protocol(error: MCPError, asked: str, tool: bool) -> Failed | None:
    """One that says which answer of the protocol it is. Under a tool it is most often
    how a call to another server went, and then it is a bug as any other. A client that
    lacks what the tool needs has to hear of it in that form (SEP-2575)."""
    lacks = error.error.code == MISSING_REQUIRED_CLIENT_CAPABILITY
    if tool and not lacks:
        return None
    level = logging.DEBUG if lacks else logging.ERROR
    log.log(level, "%s failed: %s", asked, error, exc_info=error.__cause__)
    return Failed(str(error), error.error.code, error.error.data, protocol=True)


def _wrong(error: ValidationError | WrongArguments, asked: str) -> Failed:
    """Arguments that don't fit: where, and what is wrong, as over HTTP, and not what
    was sent. That is cut off where FastMCP has read a text by itself."""
    cause = error if isinstance(error, WrongArguments) else error.__cause__
    its_own = _QUOTES.match(text := str(error))
    said, kinds = its_own.group() if its_own else text, ""
    if isinstance(cause, WrongArguments):
        wrong = cause.errors(include_url=False, include_context=False)
        said = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in wrong)
        kinds = f" ({', '.join(sorted({e['type'] for e in wrong}))})"
    log.warning("%s was given wrong arguments%s", asked, kinds)
    return Failed(said, INVALID_PARAMS, {"code": Invalid.code})


def _beneath(error: Exception) -> Exception:
    """What FastMCP has wrapped in an error of its own: what one of its ``Depends`` or a
    validator of an argument raised."""
    ours = (RuntimeError, "Failed to resolve"), (PromptError, "Could not convert")
    wrapped = any(type(error) is k and str(error).startswith(t) for k, t in ours)
    cause = error.__cause__
    return cause if wrapped and isinstance(cause, Exception) else error
