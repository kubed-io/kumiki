"""kubed-config: typed config, resolved one section at a time."""

from __future__ import annotations

from importlib.metadata import version

from .errors import ConfigError
from .keys import Flag, Found, Key, Setting, keys_schema
from .references import Resolver
from .schema import config_schema
from .sections import Config, Field, NoDecode, config
from .sources import ConfigFile, Source, unknown_keys

__version__ = version("kubed-config")

__all__ = [
    "Config",
    "ConfigError",
    "ConfigFile",
    "Field",
    "Flag",
    "Found",
    "Key",
    "NoDecode",
    "Resolver",
    "Setting",
    "Source",
    "config",
    "config_schema",
    "keys_schema",
    "unknown_keys",
]
