"""Fixtures shared by every test."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator

import pytest
from store_fixtures import (  # noqa: F401 - fixtures, taken by name
    _redis_parts,
    bounded,
    engine,
    engine_name,
    inbox,
    store,
)

from kubed.mcp import request
from kubed.mcp._config import _REMOVED_ENV, _compose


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
def no_gc_pause_logs(monkeypatch):
    """A server built by a test never warns of a GC pause: a slow runner's real pause
    would land on ``kubed.mcp.telemetry`` and break tests counting its warnings.
    ``test_gc_metrics`` builds ``_GcMonitor`` from ``kubed.telemetry.otel.gc_monitor``, threshold intact."""
    import functools
    import math

    from kubed.telemetry.otel import otel as _otel

    monkeypatch.setattr(
        _otel, "_GcMonitor", functools.partial(_otel._GcMonitor, threshold=math.inf)
    )


@pytest.fixture(autouse=True)
def no_probe(request, monkeypatch):
    """No Pyroscope probe, unless the test is marked ``probe``.

    Autouse because the fake pyroscope's addresses are real hostnames, which a started
    probe would look up and connect to.
    """
    if request.node.get_closest_marker("probe"):
        return
    monkeypatch.setattr(
        "kubed.telemetry.signals.signals._start_probe", lambda address: None
    )


@pytest.fixture
def ran(monkeypatch, root_logging, logs_kept) -> list[dict]:
    """FastMCP's run, recorded. ``run()`` sets the root level, which is put back."""
    calls: list[dict] = []
    monkeypatch.setattr(
        "fastmcp.FastMCP.run", lambda self, **kwargs: calls.append(kwargs)
    )
    return calls


@pytest.fixture
def root_logging(monkeypatch):
    """The root logger's level and handlers, put back after the test.

    The level goes back through ``setLevel``, which clears every logger's cache of what
    it is enabled for.
    """
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", list(root.handlers))
    level = root.level
    yield root
    root.setLevel(level)


@pytest.fixture
def logs_kept():
    """A test that runs the logging setup: root's and the libraries' handlers, levels,
    filters and ``propagate`` come back after it, and ``LOGS`` forgets everything.

    Take it before the loggers the test names are touched: ``logs_kept.watch(name)``
    adds one the fixture doesn't know.
    """
    import fastmcp  # noqa: F401  (its handler exists before the snapshot)

    from kubed.mcp.logs import HELD_LOGGERS, LIBRARY_LOGGERS, LOGS, TRAFFIC_LOGGERS

    saved: dict[str, tuple] = {}
    # every logger there already is, the libraries' own levels and filters included
    for name, existing in list(logging.root.manager.loggerDict.items()):
        if isinstance(existing, logging.Logger):
            saved[name] = (
                list(existing.handlers),
                existing.level,
                list(existing.filters),
                existing.propagate,
            )

    def watch(name: str) -> None:
        if name in saved:
            return
        lg = logging.getLogger(name)
        saved[name] = (list(lg.handlers), lg.level, list(lg.filters), lg.propagate)

    class Kept:
        pass

    Kept.watch = staticmethod(watch)  # type: ignore[attr-defined]
    root = logging.getLogger()
    root_state = (list(root.handlers), root.level)
    for name in (*LIBRARY_LOGGERS, *TRAFFIC_LOGGERS, *HELD_LOGGERS):
        watch(name)
    LOGS._reset()
    yield Kept
    LOGS._reset()
    root.handlers[:] = root_state[0]
    root.setLevel(root_state[1])
    for name, lg in list(logging.root.manager.loggerDict.items()):
        if name not in saved and isinstance(lg, logging.Logger):
            lg.setLevel(logging.NOTSET)  # the test's own: a level and filters it set
            lg.filters[:] = []
    for name, (handlers, level, filters, propagate) in saved.items():
        lg = logging.getLogger(name)
        lg.handlers[:] = handlers
        lg.setLevel(level)
        lg.filters[:] = filters
        lg.propagate = propagate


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


# An SDK someone configured before the server started, as opentelemetry-instrument does.
# A tracer provider is set once per process, so from the first test that asks for it,
# it stays set for the rest of the session: tests of the initialize() path patch
# _sdk_configured rather than rely on an unconfigured process.


@pytest.fixture(scope="session")
def traced() -> Iterator[tuple[object, object]]:
    """A tracer provider set globally, and the exporter its spans go to."""
    from opentelemetry import trace
    from opentelemetry.instrumentation.logging import LoggingInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON

    exporter = InMemorySpanExporter()
    # Set up before _clean runs: the shell's OTEL_* (a sampler, OTEL_SDK_DISABLED) go.
    with pytest.MonkeyPatch.context() as env:
        for name in [n for n in os.environ if n.startswith("OTEL_")]:
            env.delenv(name)
        provider = TracerProvider(
            sampler=ALWAYS_ON,
            resource=Resource.create({"service.name": "preset"}),
        )
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    # set_tracer_provider only warns when one was set before: it must be this one.
    assert trace.get_tracer_provider() is provider
    yield provider, exporter
    if LoggingInstrumentor().is_instrumented_by_opentelemetry:
        LoggingInstrumentor().uninstrument()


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
