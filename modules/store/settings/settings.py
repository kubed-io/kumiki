"""The ``store`` section."""

from __future__ import annotations

from pydantic import field_validator

from kubed.config import Config, Field, config


@config("store")
class StoreSettings(Config):
    """Which engine the server's ``Store`` keeps its values on, and under what prefix.

    ``memory`` keeps them in the process; ``redis`` keeps them on the server the
    ``redis`` section names. Both need ``kubed-mcp[store]``. The store is built when a
    tool asks for it, and at start-up on ``redis``, so an unreachable server fails the
    boot.
    """

    engine: str = Field(
        "memory",
        doc="The store's engine, by name: memory or redis.",
        env="STORE_ENGINE",
        arg="--store-engine",
    )
    prefix: str | None = Field(
        None,
        min_length=1,
        doc="The prefix of every key the store writes; the server's name when unset.",
        env="STORE_PREFIX",
        arg="--store-prefix",
    )

    @field_validator("engine", mode="after")
    @classmethod
    def _known_engine(cls, value: str) -> str:
        """A name the group ``stores.mcp.kubed.io`` holds, read without importing an
        engine. A stale install is a ``ValueError`` the config layer names the field
        of."""
        from .. import engines

        try:
            names = engines.STORES.names
        except RuntimeError as error:
            raise ValueError(str(error)) from None
        if value not in names:
            raise ValueError(f"unknown engine {value!r}; use {' or '.join(names)}")
        return value
