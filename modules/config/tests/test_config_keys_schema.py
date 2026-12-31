"""The JSON Schema of one key, and of many put together."""

from __future__ import annotations

import enum
from typing import Any, Literal

import pytest
from pydantic import SecretStr

from kubed.config import Config, Field, Key, keys_schema

jsonschema = pytest.importorskip("jsonschema")
pytestmark = pytest.mark.unit


class Pool(Config):
    size: int = Field(5, ge=1, references=True)


class Redis(Config):
    """Where the cache is."""

    url: str
    password: SecretStr | None = None
    pool: Pool | None = None


class Color(enum.Enum):
    RED = "red"


def takes(schema: dict[str, Any], value: Any) -> bool:
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema).is_valid(value)


def test_one_key_of_a_plain_type():
    assert Key("tags", list[str], ["a"], doc="Its tags.").schema() == {
        "title": "Tags",
        "description": "Its tags.",
        "type": "array",
        "items": {"type": "string"},
        "default": ["a"],
        "env": "TAGS",
        "arg": "--tags",
    }


def test_the_names_of_one_class_differ_by_where_it_is():
    class Two(Config):
        first: Pool = Pool()
        second: Pool = Pool()

    schema = keys_schema([Key("a", Redis), Key("b", Redis), Key("two", Two)])
    keys = schema["properties"]
    assert [keys[k]["properties"]["url"]["env"] for k in ("a", "b")] == [
        "A_URL",
        "B_URL",
    ]
    optional = keys["b"]["properties"]["pool"]["anyOf"][0]
    assert optional["properties"]["size"]["arg"] == "--b-pool-size"
    two = keys["two"]["properties"]
    assert [each["properties"]["size"]["env"] for each in two.values()] == [
        "TWO_FIRST_SIZE",
        "TWO_SECOND_SIZE",
    ]
    assert "$defs" not in schema


def test_the_schema_reads_no_value(monkeypatch):
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("read")

    class Made(Config):
        a: str = Field(default_factory=boom)

    monkeypatch.setenv("MADE_A", "s3cret")
    schema = Key("made", Made).schema()
    assert schema["properties"]["a"]["env"] == "MADE_A"
    assert "s3cret" not in str(schema)


def test_nothing_is_required_in_the_file():
    """RULE-18: it may come from an env var or a flag."""

    class Required(Config):
        required: str

    keys = [Key("r", Redis), Key("many", dict[str, Required]), Key("q", Required)]
    schema = keys_schema(keys)
    assert takes(schema, {}) and takes(schema, {"r": {}, "many": {"a": {}}, "q": {}})
    assert not takes(schema, {"nobody": 1})
    assert not takes(schema, {"r": {"uri": "x"}})
    assert schema["properties"]["q"]["properties"]["required"]["env"] == "Q_REQUIRED"


REF = "env://SOMETHING"


@pytest.mark.parametrize(
    "kind, good, bad",
    [
        (int, [1, REF], ["x", {}]),
        (int | None, [1, None, REF], ["x"]),
        (Literal["a", "b"], ["a", REF], ["c"]),
        (Color, ["red", REF], ["blue"]),
        (list[int], [[1, REF]], [REF, ["x"]]),
        (tuple[int, bool], [[REF, REF]], [["x", True]]),
        (dict[str, int], [{"a": REF}], [{"a": "x"}, REF]),
        (str, ["x", REF], [1]),
        (Any, [1, "x", REF], []),
    ],
)
def test_a_reference_is_allowed_wherever_one_is_read(kind, good, bad):
    class Referring(Config):
        it: kind = Field(references=True)

    class Not(Config):
        it: kind = Field(references=False)

    schema = Key("k", Referring).schema()
    for each in good:
        assert takes(schema, {"it": each}), each
    for each in bad:
        assert not takes(schema, {"it": each}), each
    if kind is int:
        assert not takes(Key("k", Not).schema(), {"it": REF})


def test_a_narrow_secret_allows_a_reference():
    class Login(Config):
        password: SecretStr = Field("a default", min_length=40)

    schema = Key("login", Login).schema()
    assert takes(schema, {"password": REF})
    assert not takes(schema, {"password": "short"})
    assert schema["properties"]["password"]["sensitive"] is True
    assert "a default" not in str(schema)
    assert "a default" not in str(Key("token", SecretStr, "a default").schema())


def test_a_model_that_is_read_as_one_value_shows_no_names():
    class Client(Config):
        token: str = Field("none", env="CLIENT_TOKEN")

    schema = keys_schema([Key("clients", dict[str, Client]), Key("client", Client)])
    held = schema["$defs"]["Client"]["properties"]["token"]
    assert "env" not in held
    own = schema["properties"]["client"]["properties"]["token"]
    assert own["env"] == "CLIENT_TOKEN"
    alone = Key("clients", dict[str, Client]).schema()
    assert takes(alone, {"a": {"token": "x"}}) and not takes(alone, {"a": {"b": 1}})


class Tree(Config):
    size: int = 1
    child: Tree | None = None


def test_a_model_that_holds_itself():
    schema = Key("tree", Tree).schema()
    assert schema["properties"]["child"]["env"] == "TREE_CHILD"
    assert takes(schema, {"child": {"child": {"size": 2}}})
    assert "env" not in str(schema["$defs"])


def test_a_file_may_name_its_schema():
    schema = keys_schema([])
    assert takes(schema, {"$schema": "https://example.com/s.json"})


def test_keys_that_do_not_go_together():
    class Size(Config):
        size: int = 1

    class Flat(Config):
        pool_size: int = 1

    with pytest.raises(ValueError, match="'a' is given twice"):
        keys_schema([Key("a", str), Key("a", int)])
    with pytest.raises(ValueError, match="REDIS_POOL_SIZE' is declared by both"):
        keys_schema([Key("redis", Flat), Key("redis_pool", Size)])
