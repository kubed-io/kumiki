"""kubed-core: the container, and the interfaces that modules fill.

Each public name but ``__version__`` is imported on first use, so importing
``kubed.core``, or a folder under it, loads only what is used.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kubed.config import Field

    from .app import (
        App,
        CommandEnded,
        CommandStarting,
        Exit,
    )
    from .background import Background
    from .container import Container
    from .errors import (
        Conflict,
        Denied,
        Invalid,
        KubedError,
        NotFound,
        SetupError,
        Unavailable,
        known,
    )
    from .extensions import Group, Implementations
    from .interfaces import ConfigService, Parser, Setting, Worker
    from .logs.loggers import hold, quiet
    from .logs.section import Logging
    from .modules import Modules
    from .principal import Principal, acting_as
    from .registry import (
        SESSION,
        SINGLETON,
        TRANSIENT,
        AppArguments,
        Arguments,
        Client,
        Command,
        Host,
        KubedModule,
        Label,
        Recipe,
        Reference,
        References,
        after,
        before,
        client,
        command,
        commands,
        each,
        hook,
        move,
        name_of,
        place_of,
        provide,
        record,
        reference,
        remove,
        service,
        trait_of,
        traits,
        worker,
        wrap,
    )
    from .registry.access import public, requires
    from .registry.parsers import parser
    from .resources import Connection, ConnectionProvider, Connections
    from .run import Run
    from .serving import (
        Checks,
        Clients,
        Health,
        Live,
        Parsers,
        Ready,
        RoundEnded,
        RoundStarting,
        Started,
        Workers,
    )
    from .settings.definition import setting
    from .settings.files import file
    from .settings.secret import SecretStr

__version__ = version("kubed-core")

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "App",
    "AppArguments",
    "Arguments",
    "Background",
    "Checks",
    "Client",
    "Clients",
    "Command",
    "CommandEnded",
    "CommandStarting",
    "ConfigService",
    "Conflict",
    "Connection",
    "ConnectionProvider",
    "Connections",
    "Container",
    "Denied",
    "Exit",
    "Field",
    "Group",
    "Health",
    "Host",
    "Implementations",
    "Invalid",
    "KubedError",
    "KubedModule",
    "Label",
    "Live",
    "Logging",
    "Modules",
    "NotFound",
    "Parser",
    "Parsers",
    "Principal",
    "Ready",
    "Recipe",
    "Reference",
    "References",
    "RoundEnded",
    "RoundStarting",
    "Run",
    "SecretStr",
    "Setting",
    "SetupError",
    "Started",
    "Unavailable",
    "Worker",
    "Workers",
    "acting_as",
    "after",
    "before",
    "client",
    "command",
    "commands",
    "each",
    "file",
    "hold",
    "hook",
    "known",
    "move",
    "name_of",
    "parser",
    "place_of",
    "provide",
    "public",
    "quiet",
    "record",
    "reference",
    "remove",
    "requires",
    "service",
    "setting",
    "trait_of",
    "traits",
    "worker",
    "wrap",
]

_ERRORS = (
    "Conflict",
    "Denied",
    "Invalid",
    "KubedError",
    "NotFound",
    "SetupError",
    "Unavailable",
    "known",
)

# The folder or the file each name is in.
_HOMES = {
    **dict.fromkeys(__all__, "registry"),
    **dict.fromkeys(("App", "CommandEnded", "CommandStarting", "Exit"), "app"),
    **dict.fromkeys(("Checks", "Live", "Ready", "Started"), "serving"),
    **dict.fromkeys(("Clients", "Health", "Parsers"), "serving"),
    **dict.fromkeys(("RoundEnded", "RoundStarting", "Workers"), "serving"),
    "Background": "background",
    "Modules": "modules",
    **dict.fromkeys(("Principal", "acting_as"), "principal"),
    **dict.fromkeys(("public", "requires"), "registry.access"),
    "parser": "registry.parsers",
    "Run": "run",
    "setting": "settings.definition",
    "file": "settings.files",
    "Setting": "settings",
    "SecretStr": "settings.secret",
    **dict.fromkeys(("ConfigService", "Parser", "Worker"), "interfaces"),
    "Logging": "logs.section",
    **dict.fromkeys(("hold", "quiet"), "logs.loggers"),
    **dict.fromkeys(_ERRORS, "errors"),
    "Container": "container",
    **dict.fromkeys(("Group", "Implementations"), "extensions"),
    **dict.fromkeys(("Connection", "ConnectionProvider", "Connections"), "resources"),
    "Field": "kubed.config",
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    home = _HOMES[name]
    home = home if home.startswith("kubed.") else f"{__name__}.{home}"
    value = getattr(import_module(home), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
