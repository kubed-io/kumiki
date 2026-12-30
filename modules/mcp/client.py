"""The calling client, from ``kubed.mcp.delivery``."""

from __future__ import annotations

import sys
from importlib import import_module

from .delivery.client import Client, Source, current  # noqa: F401  (re-exported)

__all__ = ["Client", "current"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".delivery.client", __package__)
