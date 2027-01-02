"""A ``Setting`` behaves like its value, says what it is, and never prints a secret."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

import pytest
from pydantic import SecretStr

from kubed.core import App, Setting, setting
from kubed.core.errors import Misconfigured, Unavailable

pytestmark = pytest.mark.unit

STARS = "**********"
SOURCE = """
from __future__ import annotations
from pathlib import Path
from pydantic import SecretStr
from kubed.core import ConfigService, KubedModule, Setting, command, reference, setting

setting("region", default="north", doc="Where it is.")
setting("debug", default=False)
setting("hosts", list[str], default=[])
setting("maybe", str | None, default=None)
setting("token", str, default="", sensitive=True)
setting("folder", Path, default=Path("/tmp"))

@setting
class Login:
    user: str = setting(default="bob")
    password: str = setting(default="", sensitive=True, references=True)
    key: SecretStr = setting(default=SecretStr(""))

@setting("server")
class Server:
    "Where it listens."
    host: str = setting(default="127.0.0.1")
    login: Login = setting()
    more: list[Login] = setting(default=[])
    by_path: str = setting(default="plain")
    note = "no setting"
    @property
    def url(self): return "http://" + self.host

setting("server.by_path", sensitive=True)

VAULT = {"op://a": "s3cret-one", "op://b": "s3cret-key"}
@reference("op")
async def op(uri): return VAULT[uri]
"""


@pytest.fixture
def started(written, monkeypatch):
    monkeypatch.delenv("CONFIG_FILE", raising=False)
    monkeypatch.delenv("REGION", raising=False)
    main = written.load("acme.main", SOURCE)

    def started(*args: str, **env: str) -> tuple[App, Any]:
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return App("acme", file="acme.main", autoload=False, args=args), main

    return started


# --- Like its value --------------------------------------------------------------------


def test_in_a_loop_a_comparison_and_a_text():
    hosts, region = Setting("hosts", ["a", "b"]), Setting("region", "north")
    assert [each.upper() for each in hosts] == ["A", "B"]
    assert (len(hosts), hosts[0], "a" in hosts, "c" in hosts) == (2, "a", True, False)
    assert region == "north" and region != "south" and region == "north"
    assert region == Setting("other", "north") and {"north": 1}[region] == 1
    assert hosts == ["a", "b"] and hosts != ["a"]
    assert f"{region}|{region:>6}|{Setting('port', 80):05d}" == "north| north|00080"
    assert f"{hosts}|{hosts:>10}" == '["a","b"]| ["a","b"]'
    assert not Setting("debug", False) and Setting("debug", True)
    nothing = Setting("maybe", None)
    assert nothing.value is None and not nothing and str(nothing) == "None"
    assert nothing == None  # noqa: E711


def test_what_wants_the_real_thing_says_so():
    region, number = Setting("region", "north"), Setting("number", 3)
    for wrong in (
        lambda: "a" + region,
        lambda: ",".join([region]),
        lambda: open(region),  # noqa: PTH123, SIM115
        lambda: json.dumps({"r": region}),
        lambda: list(number),
        lambda: len(number),
        lambda: number + 1,
        lambda: {Setting("hosts", [])},
    ):
        with pytest.raises(TypeError):
            wrong()
    with pytest.raises(AttributeError, match=r"it is|region\.value\.upper"):
        region.upper  # noqa: B018
    with pytest.raises(AttributeError, match="a Setting has no attribute 'nope'"):
        region.nope  # noqa: B018
    with pytest.raises(AttributeError):
        region.value = "x"  # type: ignore


def test_what_has_parts_is_json_of_its_settings_alone(started):
    app, _ = started("--hosts", "a", "--hosts", "é")
    get = app._the_runner().run
    assert str(get(app.container.get(Setting, "hosts"))) == '["a","é"]'
    server = get(app.container.get(Setting, "server"))
    assert json.loads(str(server)) == {
        "host": "127.0.0.1",
        "login": {"user": "bob", "password": STARS, "key": STARS},
        "more": [],
        "by_path": STARS,
    }
    assert str(get(app.container.get(Setting, "folder"))) == "/tmp"


def test_what_json_has_no_word_for():
    import datetime
    from pathlib import Path

    given = {1: Path("/x"), "day": datetime.date(2027, 1, 1), "s": {SecretStr("s3")}}
    assert str(Setting("x", given)) == (
        '{"1":"/x","day":"2027-01-01","s":["' + STARS + '"]}'
    )


# --- What it is ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args", "env", "its"),
    [
        ("region", (), {}, (str, "north", "Where it is.", False, "its default")),
        (
            "region",
            (),
            {"REGION": "a"},
            (str, "north", "Where it is.", False, "REGION"),
        ),
        (
            "region",
            ("--region", "a"),
            {"REGION": "b"},
            (str, "north", "Where it is.", False, "--region"),
        ),
        ("token", (), {"TOKEN": "s3cret"}, (str, STARS, "", True, "TOKEN")),
        (
            "server",
            ("--server-host", "a"),
            {"SERVER_LOGIN_USER": "b"},
            (None, None, "Where it listens.", True, "--server-host, SERVER_LOGIN_USER"),
        ),
    ],
)
async def test_what_it_says_of_itself(started, name, args, env, its):
    app, main = started(*args, **env)
    found = await app.container.get(Setting, name)
    kind = main.Server if its[0] is None else its[0]
    said = (found.type, found.default, found.doc, found.sensitive, found.source)
    assert said == (kind, *its[1:])
    assert repr(found) == f"Setting({name!r}, from {its[-1]})"


def test_one_by_hand():
    found = Setting("region", "north")
    assert (found.type, found.default, found.doc) == (str, None, "")
    assert (found.sensitive, found.source, found.schema()) == (False, "code", {})
    assert Setting("x", [SecretStr("a")]).sensitive


async def test_where_code_set_it(started, tmp_path):
    app, _ = started()
    app.config["region"] = "x"
    app.config["nobody"] = 3
    assert (await app.container.get(Setting, "region")).source == "code"
    nobody = await app.container.get(Setting, "nobody")
    assert (nobody, nobody.source) == (3, "code")
    (tmp_path / "c.yaml").write_text("region: x")
    app, _ = started("--config-file", str(tmp_path / "c.yaml"))
    assert (await app.container.get(Setting, "region")).source == (
        "the config file (--config-file)"
    )


# --- Secrets ---------------------------------------------------------------------------


def test_no_secret_is_printed_whatever_its_type(started, capsys, caplog):
    app, _ = started(
        "--token",
        "s3cret-a",
        "--server-by-path",
        "s3cret-b",
        "--server-login-password",
        "s3cret-c",
        "--server-more",
        '{"password": "s3cret-d", "key": "s3cret-e"}',
    )
    get = app._the_runner().run
    for name in ("token", "server"):
        found = get(app.container.get(Setting, name))
        for text in (str(found), repr(found), f"{found}", f"{found:>20}"):
            assert "s3cret" not in text
    server = app.config.server
    assert (server.by_path, server.more[0].password) == ("s3cret-b", "s3cret-d")
    app.run("--help")
    said = capsys.readouterr().out
    assert "s3cret" not in said and "--server-by-path TEXT " in said
    assert '"default": "plain"' not in json.dumps(app._the_config().schema())


@pytest.mark.parametrize("where", ["token", "server"])
def test_the_log_masks_one_of_any_type(written, monkeypatch, capsys, where):
    written.load(
        "acme.main",
        SOURCE
        + """
import logging
@command
def go(token: Setting[str], server: Server):
    log = logging.getLogger("x")
    log.warning("1 %s", token.value)
    log.warning("2 %s %s", server.by_path, server.login.password)
    log.warning("3 %s", server.more[0].password)
""",
    )
    monkeypatch.setenv("TOKEN", "s3cret-a")
    monkeypatch.setenv("SERVER_BY_PATH", "s3cret-b")
    monkeypatch.setenv("SERVER_LOGIN_PASSWORD", "s3cret-c")
    monkeypatch.setenv("SERVER_MORE", '[{"password": "s3cret-d"}]')
    app = App("acme", file="acme.main", autoload=False, args=[])
    app.run("go")
    said = capsys.readouterr().err
    assert "s3cret" not in said and said.count("***") == 4


def test_what_a_command_gives_back_is_printed_as_text_or_json(written, capsys):
    written.load(
        "acme.main",
        SOURCE
        + """
@command
def one(region: Setting[str]): return region
@command
def two(server: Setting[Server]): return server
@command
def three(server: Server): return {"it": server}
@command
def four(token: Setting[str]): return token
""",
    )
    app = App("acme", file="acme.main", autoload=False, args=["--token", "s3cret"])
    for name in ("one", "two", "three", "four"):
        assert app.run(name) == 0
    said = capsys.readouterr().out
    assert said.startswith('north\n{\n  "host": "127.0.0.1"') and "s3cret" not in said
    assert '"it": {\n    "host"' in said and said.endswith(f"{STARS}\n")


# --- Asking again ----------------------------------------------------------------------


async def test_a_secret_is_new_for_whoever_holds_it(started):
    app, main = started(
        TOKEN="op://a", SERVER_LOGIN_PASSWORD="op://a", SERVER_LOGIN_KEY="op://b"
    )
    token = await app.container.get(Setting, "token")
    server = await app.container.get(Setting, "server")
    object_, key = server.value, server.value.login.key
    assert (token.value, object_.login.password) == ("s3cret-one",) * 2
    main.VAULT.update({"op://a": "s3cret-two", "op://b": "s3cret-new"})
    assert (token.value, key.get_secret_value()) == ("s3cret-one", "s3cret-key")
    assert await token.resolve() == token.value == "s3cret-two"
    assert await server.resolve() is object_ is server.value
    assert (object_.login.password, object_.login.key) == ("s3cret-two", key)
    assert key.get_secret_value() == "s3cret-new"
    assert app.config.token == "s3cret-two"


async def test_what_is_no_secret_stays_as_it_was_read(started, monkeypatch):
    app, _ = started(REGION="a")
    region = await app.container.get(Setting, "region")
    monkeypatch.setenv("REGION", "b")
    assert await region.resolve() == "a"
    assert await Setting("x", 1).resolve() == 1


async def test_one_that_cannot_be_asked_keeps_the_last(started):
    app, main = started(TOKEN="op://a")
    token = await app.container.get(Setting, "token")
    del main.VAULT["op://a"]
    with pytest.raises(KeyError):
        await token.resolve()
    assert token.value == "s3cret-one"
    assert Unavailable is not None


# --- Checking it, and its schema -------------------------------------------------------


async def test_it_says_what_is_wrong_with_it_now(started):
    app, _ = started()
    server = await app.container.get(Setting, "server")
    await server.validate()
    server.value.host = 3
    with pytest.raises(Misconfigured, match=r"server\.host \(code\): Input should be"):
        await server.validate()
    await Setting("x", 1).validate()


async def test_its_schema(started):
    app, _ = started()
    assert (await app.container.get(Setting, "region")).schema() == {
        "default": "north",
        "description": "Where it is.",
        "title": "Region",
        "type": "string",
        "env": "REGION",
        "arg": "--region",
    }


def test_it_is_handed_around_as_any_object():
    import copy

    found = Setting("a", ["x"])
    assert copy.copy(found) == copy.deepcopy(found) == found
    assert hasattr(found, "value") and not hasattr(found, "append")
    assert logging.getLogger("x") is not None and sys is not None and setting
