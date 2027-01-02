"""``arg="-f --file"``: a setting's flag with one letter."""

from __future__ import annotations

import io

import pytest

from kubed.core import App, setting
from kubed.core.errors import Invalid, Miswired

SOURCE = """
from kubed.core import Setting, command, file, setting

setting("body", dict, default={}, read=file, arg="-f --file", doc="What to apply.")

@setting("server")
class Server:
    port: int = setting(default=80, arg="-p --port")
    loud: bool = setting(default=False, arg="-l --loud")
    hosts: list[str] = setting(default=[], arg="-H --host")

@command
async def show(body: Setting[dict], server: Server) -> str:
    return f"{body} {server.port} {server.loud} {server.hosts}"
"""


@pytest.fixture
def shop(written, monkeypatch):
    for name in ("BODY", "SERVER_PORT", "SERVER_LOUD", "SERVER_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    written.load("shop.main", SOURCE)

    def made(*args, **more):
        return App("shop", file="shop.main", autoload=False, args=list(args), **more)

    return made


@pytest.mark.parametrize(
    ("words", "said"),
    [
        (["-p", "9"], "{} 9 False []"),
        (["-p9", "-l"], "{} 9 True []"),
        (["--port", "9", "--loud"], "{} 9 True []"),
        (["-l", "--no-loud"], "{} 80 False []"),
        (["-H", "a", "--host", "b"], "{} 80 False ['a', 'b']"),
    ],
)
def test_it_is_as_the_long_one(shop, capsys, words, said):
    assert shop().run("show", *words) == 0
    assert shop().run(*words, "show") == 0
    app = shop(*words)  # and among what the app was started with
    assert app.run("show") == 0
    assert capsys.readouterr().out == f"{said}\n" * 3


def test_a_dash_after_it_is_standard_input(shop, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("sys.stdin", io.StringIO('{"kind": "Pod"}'))
    shop().run("show", "-f", "-")
    (tmp_path / "pod.yaml").write_text("kind: Node")
    shop().run("show", "-f", str(tmp_path / "pod.yaml"))
    out = capsys.readouterr().out.splitlines()
    assert out == ['{"kind":"Pod"} 80 False []', '{"kind":"Node"} 80 False []']


def test_the_help_and_an_error_have_it(shop, capsys):
    shop().run("show", "--help")
    said = capsys.readouterr().out
    assert "-f, --file" in said and "-p, --port" in said
    with pytest.raises(Invalid):
        shop().run("show", "-x", "9")


def test_two_with_one_letter_are_an_error(shop, written):
    written.load(
        "shop.more",
        'from kubed.core import setting\nsetting("path_of", default="", arg="-p --path")',
    )
    with pytest.raises(Miswired, match="flag -p"):
        shop().run("show", "-p", "9")


@pytest.mark.parametrize(
    "arg", ["-f", "-fi --file", "--file -f", "-f  --file", "-1 --one", "-f --help"]
)
def test_what_is_no_flag_is_said(arg):
    with pytest.raises((TypeError, ValueError), match=r"arg=|the flag"):
        setting(default="", arg=arg)
