"""The prefix that a gateway puts on addresses, from ``kubed.mcp.delivery``."""

from __future__ import annotations

import sys
from importlib import import_module

from .delivery.gateway import SCHEMES, prefix, prefixed, unprefixed

__all__ = ["SCHEMES", "prefix", "prefixed", "unprefixed"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".delivery.gateway", __package__)
