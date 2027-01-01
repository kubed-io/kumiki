"""``schema``: prints the JSON Schema of the app's config file."""

from __future__ import annotations

from typing import Any

from ..container.container import Container
from ..registry.running import command


@command
def schema(container: Container) -> dict[str, Any]:
    """Prints the JSON Schema of the config file.

    It has every key of the app and of its plugins. An editor checks the file by it when
    the file names it under $schema. No value is read for it, and nothing is opened.
    """
    return container.meanings.keys.schema()
