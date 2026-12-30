"""Fixtures shared by every test."""

from __future__ import annotations

import logging
import os

import pytest
from store_fixtures import (  # noqa: F401 - fixtures, taken by name
    _redis_parts,
    bounded,
    engine,
    engine_name,
    inbox,
    store,
)

from kubed.mcp.delivery import request
from kubed.mcp.settings.config import _REMOVED_ENV, _compose


@pytest.fixture(autouse=True)
def forget_warnings():
    """Warn-once is process-wide: each test starts having warned of nothing."""
    request._warned.clear()
    yield


@pytest.fixture(autouse=True)
def no_config_from_the_runner(monkeypatch):
    """A server built without ``environ=`` reads ``CONFIG_FILE`` and its items' env
    vars from the process (``TRANSPORT``, the config's own item, then the built-in
    sections' ``HOST``, ``PORT``, ``LOG_LEVEL`` and the ``TELEMETRY_*``, ``DELIVERY_*``
    and ``STORE_*`` ones, which ``_compose([]).items`` yields), and a CI runner may
    have set any of them, or a removed one (``_REMOVED_ENV``, which fails a load): each
    test starts with none of them set."""
    monkeypatch.delenv("CONFIG_FILE", raising=False)
    for item in _compose([]).items:
        if item.env is not None:
            monkeypatch.delenv(item.env, raising=False)
    for name in _REMOVED_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def quiet_signals(no_gc_pause_logs, no_probe):
    """No GC pause warning and no Pyroscope probe: see ``telemetry_fixtures``."""


@pytest.fixture
def ran(monkeypatch, root_logging, logs_kept) -> list[dict]:
    """FastMCP's run, recorded. ``run()`` sets the root level, which is put back."""
    calls: list[dict] = []
    monkeypatch.setattr(
        "fastmcp.FastMCP.run", lambda self, **kwargs: calls.append(kwargs)
    )
    return calls


@pytest.fixture
def store_environ(engine_name) -> dict[str, str]:  # noqa: F811 - the imported fixture
    """The ``environ=`` of a server on ``engine_name``: ``STORE_ENGINE``, and on
    ``redis`` the ``REDIS_*`` parts of ``STORE_TEST_REDIS_URL``."""
    environ = {"STORE_ENGINE": engine_name}
    if engine_name == "redis":
        parts = _redis_parts(os.environ["STORE_TEST_REDIS_URL"])
        environ |= {
            "REDIS_HOST": parts["host"],
            "REDIS_PORT": str(parts["port"]),
            "REDIS_DB": str(parts["db"]),
        }
        if "username" in parts:
            environ["REDIS_USERNAME"] = parts["username"]
        if "password" in parts:
            environ["REDIS_PASSWORD"] = parts["password"]
        if parts.get("ssl"):
            environ["REDIS_SSL"] = "true"
    return environ


@pytest.fixture
def records_of(caplog):
    """``records_of("kubed.mcp.skills", ...)``: the captured records of those loggers
    (and their children) only, so another logger's warning can't fail a count. It does
    not shield ``kubed.mcp.telemetry``, the GC watcher's own logger: ``no_gc_pause_logs``
    keeps a server's watcher quiet."""

    def pick(*names: str) -> list[logging.LogRecord]:
        return [
            r
            for r in caplog.records
            if any(r.name == n or r.name.startswith(n + ".") for n in names)
        ]

    return pick


@pytest.fixture(scope="session")
def metered(traced) -> object:
    """A meter provider set globally, with one in-memory reader: the call metrics' sink.

    It needs ``traced``: _sdk_configured() reads the tracer provider, so the SDK counts as
    configured and initialize() never runs.
    """
    from opentelemetry import metrics
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    metrics.set_meter_provider(provider)
    # set_meter_provider only warns when one was set before: it must be this one.
    assert metrics.get_meter_provider() is provider
    return reader
