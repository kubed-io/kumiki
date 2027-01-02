"""What an app was given and no setting takes: ``config.unknown``. The app makes of it
what it likes, and when, and nothing says it by itself."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import pytest
from test_core_app_arguments import SOURCE, WORDS, said, started
from test_core_keys import HEAD, make, nothing_set

from kubed.core import App, ConfigService, Invalid

pytestmark = pytest.mark.unit

LATE = HEAD + "class Plug(KubedModule): ...\nsetting('late', str, default='-')"


@pytest.mark.parametrize(
    ("line", "args", "text"),
    [
        ("", (), ""),
        ("--port 9 --tags a", (), ""),
        (
            "--prot=s3cret --tags a --nope 5",
            ("--prot=s3cret", "--nope", "5"),
            "--prot, --nope",
        ),
        (
            "--port 9 deploy s3cret",
            ("deploy", "s3cret"),
            "2 of the words that the app was started with",
        ),
        ("-- --odd", ("--odd",), "--odd"),
    ],
)
def test_of_the_line(started, said, caplog, line, args, text):
    app = started(line)
    assert app.config.unknown.args == tuple(w for w in line.split() if w != "--")
    app.config.parse_known()
    assert app.config.unknown.args == args
    assert (str(app.config.unknown), bool(app.config.unknown)) == (text, bool(args))
    assert said(app, "idle") == "idle"
    assert caplog.messages == []


def test_a_word_of_a_setting_is_known(started):
    alone = SOURCE + "setting('entrypoint', str, default='idle', arg=1)"
    for source, left in ((alone, ("x", "y")), (SOURCE + WORDS, ())):  # "rest" has them
        config = started("show x y", source).config
        assert config.unknown.args == ("show", "x", "y")
        config.parse_known()
        assert config.unknown.args == left


def test_what_a_run_is_given_is_that_ones(started, said):
    app = started("deploy x --wait --port 9 --oops")
    app.config.parse_known()
    rest = app.config.unknown.args
    assert rest == ("deploy", "x", "--wait", "--oops")
    assert said(app, *rest[:-1]) == "x True 9"
    assert app.config.unknown.args == ("--oops",)


def test_an_app_has_as_many_rounds_as_it_likes(make, written, monkeypatch, tmp_path):
    written.write("plug", LATE)
    (tmp_path / "c.yaml").write_text("late: file\nother: 1\nnope: 1\nport: 7\n")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    _, module = make(
        SOURCE
        + """
from kubed.core import ConfigService
@command
async def first(config: ConfigService):
    await config.validate()
    SEEN.append(config.unknown)
@command
def load(modules: Modules):
    from plug import Plug
    modules.load(Plug)
@command
async def second(config: ConfigService):
    config.register(setting("other", int, default=0))
    await config.validate()
    SEEN.append((config.unknown, config.get("late"), config.get("other")))
"""
    )
    line = ["--tags", "a", "--late", "line", "--other", "5", "--oops"]
    app = App("acme", file="acme.main", autoload=False, args=line)
    for each in ("first", "load", "second"):
        app.run(each)
    one, (two, late, other) = module.SEEN
    assert one.args == ("--late", "line", "--other", "5", "--oops")
    assert one.file == ("late", "other", "nope")
    assert (two.args, two.file) == (("--oops",), ("nope",))
    assert (late, other) == ("line", 5)
    assert str(two) == "--oops; 'nope' in the config file"


def test_an_error_of_it_is_the_apps(started):
    source = (
        SOURCE
        + """
from kubed.core import ConfigService, Invalid
@command
def strict(config: ConfigService):
    if config.unknown: raise Invalid(f"unknown: {config.unknown}")
"""
    )
    with pytest.raises(Invalid, match=r"^unknown: --oops$"):
        started("--oops 1", source).run("strict")
