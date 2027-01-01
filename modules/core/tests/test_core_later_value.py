"""A key of one value that is declared without loading pydantic."""

from __future__ import annotations

import subprocess
import sys

import pytest
from app_ends import again

from kubed.core import App, KubedError

pytestmark = pytest.mark.unit

MAIN = """
from typing import Literal
from kubed.core import Property, Setting, command, later
later("way", (
    Setting("way", Literal["in", "out"] | None, "A_WAY", "--a-way", "Which.", None),
))
later("must", (Setting("must", str, "MUST", "--must", "It.", None, required=True),))
@command
def idle(): ...
@command
def show(way: Property[str | None]): return str(way)
@command
def need(must: Property[str]): return must
"""


def test_it_is_a_key_like_any_other(written, capsys, monkeypatch):
    written.load("acme.main", MAIN)
    app = App("acme", file="acme.main", version="1")
    assert app.run("show") == 0
    monkeypatch.setenv("A_WAY", "in")
    assert again(app).run("show") == 0
    assert again(app).run("show", "--a-way", "out") == 0
    assert capsys.readouterr().out == "None\nin\nout\n"
    with pytest.raises(KubedError, match=r"--a-way.*'in' or 'out'"):
        again(app).run("show", "--a-way", "up")
    with pytest.raises(KubedError, match="must"):
        again(app).run("need")
    assert app.run("show", "--help") == app.run("schema") == 0
    said = capsys.readouterr().out
    assert "--a-way" in said and '"way"' in said


def test_who_does_not_ask_for_it_loads_no_pydantic():
    code = f"""{MAIN}
import sys
from kubed.core import App
app = App("a", version="1", autoload=False)
for words in (["idle"], ["--help"]):
    app.run(*words)
assert "pydantic" not in sys.modules
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
