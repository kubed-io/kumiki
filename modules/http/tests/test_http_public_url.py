"""``server.public_url``: the address that an app is reached by."""

from __future__ import annotations

import pytest

from kubed.core import App
from kubed.core.errors import Misconfigured
from kubed.http.serving.settings import HttpSettings

pytestmark = pytest.mark.unit


def read(environ):
    """The setting as an app has it that is started with these env vars."""
    with pytest.MonkeyPatch.context() as patch:
        for name, value in environ.items():
            patch.setenv(name, value)
        app = App("x", autoload=False, args=[])
        app.load("http")
        return app.config[HttpSettings]


def _read(given):
    return read(given).public_url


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
    with pytest.raises(Misconfigured, match="public_url") as failed:
        _read({"PUBLIC_URL": wrong})
    assert "hunter2" not in str(failed.value)


@pytest.mark.parametrize(
    "given", ["flows, *.tools.svc,", '["flows", "*.tools.svc"]', "flows,*.tools.svc"]
)
def test_more_names_as_a_person_types_them(given):
    found = read({"ALLOWED_HOSTS": given})
    assert found.allowed_hosts == ["flows", "*.tools.svc"]


@pytest.mark.parametrize(
    "wrong", ["http://flows", "flows/mcp", "a b", "bob@flows", "[flows"]
)
def test_what_is_no_name_is_refused(wrong):
    with pytest.raises(Misconfigured, match="allowed_hosts"):
        read({"ALLOWED_HOSTS": wrong})
