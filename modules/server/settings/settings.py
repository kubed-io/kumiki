"""The ``server`` section: what a server listens on, and how long its stop may take."""

from __future__ import annotations

from kubed.config import Config, Field, config

__all__ = ["ServerSettings"]


@config("server")
class ServerSettings(Config):
    """What an HTTP transport serves with: ``QuickMCP.run()`` reads it off stdio.

    A server changes a default by subclassing it, marked ``@config("server")``, and
    restates ``Field(default, env=..., arg=...)`` on each field it changes: a field
    redefined without its names is refused. A server that serves its own OpenAPI
    document restates ``openapi = Field(False, env="OPENAPI", arg="--openapi")``.
    """

    # What a config schema calls this class when another section shares its name, so not
    # this module's own.
    __module__ = "kubed.mcp._builtins"

    host: str = Field(
        "127.0.0.1",
        doc="The address an HTTP transport listens on.",
        env="HOST",
        arg="--host",
    )
    port: int = Field(
        8000,
        doc="The port an HTTP transport listens on.",
        env="PORT",
        arg="--port",
    )
    graceful_timeout: float = Field(
        15,
        ge=0,
        doc=(
            "Seconds in-flight HTTP requests get to finish when the server stops; "
            "a stop by signal ends listen streams at once, a programmatic stop waits "
            "up to graceful_timeout for them. stdio doesn't read it."
        ),
        env="GRACEFUL_TIMEOUT",
        arg="--graceful-timeout",
    )
    openapi: bool = Field(
        True,
        doc="Whether the server serves its OpenAPI document and config schema.",
        env="OPENAPI",
        arg="--openapi",
    )
