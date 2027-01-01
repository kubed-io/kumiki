"""``server.public_url``: the address that an app is reached by."""

from __future__ import annotations

import pytest

from kubed.config import ConfigError, Key
from kubed.http.serving.section import HttpSettings

pytestmark = pytest.mark.unit


def _read(given):
    return Key("server", HttpSettings).read(environ=given).value.public_url


def test_it_is_an_address_or_nothing():
    assert _read({}) is None
    assert _read({"PUBLIC_URL": "https://weather.example.com/"}) == (
        "https://weather.example.com"
    )
    assert _read({"PUBLIC_URL": "http://[::1]:8000/app"}) == "http://[::1]:8000/app"


@pytest.mark.parametrize(
    "wrong",
    [
        "weather.example.com",
        "ftp://weather.example.com",
        "https://",
        "https://bob:hunter2@weather.example.com",
        "https://weather.example.com:port",
    ],
)
def test_what_is_no_address_is_refused(wrong):
    with pytest.raises(ConfigError, match="public_url") as failed:
        _read({"PUBLIC_URL": wrong})
    assert "hunter2" not in str(failed.value)


@pytest.mark.parametrize(
    "given", ["flows, *.tools.svc,", '["flows", "*.tools.svc"]', "flows,*.tools.svc"]
)
def test_more_names_as_a_person_types_them(given):
    read = Key("server", HttpSettings).read(environ={"ALLOWED_HOSTS": given})
    assert read.value.allowed_hosts == ["flows", "*.tools.svc"]


@pytest.mark.parametrize(
    "wrong", ["http://flows", "flows/mcp", "a b", "bob@flows", "[flows"]
)
def test_what_is_no_name_is_refused(wrong):
    with pytest.raises(ConfigError, match="allowed_hosts"):
        Key("server", HttpSettings).read(environ={"ALLOWED_HOSTS": wrong})
