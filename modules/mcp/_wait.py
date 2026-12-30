"""The wait on a resource, from ``kubed.mcp.resources``: apps import it from here."""

from __future__ import annotations

import sys
from importlib import import_module

from .resources.wait import WAIT_SOURCE, duration, unshared, until, wait_value

__all__ = ["WAIT_SOURCE", "duration", "unshared", "until", "wait_value"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".resources.wait", __package__)
