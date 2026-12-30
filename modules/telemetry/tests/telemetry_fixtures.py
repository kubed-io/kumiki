"""Fixtures and helpers that the tests of ``kubed.telemetry`` and ``kubed.mcp`` share.

The root ``conftest.py`` loads this as a plugin, so one ``traced`` provider serves the
whole session.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import types
from collections.abc import Iterator

import pytest

import kubed.telemetry.signals.signals

ADDRESS = "http://pyroscope.example.com:4040"
EVENTS: list[str | tuple[str, str]] = []


def _reset_otel() -> None:
    if (otel := sys.modules.get("kubed.telemetry.otel.otel")) is not None:
        otel._stopped = False


@pytest.fixture(name="otel_reset")
def _clean(monkeypatch) -> Iterator[None]:
    EVENTS.clear()
    monkeypatch.setattr(kubed.telemetry.signals.signals, "_running", None)
    for name in [n for n in os.environ if n.startswith("OTEL_")]:
        monkeypatch.delenv(name)
    for name in ("POD_NAMESPACE", "POD_NAME", "SERVICE_REPOSITORY", "SERVICE_GIT_REF"):
        monkeypatch.delenv(name, raising=False)
    # _set_defaults writes os.environ directly, so the whole of it is put back.
    environ = dict(os.environ)
    # A start whose stop the test never runs leaves its trace-text factory set.
    factory = logging.getLogRecordFactory()
    _reset_otel()
    yield
    _reset_otel()
    logging.setLogRecordFactory(factory)
    for name in [n for n in os.environ if n not in environ]:
        del os.environ[name]
    for name, value in environ.items():
        if os.environ.get(name) != value:
            os.environ[name] = value


@pytest.fixture(name="no_stray_initialize")
def _no_stray_initialize(request, monkeypatch) -> Iterator[None]:
    """Fail a test that ran the real initialize() in-process without saying so.

    Inside ``start`` a failed initialize() is caught and logged, so the test would pass.
    """
    if request.node.get_closest_marker("real_initialize"):
        yield
        return
    try:
        otel = importlib.import_module("kubed.telemetry.otel.otel")
    except ImportError:
        yield
        return
    calls: list[dict] = []
    monkeypatch.setattr(otel, "initialize", lambda **kwargs: calls.append(kwargs))
    yield
    if calls:
        pytest.fail(f"initialize() ran in-process, unmarked: {calls}")


@pytest.fixture
def pyroscope(monkeypatch) -> list[dict]:
    """A fake pyroscope module; the fixture is the list of configure() calls."""
    calls: list[dict] = []
    module = types.ModuleType("pyroscope")

    def configure(**kwargs) -> None:
        calls.append(kwargs)
        EVENTS.append("profiles started")

    def shutdown() -> None:
        EVENTS.append("profiles stopped")

    module.configure = configure
    module.shutdown = shutdown
    monkeypatch.setitem(sys.modules, "pyroscope", module)
    return calls


def assert_safe(records: list[logging.LogRecord], secret: str) -> None:
    """No record carries a traceback, and none shows ``secret``."""
    formatter = logging.Formatter("%(message)s")
    for record in records:
        assert record.exc_info is None
        assert record.exc_text is None
        assert secret not in formatter.format(record)


def _raise_secret(*args, **kwargs) -> None:
    raise RuntimeError("https://user:s3cret@otlp.example.com")


# Span profiles (TEL-14): with both signals on, each root span tags the profile samples
# taken while it runs. The SDK can't remove a processor, so every link a test adds stays
# on the session's provider, closed: none of these tests may see one an earlier test left.


@pytest.fixture
def span_profiles(pyroscope, monkeypatch) -> types.ModuleType:
    """A fake pyroscope.otel, whose processor records each root span's start and end."""
    from opentelemetry.sdk.trace import SpanProcessor

    module = types.ModuleType("pyroscope.otel")

    class PyroscopeSpanProcessor(SpanProcessor):
        # The real one's test: only a root span tags the thread. Recording every span
        # would hide which spans are roots: in-process both the client's span and the
        # server's are, the server's by its remote parent from the request's _meta.
        @staticmethod
        def _root(span) -> bool:
            return span.parent is None or span.parent.is_remote

        def on_start(self, span, parent_context=None) -> None:
            if self._root(span):
                EVENTS.append(("start", span.name))

        def on_end(self, span) -> None:
            if self._root(span):
                EVENTS.append(("end", span.name))

    module.PyroscopeSpanProcessor = PyroscopeSpanProcessor
    monkeypatch.setitem(sys.modules, "pyroscope.otel", module)
    return module


def _added(monkeypatch, provider) -> list[object]:
    """Each span processor added to ``provider`` from now on, then added as asked."""
    added: list[object] = []
    add = provider.add_span_processor

    def record(processor) -> None:
        added.append(processor)
        add(processor)

    monkeypatch.setattr(provider, "add_span_processor", record)
    return added


# -- garbage collection (TEL-23) ----------------------------------------------


def gc_monitors() -> list[object]:
    """The GC monitors registered in ``gc.callbacks``."""
    import gc

    from kubed.telemetry.otel.gc_monitor import _GcMonitor

    return [
        callback
        for callback in gc.callbacks
        if isinstance(getattr(callback, "__self__", None), _GcMonitor)
    ]


def _record_raising(text: str) -> logging.LogRecord:
    try:
        raise ValueError(text)
    except ValueError:
        exc_info = sys.exc_info()
    return logging.LogRecord(
        "fastmcp.server.server", logging.ERROR, __file__, 1, "failed", None, exc_info
    )


@pytest.fixture
def no_gc_pause_logs(monkeypatch):
    """A started server never warns of a GC pause: a slow runner's real pause would
    land on ``kubed.mcp.telemetry`` and break tests counting its warnings.
    ``test_telemetry_gc`` builds ``_GcMonitor`` from ``otel.gc_monitor``, threshold
    intact."""
    import functools
    import math

    from kubed.telemetry.otel import otel as _otel

    monkeypatch.setattr(
        _otel, "_GcMonitor", functools.partial(_otel._GcMonitor, threshold=math.inf)
    )


@pytest.fixture
def no_probe(request, monkeypatch):
    """No Pyroscope probe, unless the test is marked ``probe``.

    Each ``conftest.py`` asks for it, because the fake pyroscope's addresses are real hostnames, which a started
    probe would look up and connect to.
    """
    if request.node.get_closest_marker("probe"):
        return
    monkeypatch.setattr(
        "kubed.telemetry.signals.signals._start_probe", lambda address: None
    )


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
    from kubed.telemetry.logs.logs import LOGS, TRAFFIC_LOGGERS

    LOGS._load_libraries()  # a library's handler exists before the snapshot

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
    for name in (*LOGS._libraries, *TRAFFIC_LOGGERS, *LOGS._library_holds):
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
