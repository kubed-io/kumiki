"""kubed-config: typed config, resolved one section at a time."""

from __future__ import annotations

from importlib.metadata import version

from .errors import ConfigError
from .schema import config_schema
from .sections import Config, Field, NoDecode, config
from .sources import Source

__version__ = version("kubed-config")

__all__ = [
    "Config",
    "ConfigError",
    "Field",
    "NoDecode",
    "Source",
    "config",
    "config_schema",
]
