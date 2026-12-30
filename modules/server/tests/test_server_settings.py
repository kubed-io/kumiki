"""The ``server`` section, on its own."""

from __future__ import annotations

import pytest

from kubed.config import config_schema
from kubed.server import ServerSettings

pytestmark = pytest.mark.unit


def test_the_section_is_in_a_schema_with_its_defaults() -> None:
    schema = config_schema(ServerSettings)
    fields = schema["$defs"]["ServerSettings"]["properties"]
    assert schema["properties"]["server"]["$ref"] == "#/$defs/ServerSettings"
    assert fields["host"]["default"] == "127.0.0.1"
    assert fields["port"]["default"] == 8000
