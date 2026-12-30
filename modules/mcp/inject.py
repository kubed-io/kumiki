"""``Inject`` and ``lookup``, from ``kubed.mcp.container``."""

from __future__ import annotations

import sys
from importlib import import_module

from .container.inject import Inject, lookup

__all__ = ["Inject", "lookup"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".container.inject", __package__)
