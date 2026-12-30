"""The component behind the probes, from ``kubed.mcp.serving``."""

from __future__ import annotations

import sys
from importlib import import_module

from .serving.health import HealthComponent

__all__ = ["HealthComponent"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".serving.health", __package__)
