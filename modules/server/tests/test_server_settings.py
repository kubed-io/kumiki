"""The ``server`` section, on its own."""

from __future__ import annotations

import pytest

from kubed.config import Config, config, config_schema
from kubed.server import ServerSettings

pytestmark = pytest.mark.unit


def test_an_apps_section_of_the_same_name_changes_no_schemas_name() -> None:
    """Both are then called by their modules, and an app may have committed its schema."""
    ours = ServerSettings

    def twin() -> type[Config]:
        @config("mine")
        class ServerSettings(Config):
            url: str = "https://example.com"

        return ServerSettings

    schema = config_schema(ours, twin())
    assert schema["properties"]["server"]["$ref"] == (
        "#/$defs/kubed__mcp___builtins__ServerSettings"
    )
