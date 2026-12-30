"""The ``telemetry`` section, the start line and the signals a start turns on."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

import kubed.telemetry.otel
import kubed.telemetry.signals.signals
from kubed.telemetry.signals import TelemetrySettings

pytestmark = pytest.mark.usefixtures("otel_reset", "no_stray_initialize")


def test_settings_default_to_every_signal_off() -> None:
    settings = TelemetrySettings()
    assert settings.profiles is None
    assert settings.profile_cpu is True
    assert settings.profile_memory is True
    assert settings.otel is False
    assert settings.tags == {}


def test_settings_embed_as_a_configs_telemetry_section() -> None:
    class Section(BaseModel):
        telemetry: TelemetrySettings = TelemetrySettings()

    config = Section.model_validate(
        {
            "telemetry": {
                "profiles": "http://pyroscope.example.com:4040",
                "tags": {"team": "a"},
            }
        }
    )
    assert (
        config.telemetry.profiles.get_secret_value()
        == "http://pyroscope.example.com:4040"
    )
    assert config.telemetry.tags == {"team": "a"}
    assert Section().telemetry.tags is not Section().telemetry.tags


def test_every_setting_is_described_in_one_short_sentence() -> None:
    for name, field in TelemetrySettings.model_fields.items():
        assert field.description, name
        assert len(field.description) <= 100, name
        assert field.description.endswith("."), name


def test_a_typo_in_the_section_stops_the_boot() -> None:
    with pytest.raises(ValidationError, match="profile_cpus"):
        TelemetrySettings.model_validate({"profile_cpus": False})


def test_a_server_can_subclass_the_section() -> None:
    class Section(TelemetrySettings):
        exporter_port: int = 9464

    assert Section(exporter_port=1).exporter_port == 1
    with pytest.raises(ValidationError):
        Section.model_validate({"tag": {}})


def otel_line() -> str:
    signals = kubed.telemetry.signals.signals._Signals(None, otel=object())
    return kubed.telemetry.signals.signals._start_line(signals, None)


def test_the_start_line_shows_default_with_no_endpoint() -> None:
    assert (
        otel_line()
        == "telemetry: otel → traces otlp (default), metrics otlp (default), logs none"
    )


def test_the_start_line_names_the_shared_endpoint(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.example:4318")
    assert otel_line() == (
        "telemetry: otel → traces otlp (collector.example:4318), "
        "metrics otlp (collector.example:4318), logs none"
    )


def test_a_per_signal_endpoint_beats_the_shared_one(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://shared.example:4318")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://traces.example:443/v1/traces"
    )
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", ""
    )  # empty counts as unset
    assert otel_line() == (
        "telemetry: otel → traces otlp (traces.example:443), "
        "metrics otlp (shared.example:4318), logs none"
    )


def test_an_endpoint_never_shows_its_credentials(monkeypatch) -> None:
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "https://user:s3cret@collector.example:4318/v1/traces?x=s3cret",
    )
    line = otel_line()
    assert line.startswith(
        "telemetry: otel → traces otlp (collector.example:4318), metrics otlp (default)"
    )
    assert "s3cret" not in line and "user" not in line and "/v1" not in line


def test_logs_over_otlp_show_their_endpoint(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "http://logs.example:4318")
    assert otel_line().endswith(", logs none")
    monkeypatch.setenv("OTEL_LOGS_EXPORTER", "otlp")
    assert otel_line().endswith(", logs otlp (logs.example:4318)")


def test_only_the_otlp_entries_of_a_list_show_an_endpoint(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", " otlp_proto_grpc , console ")
    monkeypatch.setenv("OTEL_METRICS_EXPORTER", "prometheus")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "collector:4317")
    assert otel_line() == (
        "telemetry: otel → traces otlp_proto_grpc (collector:4317),console, "
        "metrics prometheus, logs none"
    )


@pytest.mark.parametrize("endpoint", ["s3cret", "   ", "http://"])
def test_an_endpoint_with_no_host_says_so(monkeypatch, endpoint) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    assert otel_line() == (
        "telemetry: otel → traces otlp (an address with no host), "
        "metrics otlp (an address with no host), logs none"
    )


@pytest.mark.parametrize(
    "address, shown",
    [
        (
            "https://user:s3cret@pyroscope.example:4040/push?token=s3cret",
            "pyroscope.example:4040",
        ),
        ("user:s3cret@pyroscope:4040", "pyroscope:4040"),
        ("http://[::1]:4040", "[::1]:4040"),
        ("http://host:notaport", "host"),
        ("http://", "an address with no host"),
        ("s3cret", "an address with no host"),
        ("user:s3cret", "an address with no host"),
        ("a b c:1", "an address with no host"),
        # A password with an unencoded "/": the host is what follows the last "@".
        ("http://admin:4321/x@host:4040", "host:4040"),
        ("admin:4321/x@pyroscope.example", "pyroscope.example"),
        ("http://u:a@b@host:4040/push", "host:4040"),
        # An "@" in the query: the text before it may be a password holding an
        # unencoded "?", and the text after it is the query's.
        ("http://host:4040/x?u=a@b", "an address with no host"),
        ("http://u:s3cret?x@host:4040", "an address with no host"),
        ("http://host:4040/x#u=s3cret@b", "an address with no host"),
        # A Docker Compose service name.
        ("pyro_scope:4040", "pyro_scope:4040"),
        ("http://user:s3cret@pyro_scope:4040", "pyro_scope:4040"),
        # An "@" spelt "%40" ends userinfo too, and is as ambiguous after a "?".
        ("http://user%3As3cret%40pyro:4040", "pyro:4040"),
        ("http://pyro:4040/?a=s3cret%40c", "an address with no host"),
    ],
)
def test_the_start_line_never_shows_a_credential(address, shown) -> None:
    assert (
        kubed.telemetry.signals.signals._where(address) == shown
        and "s3cret" not in shown
    )
