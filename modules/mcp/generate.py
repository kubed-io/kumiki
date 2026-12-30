"""``python -m kubed.mcp.generate``: ``kubed.mcp.docs`` holds it, and this runs it."""

from __future__ import annotations

import sys
from importlib import import_module

from .docs.generate import PROG, main

__all__ = ["PROG", "main"]

if __name__ == "__main__":
    sys.exit(main())

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".docs.generate", __package__)
