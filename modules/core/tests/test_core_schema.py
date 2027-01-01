"""``app schema``: the JSON Schema of the whole config file, and nothing read for it."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import json

import pytest
import yaml
from test_core_keys import PAGE, RABBIT, make, nothing_set

from kubed.core.errors import Missing, Miswired

jsonschema = pytest.importorskip("jsonschema")
pytestmark = pytest.mark.unit

OP = """
from kubed.core import reference
from pydantic import SecretStr
class Plug(KubedModule): ...
setting("token", SecretStr)
class Client: ...
@provide
def client() -> Client: raise RuntimeError("a client was built")
@reference("op")
def op(uri, client: Client): raise RuntimeError("it was asked")
"""


@pytest.fixture
def schema(make, capsys):
    def schema(source: str = "", *words: str, **modules: str):
        app, _ = make(source, **modules)
        assert app.run("schema", *words) == 0
        read = [str(each) for each in app.container.built]
        assert not [each for each in read if "Setting" in each]
        return json.loads(capsys.readouterr().out)

    return schema


def test_every_key_and_nothing_read(schema, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("TOKEN", "op://v/a")
    monkeypatch.setenv("RABBITMQ_SIZE", "not a number")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "not-there.yaml"))
    found = schema(PAGE, plug=RABBIT, op=OP)
    assert list(found["properties"]) == ["$schema", "token", "rabbitmq", "description"]
    assert "required" not in found
    assert caplog.text == ""


def test_an_editor_can_check_a_file_by_it(schema):
    check = jsonschema.Draft202012Validator(schema(PAGE, plug=RABBIT, op=OP))

    def wrong(text: str) -> list[str]:
        return [each.json_path for each in check.iter_errors(yaml.safe_load(text))]

    assert wrong("$schema: ./schema.json\ndescription: x\ntoken: op://v/a") == []
    assert wrong("rabbitmq: {size: many}") == ["$.rabbitmq.size"]
    assert wrong("rabbitmq: {urll: x}") == ["$.rabbitmq"]
    assert wrong("descripton: x") == ["$"]


def test_it_is_of_what_counts(schema):
    keys = schema(
        "remove(Setting, 'token')\nmove(Setting, 'rabbitmq', 'broker')\n"
        "setting('name', int, default=1)",
        plug=RABBIT,
        op=OP,
        other="class Plug(KubedModule): ...\nsetting('name', str, default='x')",
    )["properties"]
    assert set(keys) == {"$schema", "broker", "name"}
    assert keys["broker"]["properties"]["url"]["env"] == "BROKER_URL"
    assert keys["name"]["type"] == "integer"


def test_an_app_without_a_key(schema):
    assert set(schema()["properties"]) <= {"$schema"}


def test_what_cannot_be_one_schema(make):
    plug = "class Plug(KubedModule): ...\nsetting('name', str, default='x')\n"
    app, _ = make(one=plug, two=plug)
    with pytest.raises(Missing, match="more than one module"):
        app.run("schema")
    app, _ = make(
        "setting('a', str, default='', env='X')\nsetting('b', str, default='', env='X')",
        name="b",
    )
    with pytest.raises(Miswired, match="env var X"):
        app.run("schema")
    app, _ = make(
        PAGE
        + "from collections.abc import Callable\nsetting('fn', Callable[[], int], default=None)",
        name="c",
    )
    with pytest.raises(Miswired, match=r"no schema: fn: its type has no JSON Schema$"):
        app.run("schema")


def test_a_secrets_default_is_left_out(schema):
    found = schema(
        "from pydantic import SecretStr\nsetting('pin', SecretStr, default='s3cret')"
    )
    assert "s3cret" not in json.dumps(found)


def test_an_app_has_its_own_or_none(make, capsys):
    app, _ = make("@command\ndef schema(): return 'mine'")
    assert app.run("schema") == 0
    assert capsys.readouterr().out == "mine\n"
    app, _ = make("remove(Command, 'schema')", name="none")
    with pytest.raises(Missing, match="no command 'schema'"):
        app.run("schema")
