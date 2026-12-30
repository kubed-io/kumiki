"""OpenTelemetry's configuration, what it adds to records and spans, and its stop."""

from __future__ import annotations

import importlib
import inspect
import logging
import logging.handlers
import os
import sys
import threading
import time
import types

import pytest
from telemetry_fixtures import (
    ADDRESS,
    EVENTS,
    _added,
    _raise_secret,
    assert_safe,
    gc_monitors,
)

import kubed.telemetry.otel
import kubed.telemetry.signals.signals
from kubed.telemetry.otel.otel import _TraceText
from kubed.telemetry.signals import TelemetrySettings

pytestmark = pytest.mark.usefixtures("otel_reset", "no_stray_initialize")
REPOSITORY = "https://github.com/example/server"
COMMIT = "311c15298c0c036bce9e99d306c166689c4525a9"
# Every provider initialize() sets, as _Otel's owned names them.
EVERY_KIND = frozenset({"tracer", "meter", "logger"})


def test_the_build_is_not_on_traces(monkeypatch) -> None:
    from kubed.telemetry.otel.otel import _resource_attributes

    monkeypatch.setenv("SERVICE_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("SERVICE_GIT_REF", COMMIT)
    assert _resource_attributes("", {}) == ""


# OpenTelemetry. The real configuration runs in mcp's otel_child.py: its providers are
# set once per process, and pytest's must stay unconfigured for the tests after it.


def test_resource_attributes_merge_and_encode(monkeypatch) -> None:
    from kubed.telemetry.otel.otel import _resource_attributes

    monkeypatch.setenv("POD_NAMESPACE", "tools")
    monkeypatch.setenv("POD_NAME", "sf-0")
    merged = _resource_attributes(
        "team=preset", {"team": "a", "tier": "x y,z", "k8s.pod.name": "pinned"}
    )
    pairs = dict(p.split("=", 1) for p in merged.split(","))
    assert pairs == {
        "team": "preset",
        "k8s.namespace.name": "tools",
        "k8s.pod.name": "pinned",
        "tier": "x%20y%2Cz",
    }


def test_a_tag_key_the_sdk_would_split_is_left_off(monkeypatch, caplog) -> None:
    from kubed.telemetry.otel.otel import _resource_attributes

    tags = {
        "a,team=x": "1",
        "b=c": "2",
        " team ": "3",
        " tier ": "4",
        "": "5",
        "  ": "6",
    }
    merged = _resource_attributes("team=preset", tags)
    # A key with spaces is the stripped key: it loses to one already there.
    assert merged == "team=preset,tier=4"
    records = [r for r in caplog.records if r.name.startswith("kubed.mcp")]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (
            logging.WARNING,
            "Tag left off traces: a resource attribute key can't hold ',' or '=': "
            + repr(key),
        )
        for key in ("a,team=x", "b=c", "", "  ")
    ]


def test_resource_attributes_add_nothing_when_there_is_nothing(monkeypatch) -> None:
    from kubed.telemetry.otel.otel import _resource_attributes, _set_defaults

    monkeypatch.setenv("POD_NAMESPACE", "")
    assert _resource_attributes("", {}) == ""
    _set_defaults("named", {})
    assert "OTEL_RESOURCE_ATTRIBUTES" not in os.environ


def test_defaults_fill_only_what_is_unset(monkeypatch) -> None:
    from kubed.telemetry.otel.otel import _set_defaults

    defaults = {
        "OTEL_SERVICE_NAME": "named",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_LOGS_EXPORTER": "none",
        "OTEL_PYTHON_LOG_CORRELATION": "true",
    }
    for variable in defaults:
        monkeypatch.delenv(variable, raising=False)
    _set_defaults("named", {})
    assert {v: os.environ[v] for v in defaults} == defaults
    preset = {
        "OTEL_SERVICE_NAME": "mine",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_PYTHON_LOG_CORRELATION": "false",
    }
    for variable, value in preset.items():
        monkeypatch.setenv(variable, value)
    _set_defaults("named", {})
    assert {v: os.environ[v] for v in defaults} == preset
    # Set but empty counts as unset, as _service_name reads it for profiles.
    for variable in defaults:
        monkeypatch.setenv(variable, "")
    _set_defaults("named", {})
    assert {v: os.environ[v] for v in defaults} == defaults


def test_the_handler_that_sends_records_is_the_instrumentors() -> None:
    from opentelemetry.instrumentation.logging.handler import LoggingHandler

    assert (LoggingHandler,) == kubed.telemetry.otel.otel._OTEL_HANDLERS


def test_importing_otel_raises_none_of_our_own_deprecation_warnings(
    monkeypatch,
) -> None:
    import warnings

    import opentelemetry
    import opentelemetry.sdk

    # The aliases warn once, on first import: forget them so a re-import warns again.
    monkeypatch.delitem(sys.modules, "opentelemetry._logs", raising=False)
    monkeypatch.delitem(sys.modules, "opentelemetry.sdk._logs", raising=False)
    # A from-import takes the parent's attribute first, without importing.
    monkeypatch.delattr(opentelemetry, "_logs", raising=False)
    monkeypatch.delattr(opentelemetry.sdk, "_logs", raising=False)
    monkeypatch.delitem(sys.modules, "kubed.telemetry.otel.otel", raising=False)
    monkeypatch.delattr(kubed.telemetry.otel, "otel", raising=False)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        importlib.import_module("kubed.telemetry.otel.otel")
    ours = [
        w
        for w in caught
        if issubclass(w.category, DeprecationWarning)
        and w.filename == sys.modules["kubed.telemetry.otel.otel"].__file__
    ]
    assert ours == []


@pytest.mark.parametrize(
    ("missing", "not_installed"),
    [
        ("opentelemetry", True),
        ("opentelemetry.sdk", True),
        ("opentelemetry.distro", True),
        ("opentelemetry.instrumentation", True),
        ("opentelemetry.exporter.otlp.proto.http", True),
        ("opentelemetry.logs._internal", False),
        ("opentelemetry._logs._internal", False),
        ("opentelemetry.sdk._logs", False),
        ("opentelemetry.sdk.trace", False),
        ("pyroscope", False),
    ],
)
def test_only_a_missing_extra_package_is_not_installed(missing, not_installed) -> None:
    assert kubed.telemetry.signals.signals._is_extra_missing(missing) is not_installed


def test_a_provider_that_hangs_on_shutdown_is_left_behind(monkeypatch, caplog) -> None:
    from opentelemetry import logs, metrics, trace

    import kubed.telemetry.otel.otel
    from kubed.telemetry.otel.otel import _Otel

    release = threading.Event()
    stopped: list[object] = []

    class Hanging:
        def shutdown(self) -> None:
            release.wait(10)

    class Meter:
        def shutdown(self, timeout_millis: float = 30_000) -> None:
            stopped.append(timeout_millis)

    class Logger:
        def shutdown(self) -> None:
            stopped.append("logger")

    monkeypatch.setattr(kubed.telemetry.otel.otel, "_SHUTDOWN_SECONDS", 0.1)
    monkeypatch.setattr(trace, "get_tracer_provider", Hanging)
    monkeypatch.setattr(metrics, "get_meter_provider", Meter)
    monkeypatch.setattr(logs, "get_logger_provider", Logger)
    began = time.monotonic()
    try:
        _Otel(owned=EVERY_KIND, logging_instrumented=False).stop()
        assert time.monotonic() - began < 2
    finally:
        release.set()
    records = [r for r in caplog.records if r.name.startswith("kubed.mcp")]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (logging.WARNING, "OpenTelemetry did not stop in time: tracer")
    ]
    assert stopped == [100, "logger"]
    assert kubed.telemetry.otel.otel._stopped is True


def test_a_provider_that_fails_to_stop_is_logged_by_type(monkeypatch, caplog) -> None:
    from opentelemetry import logs, metrics, trace

    import kubed.telemetry.otel.otel
    from kubed.telemetry.otel.otel import _Otel

    class Failing:
        def shutdown(self, **kwargs) -> None:
            raise RuntimeError("https://user:s3cret@otlp.example.com")

    for module, getter in (
        (trace, "get_tracer_provider"),
        (metrics, "get_meter_provider"),
        (logs, "get_logger_provider"),
    ):
        monkeypatch.setattr(module, getter, Failing)
    _Otel(owned=EVERY_KIND, logging_instrumented=False).stop()
    records = [r for r in caplog.records if r.name.startswith("kubed.mcp")]
    assert [r.getMessage() for r in records] == [
        "OpenTelemetry did not stop cleanly: RuntimeError"
    ] * 3
    assert_safe(caplog.records, "s3cret")
    assert kubed.telemetry.otel.otel._stopped is True


def test_every_package_the_extra_names_is_installed() -> None:
    # A real import: CI installs the extra, so there it must not skip.
    def real(name: str) -> types.ModuleType:
        if os.environ.get("CI"):
            return importlib.import_module(name)
        return pytest.importorskip(name)

    auto = real("opentelemetry.instrumentation.auto_instrumentation")
    assert "swallow_exceptions" in inspect.signature(auto.initialize).parameters
    real("opentelemetry.distro")
    real("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    real("opentelemetry.instrumentation.logging")
    sdk_trace = real("opentelemetry.sdk.trace")
    pyroscope_otel = real("pyroscope.otel")
    assert issubclass(pyroscope_otel.PyroscopeSpanProcessor, sdk_trace.SpanProcessor)
    pyroscope = real("pyroscope")
    for tag in (pyroscope.add_thread_tag, pyroscope.remove_thread_tag):
        assert list(inspect.signature(tag).parameters) == ["key", "value"]
    prometheus = real("opentelemetry.exporter.prometheus")
    assert hasattr(prometheus, "PrometheusMetricReader")
    real("prometheus_client")


def _fake_providers(monkeypatch) -> list[str]:
    """Fake global tracer, meter and logger providers; the list of those shut down."""
    from opentelemetry import logs, metrics, trace

    stopped: list[str] = []

    def provider(kind: str) -> object:
        def shutdown(**kwargs) -> None:
            stopped.append(kind)

        return types.SimpleNamespace(shutdown=shutdown)

    for module, getter, kind in (
        (trace, "get_tracer_provider", "tracer"),
        (metrics, "get_meter_provider", "meter"),
        (logs, "get_logger_provider", "logger"),
    ):
        monkeypatch.setattr(module, getter, lambda kind=kind: provider(kind))
    return stopped


def _stand_in_providers(
    monkeypatch, kept: frozenset[str] = frozenset()
) -> tuple[list[str], types.FunctionType]:
    """Global providers that count their shutdowns, and what sets them.

    The kinds in ``kept`` are set from the start. The rest are OpenTelemetry's proxies
    until the function returned is called, as initialize() sets them. The list is the
    kinds shut down, in order.
    """
    from opentelemetry import logs, metrics, trace
    from opentelemetry.logs._internal import ProxyLoggerProvider
    from opentelemetry.metrics._internal import _ProxyMeterProvider

    stopped: list[str] = []

    class Provider:
        def __init__(self, kind: str) -> None:
            self.kind = kind

        def shutdown(self, **kwargs) -> None:
            stopped.append(self.kind)

    proxies = {
        "tracer": trace.ProxyTracerProvider(),
        "meter": _ProxyMeterProvider(),
        "logger": ProxyLoggerProvider(),
    }
    current = {
        kind: Provider(kind) if kind in kept else proxy
        for kind, proxy in proxies.items()
    }

    def install() -> None:
        for kind in EVERY_KIND - kept:
            current[kind] = Provider(kind)

    for module, getter, kind in (
        (trace, "get_tracer_provider", "tracer"),
        (metrics, "get_meter_provider", "meter"),
        (logs, "get_logger_provider", "logger"),
    ):
        monkeypatch.setattr(module, getter, lambda kind=kind: current[kind])
    return stopped, install


def test_a_configure_that_fails_halfway_shuts_its_providers_down(
    monkeypatch, caplog
) -> None:
    import kubed.telemetry.otel.otel

    # Unset before initialize(), set by it before it raised.
    stopped, install = _stand_in_providers(monkeypatch)

    def initialize(**kwargs) -> None:
        install()
        _raise_secret()

    # Replaces the guard's recorder: this test means initialize() to run, and raise.
    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", initialize)
    otel = kubed.telemetry.otel.otel.start("half", TelemetrySettings(otel=True), None)
    assert otel is None
    assert stopped == ["tracer", "meter", "logger"]
    assert kubed.telemetry.otel.otel._stopped is True
    records = [r for r in caplog.records if r.name.startswith("kubed.mcp")]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (logging.ERROR, "OpenTelemetry did not start; serving without it: RuntimeError")
    ]
    assert_safe(caplog.records, "s3cret")


def test_a_meter_provider_already_set_is_kept_and_never_owned(monkeypatch) -> None:
    import kubed.telemetry.otel.otel

    stopped, install = _stand_in_providers(monkeypatch, kept=frozenset({"meter"}))
    initialized: list[dict] = []

    def initialize(**kwargs) -> None:
        initialized.append(kwargs)
        install()

    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", initialize)
    otel = kubed.telemetry.otel.otel.start("kept", TelemetrySettings(otel=True), None)
    # No tracer provider was set, so initialize() ran: it set the tracer and the logger.
    assert initialized == [{"swallow_exceptions": False}]
    assert otel._owned == frozenset({"tracer", "logger"})
    otel.stop()
    assert stopped == ["tracer", "logger"]
    assert kubed.telemetry.otel.otel._stopped is True


def test_a_configure_that_fails_halfway_keeps_a_provider_already_set(
    monkeypatch,
) -> None:
    import kubed.telemetry.otel.otel

    stopped, install = _stand_in_providers(monkeypatch, kept=frozenset({"meter"}))

    def initialize(**kwargs) -> None:
        install()
        _raise_secret()

    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", initialize)
    assert (
        kubed.telemetry.otel.otel.start("half", TelemetrySettings(otel=True), None)
        is None
    )
    assert stopped == ["tracer", "logger"]


@pytest.mark.parametrize("exporter", [None, "prometheus"])
def test_a_kept_providers_exporter_is_off_for_initialize_and_put_back(
    monkeypatch, exporter
) -> None:
    import kubed.telemetry.otel.otel

    if exporter is not None:
        monkeypatch.setenv("OTEL_METRICS_EXPORTER", exporter)
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    _, install = _stand_in_providers(monkeypatch, kept=frozenset({"meter"}))
    seen: list[tuple[str | None, str | None]] = []

    def initialize(**kwargs) -> None:
        seen.append(
            (
                os.environ.get("OTEL_METRICS_EXPORTER"),
                os.environ.get("OTEL_TRACES_EXPORTER"),
            )
        )
        install()

    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", initialize)
    otel = kubed.telemetry.otel.otel.start("kept", TelemetrySettings(otel=True), None)
    assert otel is not None
    # The kept meter's exporter is off; the tracer, which initialize() sets, keeps its own.
    assert seen == [("none", "console")]
    assert os.environ.get("OTEL_METRICS_EXPORTER") == exporter
    assert os.environ["OTEL_TRACES_EXPORTER"] == "console"


def test_an_initialize_that_sets_no_provider_owns_nothing(monkeypatch) -> None:
    import kubed.telemetry.otel.otel

    monkeypatch.setattr(kubed.telemetry.otel.otel, "_sdk_configured", lambda: False)
    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", lambda **kwargs: None)
    otel = kubed.telemetry.otel.otel.start("empty", TelemetrySettings(otel=True), None)
    assert otel is not None
    stopped = _fake_providers(monkeypatch)
    otel.stop()
    # Nothing of ours to shut down, so a later server may still configure it.
    assert stopped == []
    assert kubed.telemetry.otel.otel._stopped is False


def test_remove_puts_the_previous_factory_back(traced) -> None:
    before = logging.getLogRecordFactory()
    text = _TraceText()
    text.install()
    try:
        assert logging.getLogRecordFactory() is not before
    finally:
        text.remove()
    assert logging.getLogRecordFactory() is before


def test_remove_after_another_factory_leaves_it_and_goes_quiet(traced) -> None:
    provider, _ = traced
    before = logging.getLogRecordFactory()
    text = _TraceText()
    text.install()
    ours = logging.getLogRecordFactory()
    other = lambda *a, **kw: ours(*a, **kw)  # noqa: E731
    logging.setLogRecordFactory(other)
    try:
        text.remove()
        assert logging.getLogRecordFactory() is other
        with provider.get_tracer("t").start_as_current_span("quiet"):
            record = logging.getLogger("tests").makeRecord(
                "tests", logging.INFO, "f", 1, "m", (), None
            )
        assert record.getMessage() == "m"
    finally:
        logging.setLogRecordFactory(before)


class Special(logging.LogRecord):
    """A record class some other library makes."""


def test_a_record_of_another_class_is_left_alone(traced) -> None:
    provider, _ = traced
    before = logging.getLogRecordFactory()
    logging.setLogRecordFactory(Special)
    text = _TraceText()
    text.install()
    try:
        with provider.get_tracer("t").start_as_current_span("special"):
            record = logging.getLogger("tests").makeRecord(
                "tests", logging.INFO, "f", 1, "m", (), None
            )
        assert type(record) is Special
        assert record.getMessage() == "m"
    finally:
        text.remove()
        logging.setLogRecordFactory(before)


def test_the_initialize_path_links_the_provider_it_set(
    pyroscope, span_profiles, monkeypatch
) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    import kubed.telemetry.otel.otel
    from kubed.telemetry.otel.otel import _ProfileLink

    configured = TracerProvider()
    added = _added(monkeypatch, configured)
    initialized: list[dict] = []
    unset = trace.ProxyTracerProvider()
    # Unconfigured until initialize() runs, which sets this provider: a link added any
    # earlier would find no SDK provider to add to.
    monkeypatch.setattr(
        kubed.telemetry.otel.otel,
        "initialize",
        lambda **kwargs: initialized.append(kwargs),
    )
    monkeypatch.setattr(
        trace, "get_tracer_provider", lambda: configured if initialized else unset
    )
    settings = TelemetrySettings(profiles=ADDRESS, otel=True)
    otel = kubed.telemetry.otel.otel.start(
        "initialized", settings, sys.modules["pyroscope"]
    )
    assert otel is not None
    assert initialized == [{"swallow_exceptions": False}]
    assert [type(p) for p in added] == [_ProfileLink]
    with configured.get_tracer("t").start_as_current_span("during"):
        pass
    assert EVENTS == [("start", "during"), ("end", "during")]
    _fake_providers(monkeypatch)
    otel.stop()
    EVENTS.clear()
    with configured.get_tracer("t").start_as_current_span("after"):
        pass
    assert EVENTS == []


@pytest.fixture
def pyroscope_tags(monkeypatch) -> dict[str, str]:
    """The thread's tags, live, as the real pyroscope.otel adds and removes them."""
    pyroscope_otel = importlib.import_module("pyroscope.otel")
    tags: dict[str, str] = {}

    def add(key: str, value: str) -> None:
        tags[key] = value

    def remove(key: str, value: str) -> None:
        # As pyroscope does: only the pair that was added goes.
        if tags.get(key) == value:
            del tags[key]

    # The module object the real processor calls, bound when pyroscope.otel was imported.
    monkeypatch.setattr(pyroscope_otel.pyroscope, "add_thread_tag", add)
    monkeypatch.setattr(pyroscope_otel.pyroscope, "remove_thread_tag", remove)
    return tags


def test_a_renamed_span_leaves_no_tag_behind(pyroscope_tags) -> None:
    from opentelemetry.context import Context
    from opentelemetry.sdk.trace import TracerProvider
    from pyroscope import otel as pyroscope_otel

    from kubed.telemetry.otel.otel import _ProfileLink

    provider = TracerProvider()
    link = _ProfileLink(
        pyroscope_otel.PyroscopeSpanProcessor(), pyroscope_otel.pyroscope
    )
    provider.add_span_processor(link)
    # As FastMCP's server span: started as tools/call, renamed once the tool is known.
    span = provider.get_tracer("t").start_span("tools/call", context=Context())
    assert pyroscope_tags["span_name"] == "tools/call"
    span.update_name("tools/call ping")
    span.end()
    assert pyroscope_tags == {}
    # An unrenamed span is the inner processor's alone to untag.
    span = provider.get_tracer("t").start_span("tools/list", context=Context())
    assert set(pyroscope_tags) == {"span_id", "span_name", "trace_id"}
    span.end()
    assert pyroscope_tags == {}
    link.close()


async def test_the_initialize_path_measures_gc_and_stops_it_first(monkeypatch) -> None:
    import kubed.telemetry.otel.otel
    from kubed.telemetry.otel.gc_monitor import _GcMonitor

    monkeypatch.setattr(kubed.telemetry.otel.otel, "_sdk_configured", lambda: False)
    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", lambda **kwargs: None)
    order: list[str] = []
    gc_stop, text_remove = _GcMonitor.stop, _TraceText.remove
    monkeypatch.setattr(
        _GcMonitor, "stop", lambda self: (order.append("gc"), gc_stop(self))[1]
    )
    monkeypatch.setattr(
        _TraceText, "remove", lambda self: (order.append("text"), text_remove(self))[1]
    )
    otel = kubed.telemetry.otel.otel.start("gc", TelemetrySettings(otel=True), None)
    assert otel is not None
    try:
        assert len(gc_monitors()) == 1
    finally:
        otel.stop()
    assert gc_monitors() == []
    assert order == ["gc", "text"]


def test_with_no_running_loop_gc_is_not_measured(monkeypatch) -> None:
    import kubed.telemetry.otel.otel

    monkeypatch.setattr(kubed.telemetry.otel.otel, "_sdk_configured", lambda: False)
    monkeypatch.setattr(kubed.telemetry.otel.otel, "initialize", lambda **kwargs: None)
    otel = kubed.telemetry.otel.otel.start("gc", TelemetrySettings(otel=True), None)
    assert otel is not None
    assert gc_monitors() == []
    otel.stop()


async def test_a_gc_monitor_that_fails_to_start_leaves_otel_running(
    traced, monkeypatch, caplog
) -> None:
    import kubed.telemetry.otel.otel

    class Refuse:
        def __init__(self, meter) -> None:
            raise RuntimeError("s3cret")

    monkeypatch.setattr(kubed.telemetry.otel.otel, "_GcMonitor", Refuse)
    otel = kubed.telemetry.otel.otel.start("gc", TelemetrySettings(otel=True), None)
    assert otel is not None
    otel.stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == [
        "GC metrics did not start: RuntimeError"
    ]
    assert_safe(caplog.records, "s3cret")
