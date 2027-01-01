"""What importing ``kubed.mcp`` loads, and the names that are there without it."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


def _run(code: str) -> None:
    """``code`` in a new interpreter, as another test may have imported them here."""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr


def test_the_import_loads_no_pydantic_and_no_other_file() -> None:
    _run(
        "import sys\n"
        "import kubed.mcp\n"
        "bad = [m for m in sys.modules\n"
        "       if m.split('.')[0] in ('pydantic', 'pydantic_core', 'yaml', 'fastmcp')\n"
        "       or (m.startswith('kubed.') and m != 'kubed.mcp')]\n"
        "assert not bad, bad"
    )


@pytest.mark.parametrize(
    "name",
    [
        "components.builtins.StoreSettings",
        "components.components.Component",
        "logs.LoggingSettings",
        "redis.RedisSettings",
        "settings.config.load_config",
        "telemetry.TelemetrySettings",
    ],
)
def test_a_module_is_an_attribute_after_the_import_alone(name: str) -> None:
    last = name.rsplit(".", 1)[-1]
    _run(f"import kubed.mcp\nassert kubed.mcp.{name} is getattr(kubed.mcp, {last!r})")


def test_a_star_import_gives_every_public_name() -> None:
    _run(
        "import kubed.mcp\n"
        "got = {}\n"
        "exec('from kubed.mcp import *', got)\n"
        "assert set(kubed.mcp.__all__) <= set(got)\n"
        "assert all(got[n] is getattr(kubed.mcp, n) for n in kubed.mcp.__all__)"
    )


def test_a_patched_name_is_given_and_put_back() -> None:
    _run(
        "from unittest import mock\n"
        "import kubed.mcp\n"
        "from kubed.mcp.settings.config import load_config\n"
        "with mock.patch('kubed.mcp.load_config') as fake:\n"
        "    from kubed.mcp import load_config as given\n"
        "    assert given is fake\n"
        "assert kubed.mcp.load_config is load_config"
    )
