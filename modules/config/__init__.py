"""kubed-config: typed config, resolved one section at a time.

Each public name is imported on first use, so a folder under this
can be used without pydantic, as ``masking`` is.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .errors import ConfigError
    from .keys import Found, Key, Merged, keys_schema
    from .plain.parts import Part
    from .references import Reference, Resolver, reference_of
    from .schema import config_schema
    from .sections import Config, Field, NoDecode, Reader, config
    from .sources import ConfigFile, Source, unknown_keys

__version__: str

__all__ = [
    "Config",
    "ConfigError",
    "ConfigFile",
    "Field",
    "Found",
    "Key",
    "Merged",
    "NoDecode",
    "Part",
    "Reader",
    "Reference",
    "Resolver",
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
    **dict.fromkeys(("Found", "Key", "Merged", "keys_schema"), "keys"),
    "Part": "plain.parts",
    **dict.fromkeys(("Reference", "Resolver", "reference_of"), "references"),
    "config_schema": "schema",
    **dict.fromkeys(("Config", "Field", "NoDecode", "Reader", "config"), "sections"),
    **dict.fromkeys(("ConfigFile", "Source", "unknown_keys"), "sources"),
}


def __getattr__(name: str):
    if name == "__version__":  # which takes longer to find out than this to import
        from importlib.metadata import version

        globals()[name] = value = version("kubed-config")
        return value
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{_HOMES[name]}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
