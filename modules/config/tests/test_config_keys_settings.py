"""What sets each part of a key, and what may be said of it."""

from __future__ import annotations

import enum
from typing import Any

import pytest
from pydantic import SecretStr

from kubed.config import Config, Field, Key, Setting

pytestmark = pytest.mark.unit


class Pool(Config):
    size: int = 5


class Redis(Config):
    url: str = Field("x", doc="Where it is.", env="AT")
    tls: bool | None = None
    pool: Pool = Pool()


class Login(Config):
    user: str
    password: SecretStr = Field("s3cret")


class Mode(enum.StrEnum):
    FAST = "fast"


def boom() -> Any:
    raise AssertionError


def defaults(key: Key) -> dict[str, tuple[Any, bool]]:
    return {each.path: (each.default, each.required) for each in key.settings}


def test_the_settings_of_a_key():
    redis, tls, size = Key("redis", Redis).settings
    assert redis == Setting(
        *("redis.url", str, "AT", "--redis-url", "value", "Where it is.", "x")
    )
    assert tls == Setting(
        *("redis.tls", bool | None, "REDIS_TLS", "--redis-tls", "switch", None)
    )
    assert (size.path, size.env, size.default) == (
        *("redis.pool.size", "REDIS_POOL_SIZE", 5),
    )


def test_a_default_that_is_given_goes_before_the_classes():
    key = Key("redis", Redis, Redis(url="code", pool=Pool(size=9)))
    assert [each.default for each in key.settings] == ["code", None, 9]
    assert [e.default for e in Key("redis", Redis, {"url": "a"}).settings] == [
        "a",
        None,
        5,
    ]
    assert [e.default for e in Key("redis", Redis | None, None).settings] == [
        "x",
        None,
        5,
    ]


def test_one_that_has_none():
    assert defaults(Key("login", Login))["login.user"] == (None, True)
    given = Key("login", Login, Login(user="u"))
    assert defaults(given)["login.user"] == ("u", False)


@pytest.mark.parametrize(
    "key",
    [
        Key("it", SecretStr, "s3cret"),
        Key("it", SecretStr | None, SecretStr("s3cret")),
        Key("it", dict[str, SecretStr], {"a": "s3cret"}),
        Key("it", list[SecretStr], ["s3cret"]),
        Key("it", list[Login], [{"user": "u", "password": "s3cret"}]),
        Key("it", Login, {"user": "u", "password": "s3cret"}),
        Key("it", dict[str, str], {"password": "s3cret"}),
        Key("it", str, "amqp://guest:s3cret@example.com"),
        Key("it", list[str], ["https://example.com?token=s3cret"]),
    ],
)
def test_a_secret_is_never_in_a_default(key):
    assert "s3cret" not in repr(key.settings)


def test_a_default_that_is_made_is_not_made_for_this():
    class Made(Config):
        at: list[int] = Field(default_factory=boom)
        pool: Pool = Field(default_factory=boom)

    assert set(defaults(Key("made", Made)).values()) == {(None, False)}


def test_an_enum_stays_one():
    assert Key("mode", Mode, Mode.FAST).settings[0].default is Mode.FAST
