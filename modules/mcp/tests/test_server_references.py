"""A server's references: held until its connections answer, logged, and checked at start
(CFG-24, CFG-29, CON-6)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import BaseModel, ConfigDict, SecretBytes, SecretStr
from pydantic import Field as PydanticField
from test_connections import Vault

from kubed.config import Config, Field, config
from kubed.core.resources.connections import PROVIDERS
from kubed.mcp import Component, ConfigError, TelemetrySettings, load_config

pytestmark = pytest.mark.unit


class Backend(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    password: SecretStr


@config()
class Grid(Config):
    token: SecretStr | None = Field(None, env="GRID_TOKEN", arg="--grid-token")
    strong: Annotated[SecretStr, PydanticField(min_length=8)] | None = None
    backends: list[Backend] = Field(default_factory=list)


@pytest.fixture
def cfg(tmp_path):
    """Writes the config file and gives its path."""

    def write(text: str) -> Path:
        path = tmp_path / "grid.yaml"
        path.write_text(text)
        return path

    return write


def load(path: Path | None = None, argv: list[str] | None = None, **environ: str):
    if path is not None:
        environ["CONFIG_FILE"] = str(path)
    return load_config(sections=[Grid], environ=environ, argv=argv)


class OffLoop(Vault):
    """test_connections' ``Vault``, which fails a read made on an event loop (CON-6)."""

    def read(self, connection, url: str) -> str:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return super().read(connection, url)
        raise AssertionError("read on the event loop")


@pytest.fixture
def vault():
    """``OffLoop`` as ``vault``, in the group."""
    for kept in (Vault.ANSWERS, Vault.BUILT, Vault.READS):
        kept.clear()
    with PROVIDERS.add("vault", OffLoop):
        yield Vault


def _server(path: Path):
    from kubed.mcp import QuickMCP

    return QuickMCP("t", loaded=load(path))


def test_a_held_reference_reads_once_its_connection_is_registered(cfg, vault):
    mcp = _server(cfg("token: op://v/t\n"))
    mcp.add_connection("op://", settings=None, provider="vault")
    assert vault.BUILT == []
    vault.ANSWERS["op://v/t"] = "one"
    assert mcp.config.token.get_secret_value() == "one"
    vault.ANSWERS["op://v/t"] = "two"
    assert mcp.config.token.get_secret_value() == "two"
    assert len(vault.READS) == 2


def test_a_connection_without_a_provider_answers_no_value(cfg):
    path = cfg("token: op://v/t\n")
    mcp = _server(path)
    mcp.add_connection("op://", settings=None)
    mcp.add_connection("https://user:pw@flows.example.com/", settings=None)
    with pytest.raises(ConfigError) as caught:
        mcp.config.token.get_secret_value()
    assert str(caught.value) == (
        f"token (file {path}): no connection answers this value's prefix; the "
        "prefixes are env://, file://, op://, https://***@flows.example.com/"
    )


def test_a_held_reference_names_itself_once_a_connection_answers(cfg, vault):
    path = cfg("strong: op://v/s\n")
    mcp = _server(path)
    mcp.add_connection("op://", settings=None, provider="vault")
    strong = mcp.config.strong
    vault.ANSWERS["op://v/s"] = "short"
    with pytest.raises(ConfigError) as caught:
        strong.get_secret_value()
    assert str(caught.value) == (
        f"strong (file {path}): op://v/s: Value should have at least 8 items after "
        "validation, not 5"
    )
    vault.ANSWERS["op://v/s"] = LookupError("MARK")
    with pytest.raises(ConfigError) as caught:
        strong.get_secret_value()
    assert str(caught.value) == f"strong (file {path}): op://v/s: nothing found"


# -- values given in code (CFG-24)

IN_CODE = (
    "a value given in code can't be a reference; write it in the config file, an env "
    "var or a flag"
)


@config("telemetry")
class KeyedTelemetry(TelemetrySettings):
    key: SecretStr | None = None


def test_a_hook_section_holding_a_reference_is_refused():
    def given(_):
        return KeyedTelemetry(key=SecretStr("env://X"))

    with pytest.raises(ConfigError) as caught:
        load_config(
            sections=[Grid, KeyedTelemetry], environ={}, hooks={"telemetry": given}
        )
    assert str(caught.value) == (
        f"the config did not load:\n  telemetry.key (hook): {IN_CODE}"
    )

    def passed_on(loaded):
        return KeyedTelemetry(key=loaded.token)

    loaded = load_config(
        sections=[Grid, KeyedTelemetry],
        environ={"GRID_TOKEN": "env://T", "T": "t"},
        hooks={"telemetry": passed_on},
    )
    assert loaded.config.telemetry.key.get_secret_value() == "t"


# -- a reference that may be missing (CFG-28)


@config("maybe")
class Maybe(Config):
    token: SecretStr | None = Field(None, references="optional")
    tokens: list[SecretStr] = Field(default_factory=list, references="optional")
    user: str | SecretStr | None = Field(None, references="optional")
    keys: dict[str, SecretStr] = Field(default_factory=dict, references="optional")
    raw: SecretBytes | None = Field(None, references="optional")


# -- the record and the references line (CFG-29)


def _recorded(tmp_path, cfg):
    (tmp_path / "token").write_text("t0")
    path = cfg("backends: [{url: u, password: env://BACKEND_PASSWORD}]\n")
    return load(path, GRID_TOKEN=f"file://{tmp_path}/token", BACKEND_PASSWORD="p0")


def test_the_record_lists_every_reference_in_item_order(tmp_path, cfg):
    from kubed.mcp import QuickMCP

    loaded = _recorded(tmp_path, cfg)
    assert list(loaded.references.items()) == [
        ("token", f"file://{tmp_path}/token"),
        ("backends[0].password", "env://BACKEND_PASSWORD"),
    ]
    with pytest.raises(TypeError):
        loaded.references["token"] = "x"  # type: ignore[index]
    assert QuickMCP("t", loaded=loaded).config_references == loaded.references


def _config_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "kubed.mcp.config"]


async def _serve_once(loaded) -> None:
    from fastmcp import Client

    from kubed.mcp import QuickMCP

    async with Client(QuickMCP("t", loaded=loaded).server):
        pass


async def test_the_references_line_follows_the_boot_line(tmp_path, cfg, caplog):
    caplog.set_level(logging.INFO, logger="kubed.mcp.config")
    await _serve_once(_recorded(tmp_path, cfg))
    boot, references = _config_lines(caplog)
    assert "token=*** (env GRID_TOKEN)" in boot
    assert references == (
        f"references: token=file://{tmp_path}/token, "
        "backends[0].password=env://BACKEND_PASSWORD"
    )
    assert all(r.levelno == logging.INFO for r in caplog.records)
    assert "t0" not in caplog.text and "p0" not in caplog.text


async def test_the_line_is_masked(cfg, caplog):
    caplog.set_level(logging.INFO, logger="kubed.mcp.config")
    path = cfg("maybe:\n  token: file://user:pw@host/t\n")
    loaded = load_config(sections=[Maybe], environ={"CONFIG_FILE": str(path)})
    assert loaded.references == {"maybe.token": "file://user:pw@host/t"}
    await _serve_once(loaded)
    assert _config_lines(caplog)[-1] == "references: maybe.token=file://***@host/t"
    assert "pw" not in caplog.text


async def test_no_reference_no_line(caplog):
    caplog.set_level(logging.INFO, logger="kubed.mcp.config")
    loaded = load()
    assert loaded.references == {}
    await _serve_once(loaded)
    assert len(_config_lines(caplog)) == 1


# --- The check at start (CON-6) ---------------------------------------------------


class Sees(Component):
    """Records how many reads the provider had made when it started."""

    def __init__(self) -> None:
        self.seen: list[int] = []

    async def start(self, section) -> None:
        self.seen.append(len(Vault.READS))


def _serving(path: Path, *components: Component):
    from kubed.mcp import QuickMCP

    loaded = load_config(
        sections=[Grid, Maybe],
        components=components,
        environ={"CONFIG_FILE": str(path)},
    )
    mcp = QuickMCP("t", loaded=loaded)
    mcp.add_connection("op://", settings=None, provider="vault")
    return mcp


async def _start_error(mcp) -> ConfigError:
    from fastmcp import Client

    with pytest.raises(RuntimeError) as caught:  # the client's "failed to connect"
        async with Client(mcp.server):
            pass
    assert isinstance(caught.value.__cause__, ConfigError)
    return caught.value.__cause__


async def test_the_start_reads_each_held_reference_once(cfg, vault):
    from fastmcp import Client

    vault.ANSWERS.update({"op://v/t": "t", "op://v/p": "p"})
    sees = Sees()
    path = cfg("token: op://v/t\nbackends: [{url: u, password: op://v/p}]\n")
    mcp = _serving(path, sees)
    async with Client(mcp.server):
        with pytest.raises(RuntimeError) as caught:  # CON-3
            mcp.add_connection("x://", settings=None)
    assert [url for _, url in vault.READS] == ["op://v/t", "op://v/p"]
    assert sees.seen == [2]
    assert str(caught.value) == (
        "connections are fixed once the server has started: call "
        "mcp.add_connection before run()"
    )


async def test_the_start_fails_with_every_error(cfg, vault, caplog):
    caplog.set_level(logging.INFO, logger="kubed.mcp.config")
    vault.ANSWERS["op://v/t"] = LookupError("MARK")
    sees = Sees()
    path = cfg("token: op://v/t\nbackends: [{url: u, password: abc://x}]\n")
    error = await _start_error(_serving(path, sees))
    assert str(error) == (
        "the config's references did not resolve:\n"
        f"  token (file {path}): op://v/t: nothing found\n"
        f"  backends[0].password (file {path}): no connection answers this value's "
        "prefix; the prefixes are env://, file://, op://"
    )
    assert sees.seen == []
    assert "MARK" not in str(error) and "abc" not in str(error)
    assert "abc" not in caplog.text  # no references line before the check (APP-5)


async def test_a_missing_optional_reference_doesnt_stop_the_start(cfg, vault):
    from fastmcp import Client

    mcp = _serving(cfg("maybe: {token: op://v/m}\n"))
    async with Client(mcp.server):
        pass
    assert mcp.config_references == {"maybe.token": "op://v/m"}
    vault.ANSWERS["op://v/m"] = "  "  # blank text counts as nothing found (CFG-28)
    async with Client(mcp.server):
        pass
    with pytest.raises(ConfigError):
        mcp.config.maybe.token.get_secret_value()
    vault.ANSWERS["op://v/m"] = PermissionError("MARK")
    error = await _start_error(mcp)
    assert str(error).endswith(
        ": op://v/m: the provider 'vault' raised PermissionError"
    )
