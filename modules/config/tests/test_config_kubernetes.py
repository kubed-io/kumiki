"""The env vars that Kubernetes writes for each Service beside a pod."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from kubed.config import Config, Field, Key, Resolver, reference_of

pytestmark = pytest.mark.unit


class Redis(Config):
    host: str = "localhost"
    port: int = 6379


BESIDE = {
    "REDIS_SERVICE_HOST": "192.0.2.1",
    "REDIS_SERVICE_PORT": "6379",
    "REDIS_PORT": "tcp://192.0.2.1:6379",
    "REDIS_PORT_6379_TCP": "tcp://192.0.2.1:6379",
}


@pytest.mark.parametrize("protocol", ["tcp", "udp", "sctp"])
def test_a_default_name_that_kubernetes_wrote_is_skipped(protocol):
    env = BESIDE | {"REDIS_PORT": f"{protocol}://192.0.2.1:6379"}
    found = Key("redis", Redis).read({"redis": {"port": 7}}, environ=env)
    assert (found.value.port, str(found.sources["redis.port"])) == (7, "file")


def test_what_somebody_set_counts():
    key = Key("redis", Redis)
    assert key.read(environ=BESIDE | {"REDIS_PORT": "1"}).value.port == 1
    alone = {"REDIS_PORT": "tcp://192.0.2.1:6379"}  # with no Service of that name
    with pytest.raises(ValueError, match=r"redis.port \(env REDIS_PORT\)"):
        key.read(environ=alone)


def test_a_stated_name_is_never_skipped():
    class Stated(Config):
        port: str = Field("", env="REDIS_PORT")

    for key in (Key("redis", Stated), Key("where", str, "", env="REDIS_PORT")):
        assert "tcp://192.0.2.1:6379" in str(key.read(environ=BESIDE).value)


def test_a_name_of_two_words_and_a_key_of_its_own():
    env = {"RABBIT_MQ_PORT": "tcp://192.0.2.1:1", "RABBIT_MQ_SERVICE_HOST": "192.0.2.1"}
    assert Key("rabbit_mq_port", int, 5).read(environ=env).value == 5


def test_a_key_up_to_its_references():
    class Db(Config):
        password: SecretStr
        port: int = Field(1, references=True)

    key, file = Key("db", Db), {"db": {"password": "op://v/a", "port": "op://v/b"}}
    merged = key.merged(file, environ={}, schemes=["op"])
    first, _ = merged.references
    assert (str(first), first.uri, first.scheme) == (
        "db.password (file)",
        "op://v/a",
        "op",
    )
    assert "op://" not in repr(first) + repr(merged)
    texts = {"op://v/a": "s3cret", "op://v/b": "2"}
    found = merged.resolved(Resolver({}, None, {"op": texts.__getitem__})).value  # type: ignore[arg-type]
    assert found.port == 2 and reference_of(found.password) == first
    assert reference_of(SecretStr("op://v/a")) is None
    assert [e.path for e in key.merged(file, environ={}).references] == ["db.password"]
