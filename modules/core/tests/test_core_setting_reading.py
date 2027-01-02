"""How a setting is read and checked: a reader, a constructor, a file, and all at once."""

from __future__ import annotations

import io
import sys

import pytest

from kubed.core import App, file
from kubed.core.errors import Misconfigured, Missing, Miswired
from kubed.core.settings.files import STDIN

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from typing import Annotated, Any
from pydantic import SecretStr
from kubed.core import (
    Command, ConfigService, Label, Setting, command, file, provide, remove, setting, wrap,
)
def split(text: str) -> list[str]: return [each.strip() for each in text.split(",")]
"""
POLL = """
@setting("poll")
class Poll:
    interval: int = setting(default=30, ge=10)
    timeout: int = setting(default=10)
    def __init__(self):
        if self.timeout >= self.interval:
            raise ValueError("timeout has to be less than interval")

@setting("export")
class Export:
    every: int = setting(default=0)
    groups: list[str] = setting(default=[], read=split)
    def __init__(self, poll: Poll): self.every = self.every or poll.interval
"""
FILES = """
@setting("apply")
class Apply:
    body: dict = setting(default={}, read=file, arg="--file")
    other: Any = setting(default=None, read=file)
    text: str = setting(default="none", read=file)
    raw: list = setting(default=[], read=file(kind="yaml"))
setting("name", str, default="x")
"""


@pytest.fixture
def started(written, monkeypatch):
    monkeypatch.delenv("CONFIG_FILE", raising=False)

    def started(source: str, *args: str, **env: str) -> App:
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        sys.modules.pop("acme.main", None)
        written.load("acme.main", HEAD + source)
        return App("acme", file="acme.main", autoload=False, args=args)

    return started


@pytest.fixture
def stdin(monkeypatch):
    def given(text: str) -> None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))

    yield given
    STDIN.let_go()


def refused(app: App, path: str) -> str:
    with pytest.raises(Misconfigured) as failed:
        app.config[path]
    return str(failed.value)


# --- A reader --------------------------------------------------------------------------


def test_a_reader_gets_a_text_and_no_other_value(started, tmp_path):
    (tmp_path / "c.yaml").write_text("export: {groups: ['a,b']}")
    args = ("--config-file", str(tmp_path / "c.yaml"))
    assert started(POLL, *args).config.export.groups == ["a,b"]
    (tmp_path / "c.yaml").write_text("export: {groups: 'a, b'}")
    assert started(POLL, *args).config.export.groups == ["a", "b"]
    assert started(POLL, *args, EXPORT_GROUPS="c, d").config.export.groups == ["c", "d"]
    app = started(POLL, "--export-groups", "e,f")
    assert app.config.export.groups == ["e", "f"]
    app = started(POLL)
    app.config["export.groups"] = ["g,h"]
    assert app.config.export.groups == ["g,h"]
    app = started(POLL)
    with pytest.raises(Misconfigured, match="valid list"):
        app.config["export.groups"] = "g,h"


READERS = """
class Point:
    def __init__(self, text: str):
        x, y = text.split(",")
        self.x, self.y = int(x), int(y)
AT = setting("at", Point, read=Point)
setting("word", str, default="-", read=str.strip)
setting("count", int, default=1, read=lambda text: text.removesuffix("x"))
setting("on", bool, default=False, read=lambda text: text == "yes")
setting("secret", str, default="", read=int, sensitive=True)
setting("key", SecretStr, default=SecretStr(""), read=lambda text: int(text))
def halves(text):
    user, password = text.split(":")
    raise ValueError(f"the password {password!r} of {user} is too short")
setting("login", str, default="", read=halves, sensitive=True, references=True)
"""


def test_a_class_or_any_function_reads(started):
    app = started(READERS, "--at", "1,2", "--word", " a ", "--count", "3x", "--on=yes")
    at = app.config.at
    assert (at.x, at.y, app.config.word, app.config.count) == (1, 2, "a", 3)
    assert app.config.on is True
    assert app._the_config().schema()["properties"]["at"] == {
        "title": "At",
        "type": "string",
        "env": "AT",
        "arg": "--at",
    }
    assert started(READERS).config.word == "-"


def test_what_a_reader_says_is_wrong(started):
    assert refused(started(READERS, "--at", "1"), "at") == (
        "at (arg --at): not enough values to unpack (expected 2, got 1). It is set by "
        "AT, --at, or at in the config file"
    )
    assert refused(started(READERS, COUNT="ax"), "count").startswith(
        "count (env COUNT): Input should be a valid integer"
    )


@pytest.mark.parametrize("by", ["env", "flag", "file", "reference"])
def test_no_error_has_a_secret_in_it(started, tmp_path, monkeypatch, by):
    for name, text in (
        ("secret", "hunter2"),
        ("key", "hunter2"),
        ("login", "bob:hunter2"),
    ):
        args, env = [], {}
        if by == "env":
            env = {name.upper(): text}
        elif by == "flag":
            args = [f"--{name}", text]
        elif by == "file":
            (tmp_path / "c.yaml").write_text(f"{name}: {text}")
            args = ["--config-file", str(tmp_path / "c.yaml")]
        else:
            (tmp_path / "secret").write_text(text)
            env = {name.upper(): f"file://{tmp_path}/secret"}
        said = refused(started(READERS, *args, **env), name)
        monkeypatch.delenv(name.upper(), raising=False)
        assert "hunter2" not in said and "***" in said
        assert said.startswith(name)


# --- A constructor ---------------------------------------------------------------------


def test_a_constructor_checks_several_and_sets_what_was_not_given(started):
    app = started(POLL, POLL_INTERVAL="60")
    assert (app.config.export.every, app.config["export.every"]) == (60, 60)
    assert started(POLL, EXPORT_EVERY="5").config.export.every == 5


@pytest.mark.parametrize("args", [(), ("--poll-interval", "12")])
def test_what_it_says_is_wrong_names_what_sets_it(started, args):
    said = (
        "poll: timeout has to be less than interval. poll.timeout is set by "
        "POLL_TIMEOUT or --poll-timeout, and poll.interval by POLL_INTERVAL or "
        "--poll-interval"
    )
    assert refused(started(POLL, *args, POLL_TIMEOUT="99"), "poll") == said
    assert refused(started(POLL, *args, POLL_TIMEOUT="99"), "export") == said


def test_one_that_names_none_says_what_was_set(started):
    source = """
@setting("x")
class X:
    a: int = setting(default=1)
    b: int = setting(default=1)
    def __init__(self):
        if self.a != self.b: raise ValueError("they differ")
"""
    assert refused(started(source, X_B="2"), "x") == (
        "x: they differ. x.b is set by X_B or --x-b"
    )


def test_a_secret_in_what_it_says(started):
    source = """
@setting
class In:
    plain: str = setting(default="", sensitive=True)
    def __init__(self):
        if self.plain: raise ValueError(f"no {self.plain}")
@setting("x")
class X:
    key: SecretStr = setting(default=SecretStr(""))
    its: In = setting()
    def __init__(self):
        if text := self.key.get_secret_value(): raise ValueError(f"no {text!r}")
setting("plain", str, default="", sensitive=True)
@wrap
def checked(plain: Setting[str]) -> Setting[str]:
    raise ValueError("no " + plain.value)
"""
    assert refused(started(source, X_KEY="hunter2"), "x").startswith("x: no '***'")
    said = refused(started(source, X_KEY="", X_ITS_PLAIN="hunter2"), "x")
    assert said == ("x.its: no ***. x.its.plain is set by X_ITS_PLAIN or --x-its-plain")
    assert refused(started(source, PLAIN="hunter2"), "plain").startswith(
        "plain: no ***. It is set by PLAIN"
    )


def test_a_bug_in_it_stays_a_bug(started):
    source = "@setting('x')\nclass X:\n    def __init__(self): self.nope\n"
    with pytest.raises(AttributeError, match="nope"):
        started(source).config.x  # noqa: B018
    source = "def bad(text): return text.nope\nsetting('x', str, read=bad)"
    with pytest.raises(AttributeError, match="nope"):
        started(source, X="1").config.x  # noqa: B018


def test_two_that_need_each_other_are_a_loop(started):
    source = """
@setting("a")
class A:
    def __init__(self, b: B): ...
@setting("b")
class B:
    def __init__(self, a: A): ...
"""
    with pytest.raises(Miswired, match=r"setting 'a'.*setting 'b'.*is a cycle"):
        started(source).config.a  # noqa: B018


def test_it_can_have_anything_injected(started):
    source = """
class Client:
    def known(self, name): return name == "north"
@provide
def client() -> Client: SEEN.append(1); return Client()
SEEN = []
@setting
class Place:
    name: str = setting(default="north")
    def __init__(self, client: Client):
        if not client.known(self.name): raise ValueError("name is nowhere")
@setting("x")
class X:
    place: Place = setting()
    more: list[Place] = setting(default=[])
    def __init__(self, file: Setting[str], container: Client): self.all = file.value
setting("file", default="f")
"""
    app = started(source)
    assert (app.config.x.all, app.config.x.place.name) == ("f", "north")
    assert sys.modules["acme.main"].SEEN == [1]
    app = started(source, X_MORE='[{"name": "south"}]')
    assert refused(app, "x") == (
        "x.more.0: name is nowhere. x.more is set by X_MORE, --x-more, or more under "
        "x in the config file"
    )


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("def __init__(self, nope): ...", "needs 'nope', which has no registered type"),
        (
            "def __init__(self, a: Annotated[str, Field(arg='--a')]): ...",
            "is an input of a command",
        ),
    ],
)
def test_what_a_constructor_cannot_need(started, source, said):
    head = "from kubed.core import Field\n@setting('x')\nclass X:\n    "
    with pytest.raises((Miswired, Missing), match=said):
        started(head + source).config.x  # noqa: B018


def test_without_an_event_loop(started):
    app = started(
        POLL
        + """
@command
def go(config: ConfigService):
    return f"{config.get('export.every')} {config.get(Export) is config.get('export')}"
"""
    )
    assert app.run("go") == 0


# --- A file, and standard input ---------------------------------------------------------


def test_what_is_in_a_file_by_what_its_name_ends_with(started, tmp_path):
    for name, text in (
        ("a.json", '{"a": 1}'),
        ("a.yaml", "a: 1"),
        ("a.YML", "a: 1"),
        ("a.toml", "a = 1"),
    ):
        (tmp_path / name).write_text(text)
        app = started(FILES, "--file", str(tmp_path / name))
        assert app.config.apply.body == {"a": 1}
    (tmp_path / "a.yaml").write_bytes(b"a:\r\n  1\n")
    app = started(FILES, APPLY_TEXT=str(tmp_path / "a.yaml"))
    assert app.config.apply.text == "a:\r\n  1\n"  # a text is a text
    (tmp_path / "LIST").write_text("[1, 2]")
    app = started(FILES, APPLY_OTHER=str(tmp_path / "LIST"))
    assert app.config.apply.other == "[1, 2]"
    app = started(FILES, APPLY_RAW=str(tmp_path / "LIST"))
    assert app.config.apply.raw == [1, 2]


def test_what_is_wrong_with_a_file_is_said_without_its_text(started, tmp_path):
    (tmp_path / "a.json").write_text('{"hunter2": ')
    said = refused(started(FILES, "--file", str(tmp_path / "a.json")), "apply")
    assert "a.json isn't JSON: line 1, column 13" in said and "hunter2" not in said
    (tmp_path / "a.yaml").write_text("hunter2: [")
    said = refused(started(FILES, "--file", str(tmp_path / "a.yaml")), "apply")
    assert "isn't YAML: line" in said and "hunter2" not in said
    said = refused(started(FILES, "--file", "/no/where"), "apply")
    assert "/no/where can't be read: No such file" in said
    (tmp_path / "b").write_bytes(b"\xff\xfe")
    assert "no text in UTF-8" in refused(
        started(FILES, APPLY_TEXT=str(tmp_path / "b")), "apply"
    )
    with pytest.raises(
        ValueError, match=r"nothing reads the format 'pdf'. There is json"
    ):
        file(kind="pdf")(str(tmp_path / "a.yaml"))


def test_a_dash_is_standard_input_and_only_there(started, stdin):
    stdin("a: [1]")
    app = started(FILES + "@command\ndef idle(): ...", "--file", "-", NAME="-")
    app.run("idle")
    assert sys.stdin.tell() == 0  # nobody has asked for it
    assert (app.config.name, app.config.apply.body) == ("-", {"a": [1]})
    stdin('{"a": 2}')
    assert started(FILES, "--file", "-").config.apply.body == {"a": 2}
    stdin("one\ntwo\n")
    assert started(FILES, APPLY_TEXT="-").config.apply.text == "one\ntwo\n"


def test_standard_input_is_there_once(started, stdin):
    stdin("a: 1")
    app = started(FILES, "--file", "-", APPLY_OTHER="-")
    assert refused(app, "apply").startswith(
        "apply.other (env APPLY_OTHER): a dash is standard input, which is there "
        "once, and apply.body has it already"
    )
    again = started(FILES, "--file", "-")
    assert "and it was read already" in refused(again, "apply")


def test_while_somebody_speaks_on_it(started, stdin):
    stdin("a: 1")
    STDIN.taken_by("MCP")
    app = started(FILES, "--file", "-")
    assert "MCP speaks on that: name a file" in refused(app, "apply")
    STDIN.let_go()
    assert started(FILES, "--file", "-").config.apply.body == {"a": 1}
    with pytest.raises(Misconfigured, match=r"the setting apply\.body was read from"):
        STDIN.taken_by("MCP")


# --- All of them at once ----------------------------------------------------------------


def test_all_that_is_wrong_comes_in_one_error(started, capsys):
    source = POLL + "setting('must', str)\nsetting('n', default=1)\n"
    app = started(source, N="x", POLL_TIMEOUT="99")
    with pytest.raises(Misconfigured) as failed:
        app.run("validate")
    lines = str(failed.value).split("\n  ")
    assert [line.split()[0] for line in lines] == ["poll:", "must", "n"]
    assert lines[1] == "must isn't set: MUST, --must, or must in the config file"
    assert app.report(failed.value) == 2
    assert started(source, N="1", MUST="x", POLL_TIMEOUT="1").run("validate") == 0
    assert capsys.readouterr().out == ""


def test_a_bug_ends_it_and_it_can_be_taken_away(started):
    app = started("@setting('x')\nclass X:\n    def __init__(self): self.nope\n")
    with pytest.raises(AttributeError):
        app.run("validate")
    app = started("remove(Command, 'validate')")
    with pytest.raises(Missing, match="no command 'validate'"):
        app.run("validate")


# --- What is missing --------------------------------------------------------------------


def test_one_that_is_missing_says_every_way_that_is_open(started):
    source = """
@setting("router")
class Router:
    host: str = setting()
    port: int = setting(file=False, arg=False)
"""
    assert refused(started(source), "router") == (
        "router.host isn't set: ROUTER_HOST, --router-host, or host under router in "
        "the config file; router.port isn't set: ROUTER_PORT"
    )


# --- By its path ------------------------------------------------------------------------


def test_a_path_is_what_python_would_do(started):
    app = started(
        """
@setting
class Tls:
    cert: str = setting(default="c")
@setting("server")
class Server:
    tls: Tls = setting()
    many: dict[str, list[Tls]] = setting(default={})
    note = "plain"
    def __init__(self): self.seen = {"a": 1}; self.tls.cert += "!"
    @property
    def url(self): return f"http://{self.tls.cert}"
    def call(self): ...
""",
        SERVER_MANY='{"a.b": [], "x": [{"cert": "d"}]}',
    )
    config = app.config
    for path, value in (
        ("server.tls.cert", "c!"),
        ("server.url", "http://c!"),
        ("server.note", "plain"),
        ("server.seen.a", 1),
        ("server.many.x.0.cert", "d"),
    ):
        assert config[path] == value
    for path in ("server.call", "server.nope", "server.many.x.1", "server.many.x.-1"):
        with pytest.raises(Missing, match="there is no"):
            config[path]
