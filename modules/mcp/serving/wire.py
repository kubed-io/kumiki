"""The standard input and output of the process, for MCP alone."""

from __future__ import annotations

import os
import sys
from contextlib import suppress
from typing import ClassVar

from kubed.core import SetupError
from kubed.core.settings.files import STDIN


class Wire:
    """Standard output is the protocol's. So once this is made, what anybody prints goes
    to standard error, whether by Python, by a library in C or by a process that the app
    starts, and nobody else reads the input.

    The SDK does it too, for as long as it serves. Whatever is printed while the server
    is built, or by what an app does after that, would still be in the protocol. So it
    stays like this until the process ends, and the client reads nothing but answers.
    """

    taken: ClassVar[bool] = False  # by any in this process

    @staticmethod
    def was_taken() -> SetupError:
        return SetupError(
            "MCP was served on standard input and output already, and the client "
            "that started this process is the only one that it can have"
        )

    def __init__(self) -> None:
        if Wire.taken:
            raise self.was_taken()
        # Python has none of its own when the process was started without one, and its
        # number can be a file of the event loop's by now.
        if sys.__stdin__ is None or sys.__stdout__ is None:
            raise SetupError(
                "MCP is served on standard input and output, and this process has none"
            )
        STDIN.taken_by("MCP")
        self.input, self.output = os.dup(0), os.dup(1)
        Wire.taken = True
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        os.dup2(2, 1)
        _flush()  # what was printed before this, and hasn't left yet

    def give_back(self) -> None:
        """For who found that there is nothing to serve."""
        Wire.taken = False
        STDIN.let_go()
        _flush()
        os.dup2(self.input, 0)
        os.dup2(self.output, 1)
        # Ours stay open: a thread that was left behind can still have them, and would
        # get whatever has their numbers next.


def _flush() -> None:
    with suppress(AttributeError, OSError, ValueError):  # it is None, gone or closed
        sys.stdout.flush()
