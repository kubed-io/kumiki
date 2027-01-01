"""Where a setting can come from: each place can be turned off, and code goes first."""

from __future__ import annotations

from typing import Annotated

import pytest
from annotated_types import Gt
from pydantic import SecretStr

from kubed.config import Config, ConfigError, Field, Key, config_schema, keys_schema
from kubed.config import config as marked

pytestmark = pytest.mark.unit


class Db(Config):
    url: str = "default"
    password: SecretStr = SecretStr("")


class Server(Config):
    host: str = "127.0.0.1"
    port: int = Field(80, env=False, file=False)
    names: list[str] = Field(default=[], arg=2)
    db: Db = Db()
    started: int = Field(env=False, arg=False, file=False)


def server(**given):
    read = {"environ": {}, **given}
    sets = read.pop("sets", {})
    key = Key("server", Server)
    code = {}
    for path, value in sets.items():
        found = key.set_by_code(path.split(".") if path else (), value)
        code |= {at: each for at, (each, _) in found.items()}
    return key.read(code=code, **read)


def names(key: Key) -> dict[str, tuple]:
    return {each.path: (each.env, each.arg, each.word, each.file) for each in key.parts}


def test_what_is_off_has_no_name():
    assert names(Key("server", Server)) == {
        "server.host": ("SERVER_HOST", "--server-host", None, True),
        "server.port": (None, "--server-port", None, False),
        "server.names": ("SERVER_NAMES", None, 2, True),
        "server.db.url": ("SERVER_DB_URL", "--server-db-url", None, True),
        "server.db.password": (
            "SERVER_DB_PASSWORD",
            "--server-db-password",
            None,
            True,
        ),
    }
    assert names(Key("path", str, env=False)) == {"path": (None, "--path", None, True)}
    assert Key("x", str, env=False, arg=False, file=False).parts == ()
    assert Key("x", str, file=False).file is False and Key("x", str).file is True


def test_a_place_that_is_off_is_not_read():
    found = server(environ={"SERVER_PORT": "1"}, sets={"started": 1})
    assert found.value.port == 80
    assert server(flags={"--server-port": "2"}, sets={"started": 1}).value.port == 2
    with pytest.raises(
        ConfigError, match=r"server\.port \(file\): the config file can't"
    ):
        server(file={"server": {"port": 3}}, sets={"started": 1})
    # At the top it is as a name that no key has, which whoever has the file says.
    only = Key("region", str, "north", file=False)
    assert only.read({"region": ["what", "ever"]}, environ={}).value == "north"


@pytest.mark.parametrize(
    ("key", "said"),
    [
        (Key("x", str, env=False, arg=False, file=False), "isn't set: only code can"),
        (Key("x", str, file=False), "isn't set: X or --x$"),
        (Key("x", str, arg=1), "X, word 1 of the line, or x in the config file$"),
        (Key("x", str), "isn't set: X, --x, or x in the config file$"),
    ],
)
def test_one_that_is_missing_says_where_it_can_come_from(key, said):
    with pytest.raises(ConfigError, match=said):
        key.read(environ={})


def test_a_word_goes_over_an_env_var():
    key = Key("n", int, arg=1)
    assert key.read(environ={"N": "1"}, flags={1: "2"}).value == 2
    assert str(key.read(environ={}, flags={1: "2"}).sources["n"]) == "word 1"
    with pytest.raises(ConfigError, match=r"n \(word 1\): Input should be a valid int"):
        key.read(environ={}, flags={1: "s3cret"})


def test_code_goes_first_and_the_rest_is_merged():
    found = server(
        file={"server": {"host": "file", "db": {"url": "file"}}},
        environ={"SERVER_HOST": "env"},
        flags={"--server-host": "flag"},
        sets={"host": "code", "started": "5", "db": {"password": "x"}},
    )
    assert (found.value.host, found.value.started) == ("code", 5)
    assert found.value.db.url == "file"
    assert found.value.db.password.get_secret_value() == "x"
    assert str(found.sources["server.host"]) == "code"


def test_a_value_that_code_sets_is_whole():
    key = Key("sizes", dict[str, int], {"default": 1})
    found = key.read(
        {"sizes": {"file": 1}}, environ={"SIZES": "no JSON"}, code={(): {"a": 2}}
    )
    assert found.value == {"a": 2}
    whole = server(file={"server": {"host": "file"}}, sets={"": Server(started=1)})
    assert whole.value == Server(started=1)


def test_what_code_sets_is_checked_at_once():
    key = Key("server", Server)
    for path, value, said in [
        (["port"], "s3cret", r"server\.port \(code\): Input should be a valid integer"),
        (
            ["prot"],
            1,
            "there is none in server, which has host, port, names, db, started",
        ),
        (["host", "x"], 1, "server.host is one value, and is set whole"),
        ([], {"hosts": 1}, r"server\.hosts \(code\): there is none"),
        ([], 3, r"server \(code\): Input should be a valid"),
        (["db", "password"], "op://v/s3cret", "can't be a reference"),
        (["db"], Db(password=SecretStr("env://s3cret")), "can't be a reference"),
    ]:
        with pytest.raises(ConfigError, match=said) as failed:
            key.set_by_code(path, value)
        assert "s3cret" not in str(failed.value)
    with pytest.raises(ConfigError, match="greater than 0"):
        Key("n", Annotated[int, Gt(0)], 1).set_by_code((), 0)
    with pytest.raises(ConfigError, match="greater than 0"):
        Key("s", with_a_limit(), {}).set_by_code(("n",), 0)


def with_a_limit() -> type[Config]:
    class Limit(Config):
        n: int = Field(1, gt=0)

    return Limit


def test_the_schema_is_silent_about_what_is_off():
    found = keys_schema(
        [Key("server", Server), Key("x", str, file=False), Key("y", str, arg=1)]
    )
    assert list(found["properties"]) == ["$schema", "server", "y"]
    its = found["properties"]["server"]["properties"]
    assert list(its) == ["host", "names", "db"]
    assert found["properties"]["y"]["arg"] == its["names"]["arg"] - 1 == 1
    hidden = keys_schema([Key("z", str, env=False, arg=False)])["properties"]["z"]
    assert not {"env", "arg", "file"} & set(hidden)


def test_a_whole_model_can_be_closed_to_the_file():
    class Outer(Config):
        db: Db = Field(Db(), file=False)

    key = Key("outer", Outer)
    assert [each.file for each in key.parts] == [False, False]
    with pytest.raises(ConfigError, match=r"outer\.db \(file\)"):
        key.read({"outer": {"db": {"url": "x"}}}, environ={})


def test_what_makes_no_sense_is_refused():
    class Outer(Config):
        db: Db = Field(Db(), env=False)

    class Base(Config):
        token: str = Field("", file=False)

    class Below(Base):
        token: str = "x"

    class Twice(Config):
        a: str = Field("", arg=1)
        b: str = Field("", arg=1)

    for kind, said in [
        (Outer, "env=False is for one value"),
        (Below, "without its file=False"),
        (Twice, "The word 1 is declared by both"),
    ]:
        with pytest.raises((TypeError, ValueError), match=said):
            Key("x", kind)
    for arg in (True, 0, -1, ""):
        with pytest.raises(TypeError, match="arg="):
            Key("x", str, arg=arg)
    with pytest.raises(TypeError, match="env="):
        Key("x", str, env=True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="file="):
        Field(file=None)


def test_the_config_that_is_loaded_whole_knows_them_too(tmp_path):
    from kubed.config.loading.load import _load

    @marked("site")
    class Site(Config):
        name: str = Field("x", file=False, env="SITE")

    (tmp_path / "c.yaml").write_text("site: {name: y}")
    environ = {"CONFIG_FILE": str(tmp_path / "c.yaml")}
    with pytest.raises(ConfigError, match=r"site\.name .*the config file can't set it"):
        _load([[Site]], None, environ=environ)
    assert config_schema(Site)["$defs"]["Site"]["properties"] == {}

    @marked("line")
    class Line(Config):
        name: str = Field("x", arg=1)

    with pytest.raises(TypeError, match="read by itself"):
        config_schema(Line)
