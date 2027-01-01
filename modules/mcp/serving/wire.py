"""The standard input and output of the process, for MCP alone."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from kubed.core import SetupError


class Wire:
    """Standard output is the protocol's. So once this is made, what anybody prints goes
    to standard error, whether by Python, by a library in C or by a process that the app
    starts, and nobody else reads the input.

    The SDK does it too, for as long as it serves. Whatever is printed while the server
    is built and closed would still be in the middle of the protocol.
    """

    def __init__(self) -> None:
        # Python has none of its own when the process was started without one, and its
        # number can be a file of the event loop's by now.
        if sys.__stdin__ is None or sys.__stdout__ is None:
            raise SetupError(
                "MCP is served on standard input and output, and this process has none"
            )
        self.input, self.output = os.dup(0), os.dup(1)
        self.taken = True
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        os.dup2(2, 1)
        _flush()  # what was printed before this, and hasn't left yet

    def give_back(self) -> None:
        if not self.taken:
            return
        self.taken = False
        _flush()
        os.dup2(self.input, 0)
        os.dup2(self.output, 1)
        # Ours stay open: a thread that was left behind can still have them, and would
        # get whatever has their numbers next.


@contextmanager
def taken() -> Iterator[Wire]:
    wire = Wire()
    try:
        yield wire
    finally:
        wire.give_back()


def _flush() -> None:
    with suppress(AttributeError, OSError, ValueError):  # it is None, gone or closed
        sys.stdout.flush()
