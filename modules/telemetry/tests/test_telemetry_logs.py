"""The ``logging`` section's setup, and ``Logs``."""

from __future__ import annotations

import logging
import re
import sys

import pytest
from telemetry_fixtures import _record_raising

from kubed.telemetry.logs.logs import (
    LOGS,
    TRAFFIC_LOGGERS,
    LoggingSettings,
    _MaskUserinfo,
)
from kubed.telemetry.otel import otel as _otel

pytestmark = pytest.mark.unit


def _bare_root():
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    return root


def test_the_full_setup_leaves_one_stderr_handler_on_root(logs_kept, capsys) -> None:
    logging.getLogger().addHandler(logging.StreamHandler(sys.stdout))
    LOGS._setup(LoggingSettings(), replace_root=True)
    logging.getLogger("kubed.x").info("hello")
    out, err = capsys.readouterr()
    assert out == ""
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ INFO kubed.x: hello\n", err)


def test_the_embedded_setup_adds_a_handler_only_to_a_bare_root(logs_kept) -> None:
    root = logging.getLogger()
    kept = list(root.handlers)
    assert kept  # pytest's
    LOGS._setup(LoggingSettings(), replace_root=False)
    assert root.handlers == kept
    LOGS._reset()
    _bare_root()
    LOGS._setup(LoggingSettings(), replace_root=False)
    assert len(root.handlers) == 1


def test_a_second_full_setup_keeps_a_handler_it_did_not_install(logs_kept) -> None:
    root = logging.getLogger()
    LOGS._setup(LoggingSettings(), replace_root=True)
    ours = LOGS._handler
    other = logging.StreamHandler()
    root.addHandler(other)
    LOGS._setup(
        LoggingSettings(level="WARNING", format="%(message)s"), replace_root=True
    )
    assert other in root.handlers and root.handlers.count(ours) == 1
    assert ours.formatter._fmt == "%(message)s" and root.level == logging.WARNING


@pytest.mark.parametrize(
    ("level", "traffic"),
    [("DEBUG", logging.NOTSET), ("INFO", logging.WARNING), ("ERROR", logging.ERROR)],
)
def test_traffic_never_opens_below_the_level(logs_kept, level, traffic) -> None:
    LOGS._setup(LoggingSettings(level=level), replace_root=True)
    assert {logging.getLogger(n).level for n in TRAFFIC_LOGGERS} == {traffic}


def test_levels_win_over_the_defaults(logs_kept, capsys) -> None:
    LOGS._setup(
        LoggingSettings(levels={"httpx": "DEBUG", "kubed.x": "DEBUG"}),
        replace_root=True,
    )
    assert logging.getLogger("httpx").level == logging.DEBUG
    logging.getLogger("kubed.x").debug("deep")
    assert "kubed.x: deep" in capsys.readouterr().err


def test_a_hold_after_the_setup_applies_at_once(logs_kept) -> None:
    LOGS._setup(LoggingSettings(level="DEBUG"), replace_root=True)
    LOGS.hold("selenium.webdriver.remote.remote_connection")
    assert (
        logging.getLogger("selenium.webdriver.remote.remote_connection").level
        == logging.INFO
    )


def test_a_hold_before_the_setup_applies_with_it(logs_kept) -> None:
    LOGS.hold("a.held", "warning")
    assert logging.getLogger("a.held").level == logging.NOTSET
    LOGS._setup(LoggingSettings(level="DEBUG"), replace_root=True)
    assert logging.getLogger("a.held").level == logging.WARNING


@pytest.mark.parametrize("name, at", [("", "INFO"), ("  ", "INFO"), ("x", "LOUD")])
def test_a_bad_hold_is_a_value_error(logs_kept, name, at) -> None:
    with pytest.raises(ValueError):
        LOGS.hold(name, at)


def test_a_second_setup_leaves_no_level_behind(logs_kept) -> None:
    LOGS._setup(LoggingSettings(levels={"kubed.once": "DEBUG"}), replace_root=True)
    assert logging.getLogger("kubed.once").level == logging.DEBUG
    LOGS._setup(LoggingSettings(), replace_root=True)
    assert logging.getLogger("kubed.once").level == logging.NOTSET


def test_traffic_marks_a_servers_own_logger(logs_kept) -> None:
    LOGS._setup(LoggingSettings(), replace_root=True)
    LOGS.traffic("kb.webdav")
    assert logging.getLogger("kb.webdav").level == logging.WARNING


def test_filter_is_added_once(logs_kept) -> None:
    def keep(record) -> bool:
        return True

    LOGS.filter("kubed.f", keep)
    LOGS.filter("kubed.f", keep)
    flt = logging.Filter()
    LOGS.filter("kubed.f", flt)
    LOGS.filter("kubed.f", flt)
    assert len(logging.getLogger("kubed.f").filters) == 2


def test_level_is_roots_effective_level(logs_kept) -> None:
    LOGS._setup(LoggingSettings(level="WARNING"), replace_root=True)
    assert LOGS.level == "WARNING"


def test_a_missing_attribute_is_written_as_a_dash(logs_kept, capsys) -> None:
    LOGS._setup(
        LoggingSettings(format="%(otelTraceID)s %(message)s"), replace_root=True
    )
    logging.getLogger("x").warning("hi")
    assert capsys.readouterr().err == "- hi\n"


def test_the_otel_snapshot_keeps_the_setups_handler(logs_kept) -> None:
    LOGS._setup(LoggingSettings(), replace_root=True)
    root = logging.getLogger()
    ours = list(root.handlers)
    with _otel._logging_kept():
        root.addHandler(logging.StreamHandler())
        root.setLevel(logging.DEBUG)
    assert root.handlers == ours and root.level == logging.INFO


def test_a_record_factorys_message_reaches_the_line(logs_kept, capsys) -> None:
    class Traced(logging.LogRecord):
        def getMessage(self) -> str:
            return super().getMessage() + " trace_id=abc"

    old = logging.getLogRecordFactory()
    logging.setLogRecordFactory(lambda *a, **k: Traced(*a, **k))
    try:
        LOGS._setup(LoggingSettings(), replace_root=True)
        logging.getLogger("t").info("m")
    finally:
        logging.setLogRecordFactory(old)
    assert capsys.readouterr().err.endswith("INFO t: m trace_id=abc\n")


def test_a_blank_filter_name_is_a_value_error(logs_kept) -> None:
    with pytest.raises(ValueError):
        LOGS.filter("", logging.Filter())


# -- a URL's userinfo on FastMCP's resource errors (LOG-8) --------------------


def test_a_resource_error_line_is_masked() -> None:
    record = logging.LogRecord(
        "fastmcp.server.server",
        logging.ERROR,
        __file__,
        1,
        "Error reading resource %r",
        ("test://user%3Ahunter2%40host",),
        None,
    )
    assert _MaskUserinfo().filter(record)
    assert record.getMessage() == "Error reading resource 'test://***@host'"


def test_a_masked_traceback_is_rendered_and_its_exception_dropped() -> None:
    record = _record_raising("test://u:hunter2@h")
    assert _MaskUserinfo().filter(record)
    assert record.exc_info is None
    assert "***@h" in record.exc_text and "hunter2" not in record.exc_text
    assert "hunter2" not in logging.Formatter().format(record)

    plain = _record_raising("test://h/x")
    exc_info = plain.exc_info
    assert _MaskUserinfo().filter(plain)
    assert plain.exc_info is exc_info and plain.getMessage() == "failed"
