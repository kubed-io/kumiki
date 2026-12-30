"""``python -m kubed.mcp.docs``: write or check a server's wiki pages."""

from __future__ import annotations

import sys

from .docs import main

if __name__ == "__main__":
    sys.exit(main())
