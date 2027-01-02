"""Formats: ``Parser``, ``@parser`` and ``Parsers``, and who reads a file by them."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import subprocess
import sys
from typing import Annotated

import pytest
from test_core_keys import make, nothing_set

from kubed.core import App, Label, Parser, Parsers, file, parser
from kubed.core.errors import Invalid, Misconfigured, Missing

pytestmark = pytest.mark.unit

XML = """
from xml.etree import ElementTree
from kubed.core import Parser, Parsers, file, parser
@parser("xml")
class Xml(Parser):
    def __init__(self): SEEN.append("made")
    def loads(self, text):
        return {each.tag: each.text for each in ElementTree.fromstring(text)}
setting("port", default=80)
setting("body", dict, default={}, read=file)
@command
def parse(parsers: Parsers): SEEN.append((parsers.list(), parsers.parse("XML", "<a><b>1</b></a>")))
"""


@pytest.fixture
def parsers(make) -> Parsers:
    return make()[0].container._now(Parsers, (), None)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("json", '{"a": [1]}'),
        (".TOML", "a = [1]"),
        ("yaml", "a: [1]"),
        ("YML", "a: [1]"),
    ],
)
def test_what_the_core_brings(parsers, name, text):
    assert parsers.parse(name, text) == {"a": [1]}


@pytest.mark.parametrize(
    ("name", "text", "said"),
    [
        ("json", '{"s3cret": ', "it isn't JSON: line 1, column 12"),
        ("toml", "a = 1\ns3cret = =", "it isn't TOML: line 2, column "),
        ("yaml", "a: 1\ns3cret: [", "it isn't YAML: line "),
        ("yaml", "when: 2020-02-30", "it isn't YAML"),
    ],
)
def test_what_is_wrong_is_said_by_its_place(parsers, name, text, said):
    with pytest.raises(Invalid) as failed:
        parsers.parse(name, text)
    assert str(failed.value).startswith(said) and "s3cret" not in str(failed.value)
    assert isinstance(failed.value, ValueError) and failed.value.__suppress_context__


def test_the_other_way_round(make):
    box = make()[0].container
    for name in ("json", "yaml"):
        one = box._now(Annotated[Parser, Label(name)], (), None)
        assert one.loads(one.dumps({"b": 1, "a": ["é"]})) == {"b": 1, "a": ["é"]}
        assert "é" in one.dumps({"a": "é"})
    with pytest.raises(Invalid, match="Toml only reads, and can't write"):
        box._now(Annotated[Parser, Label("toml")], (), None).dumps({})


def test_one_of_an_apps_own(make, tmp_path, monkeypatch):
    app, module = make(XML)
    assert module.SEEN == []  # nobody has asked for it
    assert app.run("parse") == 0
    listed, found = module.SEEN[1]
    assert listed == ["json", "toml", "xml", "yaml", "yml"] and found == {"b": "1"}
    (tmp_path / "c.xml").write_text("<c><port>9</port></c>")
    (tmp_path / "b.xml").write_text("<c><x>y</x></c>")
    line = ["--config-file", str(tmp_path / "c.xml"), "--body", str(tmp_path / "b.xml")]
    app = App("acme", file="acme.main", autoload=False, args=line)
    assert (app.config.port, app.config.body) == (9, {"x": "y"})
    (tmp_path / "c.xml").write_text("<c>\n<s3cret></c>")
    (tmp_path / "b.xml").write_text("<c>\n<s3cret></c>")
    app = App("acme", file="acme.main", autoload=False, args=line)
    with pytest.raises(
        Misconfigured, match=r"c.xml is not valid XML at line 2"
    ) as said:
        _ = app.config.port
    assert "s3cret" not in str(said.value)
    app = App("acme", file="acme.main", autoload=False, args=line[2:])
    with pytest.raises(Misconfigured, match=r"b.xml isn't XML: line 2, col") as said:
        _ = app.config.body
    assert "s3cret" not in str(said.value)


def test_the_apps_own_takes_the_place_of_the_cores(make):
    source = """
from kubed.core import Parser, parser
@parser("yml", "YAML")
class Mine(Parser):
    def loads(self, text): return "mine"
"""
    parsers = make(source)[0].container._now(Parsers, (), None)
    assert parsers.parse("yaml", "a") == parsers.parse("yml", "a") == "mine"
    assert parsers.parse("json", "1") == 1


def test_one_that_was_taken_out(make, tmp_path):
    source = "from kubed.core import Parser\nremove(Parser, 'yaml')\nsetting('port', default=80)"
    app, _ = make(source)
    parsers = app.container._now(Parsers, (), None)
    assert parsers.list() == ["json", "toml", "yml"]
    with pytest.raises(
        Missing, match=r"nothing reads the format 'yaml'.*removed it.*json"
    ):
        parsers.parse("yaml", "a: 1")
    (tmp_path / "app").write_text("port: 1")  # which is YAML, without an ending
    for name, said in (("app", "'yaml'"), ("app.ini", "'ini'")):
        (tmp_path / name).write_text("port: 1")
        line = ["--config-file", str(tmp_path / name)]
        app = App("acme", file="acme.main", autoload=False, args=line)
        with pytest.raises(
            Misconfigured, match=f"{name} can't be read: nothing.*{said}"
        ):
            _ = app.config.port


@pytest.mark.parametrize("name", ["c.json", "c.toml", "c.yaml", "c.yml", "c", "C.JSON"])
def test_the_config_file_goes_by_its_ending(make, tmp_path, name):
    texts = {"json": '{"port": 9}', "toml": "port = 9"}
    ends = name.lower().rpartition(".")[2]
    (tmp_path / name).write_text(texts.get(ends, "port: 9"))
    make("setting('port', default=80)")
    line = ["--config-file", str(tmp_path / name)]
    app = App("acme", file="acme.main", autoload=False, args=line)
    assert app.config.port == 9


def test_what_can_be_a_parser():
    with pytest.raises(TypeError, match="takes the names"):
        parser()
    with pytest.raises(TypeError, match="takes the names"):
        parser(" ")
    with pytest.raises(TypeError, match="is for a Parser"):
        parser("x")(int)


def test_the_reader_by_hand(tmp_path):
    (tmp_path / "a.toml").write_text("a = 1")
    assert file(str(tmp_path / "a.toml")) == {"a": 1}  # as in a test, with no app


def test_a_library_that_is_not_there():
    code = """
import sys
from typing import Annotated
sys.modules["yaml"] = None
from kubed.core import App, Parsers, command
from kubed.core.errors import Missing
@command
def go(parsers: Parsers):
    assert parsers.parse("json", "1") == 1
    try: parsers.parse("yml", "a: 1")
    except Missing as error: print(error)
App("a", autoload=False, args=[]).run("go")
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout == "YAML needs a library here: install pyyaml\n", done.stderr
