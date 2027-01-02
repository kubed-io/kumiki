"""One key of a config, declared and read by itself."""

from __future__ import annotations

import threading
import typing
from pathlib import Path
from typing import Annotated, Any

import pytest
from pydantic import AliasChoices, BaseModel, SecretStr

from kubed.config import (
    Config,
    ConfigError,
    ConfigFile,
    Field,
    Key,
    Resolver,
    Source,
    unknown_keys,
)
from kubed.config.sources import file as file_module

pytestmark = pytest.mark.unit


class Pool(Config):
    size: int = 5
    tls: bool = False


class Redis(Config):
    url: str = "redis://localhost"
    pool: Pool = Pool()


class Login(Config):
    user: str
    password: SecretStr


def read(key: Key, file: Any = None, env: Any = None, **given: Any) -> Any:
    """The key's value, and never a value of the process that runs the tests."""
    return key.read(file, environ=env or {}, **given)


def refused(key: Key, *args: Any, **given: Any) -> str:
    with pytest.raises(ConfigError) as caught:
        read(key, *args, **given)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    return str(caught.value)


# --- Declaring --------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind, default",
    [
        (str, "x"),
        (bool, False),
        (list[str], ["a"]),
        (dict[str, Pool], {"a": Pool(size=2)}),
        (Redis, Redis(url="redis://code")),
        (Redis | None, None),
        (typing.Literal["a", "b"], "a"),
    ],
)
def test_a_key_without_a_source_is_its_default(kind, default):
    found = read(Key("thing", kind, default))
    assert found.value == default
    assert set(found.sources.values()) == {Source("default")}


def test_a_default_is_not_shared_between_reads():
    key = Key("tags", list[str], [])
    read(key).value.append("a")
    assert read(key).value == []


def test_a_default_is_checked_when_the_key_is_read_and_not_before():
    key = Key("port", int, "http")
    assert "  port (default): Input should be a valid integer" in refused(key)
    assert read(key, {"port": 80}).value == 80
    assert isinstance(read(Key("token", SecretStr, "s3cret")).value, SecretStr)


def test_a_missing_value_is_named_by_its_path():
    assert refused(Key("description", str)) == (
        "the setting 'description' did not load:\n"
        "  description isn't set: DESCRIPTION, --description, or "
        "description in the config file"
    )
    text = refused(Key("login", Login), {"login": {"user": "u"}})
    assert text.splitlines()[1:] == [
        "  login.password isn't set: LOGIN_PASSWORD, --login-password, or password "
        "under login in the config file"
    ]


def test_declaring_reads_nothing(monkeypatch):
    monkeypatch.setenv("DESCRIPTION", "from the process")
    key = Key("description", str, "x", doc="What it is.")
    assert (key.name, key.type, key.doc) == ("description", str, "What it is.")
    monkeypatch.setenv("DESCRIPTION", "later")
    assert key.read().value == "later"


def test_the_repr_hides_the_default():
    assert "s3cret" not in repr(Key("token", SecretStr, "s3cret"))


class Loose(BaseModel):
    a: int = 1


class Opaque: ...


@pytest.mark.parametrize(
    "make, error, words",
    [
        (lambda: Key("two words", str), ValueError, "can't be a config key"),
        (lambda: Key("_hidden", str), ValueError, "can't be a config key"),
        (lambda: Key(3, str), TypeError, "must be a str"),
        (lambda: Key("a", Loose), TypeError, "allows unknown keys"),
        (lambda: Key("a", dict[str, Loose]), TypeError, "allows unknown keys"),
        (lambda: Key("a", Opaque), TypeError, "a: its type isn't one"),
        (lambda: Key("a", "Nowhere"), TypeError, "a: a name in its type doesn't"),
        (lambda: Key("a", Redis, env="A"), TypeError, "fields of Redis state their"),
        (lambda: Key("a", Redis | None, arg="--a"), TypeError, "for a plain type"),
        (lambda: Key("a", str, arg="a"), TypeError, "isn't a flag"),
        (lambda: Key("a", str, env="A=B"), TypeError, "isn't an env var name"),
        (lambda: Key("a", SecretStr, "op://v/i"), TypeError, "can't be a reference"),
    ],
)
def test_what_cannot_be_declared(make, error, words):
    with pytest.raises(error, match=words):
        make()


# --- The sources, later over earlier ------------------------------------------------


def test_each_source_wins_over_the_one_before(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("description: file\n")
    file, env = ConfigFile(path), {"DESCRIPTION": "env"}
    flags = {"--description": "flag"}
    key = Key("description", str, "default")
    assert read(key).value == "default"
    assert read(key, file) == ("file", {"description": Source("file", str(path))})
    assert read(key, file, env) == (
        "env",
        {"description": Source("env", "DESCRIPTION")},
    )
    assert read(key, file, env, flags=flags) == (
        "flag",
        {"description": Source("arg", "--description")},
    )


def test_a_model_is_put_together_from_every_source():
    found = read(
        Key("redis", Redis),
        {"redis": {"url": "redis://file", "pool": {"size": 1, "tls": True}}},
        {"REDIS_POOL_SIZE": "2"},
        flags={"--redis-url": "redis://flag"},
    )
    assert found.value == Redis(url="redis://flag", pool=Pool(size=2, tls=True))
    assert found.sources == {
        "redis.url": Source("arg", "--redis-url"),
        "redis.pool.size": Source("env", "REDIS_POOL_SIZE"),
        "redis.pool.tls": Source("file"),
    }


def test_a_default_model_keeps_what_no_source_gives():
    key = Key("redis", Redis, Redis(url="redis://code", pool=Pool(size=3)))
    assert read(key, env={"REDIS_POOL_TLS": "true"}).value == Redis(
        url="redis://code", pool=Pool(size=3, tls=True)
    )


def test_a_model_that_may_be_left_out_is_made_by_one_env_var():
    key = Key("redis", Redis | None, None)
    assert read(key).value is None
    assert read(key, env={"REDIS_URL": "redis://env"}).value == Redis(url="redis://env")


def test_an_env_var_of_a_collection_is_json():
    key = Key("redises", dict[str, Redis], {})
    env = {"REDISES": '{"b": {"url": "redis://b"}}'}
    found = read(key, {"redises": {"a": {}}}, env)
    assert found.value == {"a": Redis(), "b": Redis(url="redis://b")}
    assert refused(key, env={"REDISES": "s3cret"}).splitlines()[1:] == [
        "  redises (env REDISES): must be a JSON object"
    ]


def test_every_wrong_value_is_said_at_once():
    file = {"redis": {"pool": {"size": "many"}, "uri": "x"}}
    text = refused(Key("redis", Redis), file, {"REDIS_POOL_TLS": "maybe"})
    assert {line.split(":")[0] for line in text.splitlines()[1:]} == {
        "  redis.pool.size (file)",
        "  redis.pool.tls (env REDIS_POOL_TLS)",
        "  redis.uri (file)",
    }


def test_blank_is_unset():
    key = Key("description", str, "default")
    file, env = {"description": None}, {"DESCRIPTION": " "}
    assert read(key, file, env, flags={"--description": ""}).value == "default"
    assert read(key, flags={"--description": None}).value == "default"


# --- Only this key ------------------------------------------------------------------


def test_a_neighbour_is_no_matter():
    looped: dict[str, Any] = {}
    looped["self"] = looped
    file = {
        "description": "good",
        "redis": "not a mapping",
        "nobody": {"x": "env://NOT_SET"},
        "looped": looped,
        3: "a number",
    }
    env = {"REDIS_POOL_SIZE": "many"}
    assert read(Key("description", str), file, env).value == "good"
    assert refused(Key("redis", Redis), file, env).splitlines()[1:] == [
        "  redis (file): must be a mapping, not a str"
    ]
    assert refused(Key("looped", dict[str, Any]), file).splitlines()[1:] == [
        "  looped (file): holds itself"
    ]


def test_a_file_is_read_once_and_late(tmp_path, monkeypatch):
    path = tmp_path / "app.yaml"
    file = ConfigFile(path)
    path.write_text("a: 1\nb: 2\n")
    reads = []
    parse = file_module._parse_file
    monkeypatch.setattr(
        file_module, "_parse_file", lambda *a: reads.append(a[0]) or parse(*a)
    )
    a, b = Key("a", int), Key("b", int)
    threads = [threading.Thread(target=read, args=(a, file)) for _ in range(8)]
    for each in threads:
        each.start()
    for each in threads:
        each.join()
    path.write_text("a: 3\n")
    assert (read(a, file).value, read(b, file).value) == (1, 2)
    assert unknown_keys(file, ["a"]) == ("b",)
    assert reads == [str(path)]


@pytest.mark.parametrize(
    "text, trouble",
    [
        (None, "does not exist"),
        ("a: [s3cret", "is not valid YAML at line 1, column 11"),
        ("- s3cret", "must be a mapping, not a list"),
    ],
)
def test_a_file_that_cannot_be_read(tmp_path, text, trouble):
    path = tmp_path / "app.yaml"
    if text is not None:
        path.write_text(text)
    file = ConfigFile(path)
    assert refused(Key("a", int, 1), file) == (
        f"the config did not load:\n  config file {path} {trouble}"
    )
    with pytest.raises(ConfigError, match=trouble):
        unknown_keys(file, [])


def test_a_path_is_not_taken_for_what_a_file_holds():
    with pytest.raises(TypeError, match="takes a ConfigFile"):
        read(Key("a", int, 1), "app.yaml")


def test_unknown_keys():
    file = {"$schema": "https://example.com/s.json", "redis": {}, "rediss": None, 3: 1}
    assert unknown_keys(file, ["redis", "other"]) == ("rediss", "3")
    assert unknown_keys(None, []) == ()


def test_an_unknown_name_inside_the_key_is_an_error():
    text = refused(Key("redis", Redis), {"redis": {"uri": "s3cret"}})
    assert text.splitlines()[1:] == [
        "  redis.uri (file): Extra inputs are not permitted"
    ]


# --- Flags --------------------------------------------------------------------------


def test_the_flags_of_a_key():
    class Every(Config):
        url: str = Field("x", doc="Where it is.", arg="--at")
        tls: bool | None = None
        tags: set[str]
        limits: dict[str, int]

    def said(key):
        return [(each.arg, each.kind, each.path, each.doc) for each in key.parts]

    assert said(Key("every", Every)) == [
        ("--at", "value", "every.url", "Where it is."),
        ("--every-tls", "switch", "every.tls", None),
        ("--every-tags", "repeated", "every.tags", None),
        ("--every-limits", "value", "every.limits", None),
    ]
    assert said(Key("debug", bool, doc="Say more.")) == [
        ("--debug", "switch", "debug", "Say more."),
    ]


@pytest.mark.parametrize("given, value", [(True, True), (False, False), ("no", False)])
def test_a_switch(given, value):
    key = Key("debug", bool, not value)
    assert read(key, flags={"--debug": given}).value is value


@pytest.mark.parametrize(
    "kind, given, value",
    [
        (list[str], ["a", "b,c", "[1]"], ["a", "b,c", "[1]"]),
        (list[str], ("a",), ["a"]),
        (list[str], '["a", "b"]', ["a", "b"]),
        (list[int] | None, ["1", "2"], [1, 2]),
        (tuple[int, dict[str, int]], ["1", '{"a": 2}'], (1, {"a": 2})),
        (list[Pool], ['{"size": 1}', "{}"], [Pool(size=1), Pool()]),
        (list[str], [], ["default"]),
    ],
)
def test_a_repeated_flag(kind, given, value):
    default = ["default"] if kind == list[str] else None
    key = Key("many", kind, default) if default else Key("many", kind)
    assert read(key, flags={"--many": given}).value == value


def test_wrong_flags():
    pools = Key("pools", list[Pool])
    assert refused(pools, flags={"--pools": ["{}", "s3cret"]}).splitlines()[1] == (
        "  pools (arg --pools): each must be JSON of its type"
    )
    text = refused(Key("port", int), flags={"--port": "s3cret"})
    assert "port (arg --port): Input should be a valid integer" in text
    assert "s3cret" not in text


def test_another_keys_flags_are_let_be():
    flags = {"--redis-url": "x", "--b": "y"}
    assert read(Key("b", str), flags=flags).value == "y"


# --- References ---------------------------------------------------------------------


def test_env_and_file_references(tmp_path):
    (tmp_path / "password").write_text("from a file\n")
    env = {"USER_NAME": "u", "LOGIN_PASSWORD": f"file://{tmp_path}/password"}

    class Referring(Config):
        user: str = Field(references=True)
        password: SecretStr

    found = read(Key("login", Referring), {"login": {"user": "env://USER_NAME"}}, env)
    assert found.value.user == "u"
    assert found.value.password.get_secret_value() == "from a file"
    assert found.sources["login.password"] == Source("env", "LOGIN_PASSWORD")


def test_a_reference_that_finds_nothing():
    text = refused(Key("token", SecretStr), {"token": "env://NOT_SET"})
    assert text.splitlines()[1:] == ["  token (file): no env var NOT_SET"]


def resolver(**schemes: Any) -> Resolver:
    return Resolver({}, Path.cwd(), schemes)


def test_a_scheme_of_the_callers():
    asked = []

    def op(reference: str) -> str:
        asked.append(reference)
        return {"op://v/a": "one", "op://v/b": "two", "op://v/c": "3"}[reference]

    class Referring(Config):
        secret: SecretStr
        many: list[SecretStr]
        plain: int = Field(references=True)
        text: str = "x"

    file = {
        "secret": "op://v/a",
        "many": ["op://v/b", "as it is"],
        "plain": "op://v/c",
        "text": "op://v/never",
    }
    found = read(Key("it", Referring), {"it": file}, resolver=resolver(op=op)).value
    assert found.secret.get_secret_value() == "one"
    assert [each.get_secret_value() for each in found.many] == ["two", "as it is"]
    assert (found.plain, found.text) == (3, "op://v/never")
    assert "op://v/never" not in asked


def test_a_reference_of_a_neighbour_is_not_read():
    def boom(reference: str) -> str:
        raise AssertionError(reference)

    file = {"token": "op://v/a", "name": "n"}
    assert read(Key("name", str), file, resolver=resolver(op=boom)).value == "n"


@pytest.mark.parametrize("kind", [SecretStr, dict[str, SecretStr], list[SecretStr]])
def test_an_unknown_scheme_is_an_error_that_does_not_show_it(kind):
    value: Any = "vault://s3cret"
    if kind != SecretStr:
        value = {"a": value} if kind == dict[str, SecretStr] else [value]
    text = refused(
        Key("token", kind), {"token": value}, resolver=resolver(op=lambda _: "x")
    )
    assert "(file): no connection answers this value's prefix" in text
    assert text.endswith("the prefixes are env://, file://, op://")
    assert "s3cret" not in text and "vault" not in text


def test_a_scheme_that_fails():
    def op(reference: str) -> str:
        if reference == "op://none":
            raise KeyError("s3cret")
        if reference == "op://no":
            raise ConfigError("nobody is signed in")
        if reference == "op://blank":
            return " "
        raise RuntimeError("a bug")

    key, given = Key("token", SecretStr), {"resolver": resolver(op=op)}
    for name, why in (
        ("none", "nothing at op://none"),
        ("no", "op://no: nobody is signed in"),
        ("blank", "blank text at op://blank"),
    ):
        text = refused(key, {"token": f"op://{name}"}, **given)
        assert text.splitlines()[1:] == [f"  token (file): {why}"]
    with pytest.raises(RuntimeError, match="a bug"):
        read(key, {"token": "op://bug"}, **given)


def test_a_reference_that_may_be_missing():
    class Referring(Config):
        token: SecretStr | None = Field(None, references="optional")

    def op(reference: str) -> str:
        raise LookupError

    file = {"it": {"token": "op://v/a"}}
    found = read(Key("it", Referring), file, resolver=resolver(op=op))
    with pytest.raises(ConfigError, match="nothing at op://v/a"):
        found.value.token.get_secret_value()


def test_a_scheme_is_named_without_its_slashes():
    with pytest.raises(ValueError, match="isn't a scheme"):
        resolver(**{"op://": lambda _: "x"})


def test_text_from_a_reference_is_never_shown():
    key = Key("port", Annotated[int, Field(references=True)])
    text = refused(key, {"port": "op://v/port"}, resolver=resolver(op=lambda _: "s3c"))
    assert "port (file): op://v/port: Input should be a valid integer" in text
    assert "s3c" not in text


def test_a_secret_is_never_shown():
    class Strict(Config):
        password: SecretStr = Field(min_length=20)
        parts: dict[str, SecretStr]

    text = refused(
        Key("login", Strict),
        {"login": {"parts": {"s3cret": []}}},
        {"LOGIN_PASSWORD": "s3cret"},
    )
    assert "login.password (env LOGIN_PASSWORD): Value should have at least 20" in text
    assert "login.parts (file)" in text and "s3cret" not in text


# --- Names: the default ones --------------------------------------------------------


def names(key: Key) -> list[tuple[str | None, str | None]]:
    schema = key.schema()
    parts = schema.get("properties", {"": schema}).values()
    return [(each.get("env"), each.get("arg")) for each in parts]


def test_default_names():
    class Deep(Config):
        base_url: str = "x"
        own: str = Field("x", env="OWN", arg="--mine")
        half: str = Field("x", env="HALF")
        spelt: str = Field("x", alias="spelt-out")
        either: str = Field("x", validation_alias=AliasChoices("one", "two"))

    assert names(Key("description", str)) == [("DESCRIPTION", "--description")]
    assert names(Key("site_name", str)) == [("SITE_NAME", "--site-name")]
    assert names(Key("x", str, env="Y")) == [("Y", "--x")]
    assert names(Key("deep", Deep)) == [
        ("DEEP_BASE_URL", "--deep-base-url"),
        ("OWN", "--mine"),
        ("HALF", "--deep-half"),
        ("DEEP_SPELT_OUT", "--deep-spelt-out"),
        (None, None),
    ]
    found = read(Key("deep", Deep), env={"DEEP_SPELT_OUT": "y", "OWN": "z"}).value
    assert (found.spelt, found.own) == ("y", "z")


@pytest.mark.parametrize(
    "name",
    [
        *("path", "home", "user", "logname", "shell", "pwd", "mail", "editor"),
        *("lang", "tz", "term", "tmpdir", "hostname", "host", "username"),
    ],
)
def test_a_name_that_the_system_sets_is_refused_unless_stated(name):
    with pytest.raises(TypeError, match=f"^{name}: its default name would be"):
        Key(name, str)
    with pytest.raises(TypeError, match="state another with env="):
        Key(name, str, arg="--mine")
    assert read(Key(name, str, env="MINE"), env={"MINE": "x"}).value == "x"
    same = Key(name, str, env=name.upper())
    assert read(same, env={name.upper(): "x"}).value == "x"


def test_a_field_may_have_the_name_of_a_system_variable():
    class Site(Config):
        path: str = "/"

    assert read(Key("site", Site), env={"PATH": "/bin", "SITE_PATH": "/x"}).value == (
        Site(path="/x")
    )


def test_the_names_of_the_config_file_have_to_be_stated():
    class Settings(Config):
        file: str = "x"

    with pytest.raises(TypeError, match=r"config\.file: .*CONFIG_FILE, which names"):
        Key("config", Settings)
    key = Key("config_file", str, env="CONFIG_FILE", arg="--config-file")
    assert read(key, env={"CONFIG_FILE": "a.yaml"}).value == "a.yaml"


def test_two_settings_of_one_name_are_refused():
    class Clash(Config):
        pool_size: int = 1
        pool: Pool = Pool()

    with pytest.raises(ValueError, match="REDIS_POOL_SIZE' is declared by both"):
        Key("redis", Clash)


def test_a_model_in_a_dict_may_state_names_that_are_not_read():
    class Client(Config):
        token: str = Field("none", env="CLIENT_TOKEN")

    key, env = Key("clients", dict[str, Client], {}), {"CLIENT_TOKEN": "x"}
    assert read(key, {"clients": {"a": {}}}, env).value == {"a": Client()}
    assert [each.arg for each in key.parts] == ["--clients"]
    assert read(Key("client", Client), env=env).value.token == "x"
