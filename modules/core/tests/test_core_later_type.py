"""Whether a class is that of a key is told without loading the key's own."""

from __future__ import annotations

import subprocess
import sys

import pytest

from kubed.core import App, KubedError

pytestmark = pytest.mark.unit

LATER = """
from kubed.core import App, command, later
from kubed.core import Setting
def load():
    from section import Broker
    return Broker
later("broker", (Setting("broker.url", str, "URL", "--url", "Where.", "none"),), load)
"""
SECTION = """
from kubed.core import Config, Field
class Broker(Config):
    url: str = Field("none", env="URL", arg="--url")
"""


def test_a_command_that_needs_a_plain_class_loads_no_section() -> None:
    code = f"""{LATER}
import sys
class Station: ...
@command
def show(station: Station): ...
assert App("a", version="1", autoload=False).run("show") == 0
assert "pydantic" not in sys.modules
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_who_asks_by_the_class_of_a_section_is_told_its_key(written) -> None:
    written.load("section", SECTION)
    written.load(
        "acme.main",
        LATER + "from section import Broker\n@command\ndef show(it: Broker): ...\n",
    )
    with pytest.raises(KubedError, match=r"is a config key. Ask for it as broker"):
        App("acme", file="acme.main", version="1", autoload=False).run("show")
