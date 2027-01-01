"""kubed-config: typed config, resolved one section at a time.

Each public name but ``__version__`` is imported on first use, so a folder under this
can be used without pydantic, as ``masking`` is.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .errors import ConfigError
    from .keys import Flag, Found, Key, Merged, Setting, keys_schema
    from .references import Reference, Resolver, reference_of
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
    "Merged",
    "NoDecode",
    "Reference",
    "Resolver",
    "Setting",
    "Source",
    "config",
    "config_schema",
    "keys_schema",
    "reference_of",
    "unknown_keys",
]

# The folder each name is in.
_HOMES = {
    "ConfigError": "errors",
    **dict.fromkeys(
        ("Flag", "Found", "Key", "Merged", "Setting", "keys_schema"), "keys"
    ),
    **dict.fromkeys(("Reference", "Resolver", "reference_of"), "references"),
    "config_schema": "schema",
    **dict.fromkeys(("Config", "Field", "NoDecode", "config"), "sections"),
    **dict.fromkeys(("ConfigFile", "Source", "unknown_keys"), "sources"),
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{_HOMES[name]}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
