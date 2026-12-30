"""``python -m kubed.mcp.generate``: ``kubed.mcp.docs`` holds it, and this runs it."""

from __future__ import annotations

import sys

from .docs.generate import PROG, main

__all__ = ["PROG", "main"]

if __name__ == "__main__":
    sys.exit(main())
