"""What an app is started with: the flags of its keys, and the words that are for one."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest
from app_ends import OURS, again
from entrypoint_dists import dist
from test_core_keys import HEAD, RABBIT, make, nothing_set

from kubed.core import App, AppArguments, Arguments, ConfigService, Invalid, Setting
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

SOURCE = """
setting("port", int, default=80, doc="Where.")
setting("tags", list[str], default=[])
@command
def idle(): return "idle"
@command
def show(port: Setting[int], tags: Setting[list[str]]): return f"{port} {tags}"
@command
def deploy(name: Annotated[str, Field(arg="name")] = "", wait: Annotated[bool, Field(arg="--wait")] = False,
           port: Annotated[int, Field(arg="--port")] = 0): return f"{name} {wait} {port}"
"""
WORDS = """
setting("entrypoint", str, default="idle", arg=1, doc="What to do.")
setting("rest", list[str], default=[], arg=2)
@command
def first(entrypoint: Setting[str]): return entrypoint
"""


@pytest.fixture
def started(make, capsys):
    """An app that was started with ``line``, whose module is the same for all."""
    made: dict[str, App] = {}

    def started(line: str, source: str = SOURCE, **given) -> App:
        if source not in made:
            made[source] = make(source, name=f"acme{len(made)}")[0]
        old = made[source]
        return App(
            "acme",
            file=old.container.meanings.file,
            autoload=False,
            args=line.split(),
            **given,
        )

    return started


@pytest.fixture
def said(capsys):
    def said(app: App, *words: str) -> str:
        assert app.run(*words) == 0
        return capsys.readouterr().out.strip()

    return said


# --- Flags -------------------------------------------------------------------------------


def test_they_count_for_every_run_and_for_the_config(started, said):
    app = started("--port 9 --tags a --tags b")
    assert app.config.port == 9
    assert said(app, "show") == '9 ["a","b"]'
    assert said(app, "idle") == "idle"
    assert said(app, "show") == '9 ["a","b"]'


def test_those_of_one_run_go_first_and_end_with_it(started, said):
    app = started("--port 9 --tags a")
    assert said(app, "deploy", "x", "--port", "1") == "x False 1"
    assert said(app, "deploy", "x") == "x False 9"  # the same flag, so the same value
    assert said(app, "show", "--tags", "b") == '9 ["b"]'
    with pytest.raises(TooLate, match="--port can't set it now"):
        app.run("idle", "--port", "1")


def test_an_app_that_hands_its_line_over_works_as_it_did(started, said):
    for line, printed in [
        ("show --port 9", "9 []"),
        ("--port 9 show --tags a", '9 ["a"]'),
        ("deploy x --wait", "x True 0"),
        ("deploy -- --wait", "--wait False 0"),
    ]:
        app = started(line)
        assert said(app, *line.split()) == said(app, *line.split()) == printed
    with pytest.raises(Invalid, match="doesn't take --prot"):
        started("show --prot 9").run("show", "--prot", "9")


def test_the_process_is_asked_once_when_the_app_is_made(make, monkeypatch, said):
    app, _ = make(SOURCE)
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "9"])
    assert said(app, "show") == "80 []"  # it was made before
    one, other = again(app), again(app)
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "10"])
    assert said(one, "show") == said(other, "show") == "9 []"
    with pytest.raises(TypeError, match="list of words"):
        App("x", file="acme.main", args="--port 9")


async def test_whoever_needs_them_has_them(started):
    app = started("--port 9 x")
    given = await app.container.get(AppArguments)
    assert given.words == ["--port", "9", "x"]
    assert await app.container.get(Setting, "port") == 9  # with no run and no config
    assert given.left == ["x"]
    assert Arguments not in app.container.values


def test_a_wrong_line_is_wrong_every_time(started):
    app = started("--port")
    for _ in range(2):
        with pytest.raises(Invalid, match="--port: expected one argument"):
            _ = app.config.tags
        with pytest.raises(Invalid, match="--port: expected one argument"):
            app.run("show")


def test_a_module_that_comes_after_the_config_was_asked(make, written, said):
    make(SOURCE)
    plug = written.load(
        "plug", HEAD + RABBIT + "@command\ndef url(c: Connection): return c.url"
    )
    app = App(
        "acme",
        file="acme.main",
        autoload=False,
        args=["--rabbitmq-url", "x", "--port", "9"],
    )
    assert app.config.port == 9
    app.load(plug.Plug)
    assert app.config.rabbitmq.url == said(app, "url") == "x"


@pytest.fixture
def logs(monkeypatch):
    from kubed.core.registry import registry

    monkeypatch.setattr(registry, "CLASSIFIERS", [*registry.CLASSIFIERS, OURS])


def test_the_logging_hears_them(logs, started, capsys, tmp_path):
    source = (
        "import logging\n@command\ndef tell(): logging.getLogger('x').info('heard')"
    )
    started("--log-level warning", source).run("tell")
    assert "heard" not in capsys.readouterr().err
    app = started("--log-level warning", source)
    app.run("tell", "--log-level", "info")
    assert "heard" in capsys.readouterr().err
    (tmp_path / "c.yaml").write_text("logging: {format: '<%(message)s>'}")
    started(f"--config-file {tmp_path / 'c.yaml'}", source).run("tell")
    assert "<heard>" in capsys.readouterr().err


def test_the_config_file(started, tmp_path):
    (tmp_path / "c.yaml").write_text("port: 7")
    app = started(f"--config-file={tmp_path / 'c.yaml'}")
    assert app.config.port == 7
    with pytest.raises(TooLate, match="the config file was read"):
        app.run("idle", "--config-file", "other.yaml")


# --- What nothing takes ------------------------------------------------------------------


def test_a_mistyped_flag_is_told_once_and_without_its_value(started, said, caplog):
    app = started("--prot=s3cret --tags a --nope 5")
    assert said(app, "show") == '80 ["a"]'
    assert said(app, "idle") == "idle"
    assert caplog.messages == [
        "the app was started with what it doesn't know: nothing takes --prot, --nope"
    ]


@pytest.mark.parametrize(
    "line", ["--port 9", "deploy x --wait", "-5", "x y z", "--no-wait --port 1", ""]
)
def test_what_something_takes_is_not(started, said, caplog, line):
    app = started(line)
    assert said(app, "idle") == "idle"
    assert caplog.messages == []


def test_a_flag_that_is_for_another_app_is_not(started, make, said, caplog):
    make(
        "setting('other', str, default='')\n@command\ndef it(x: Annotated[str, Field(arg='--its')] = ''): ...",
        "two",
    )
    assert said(started("--other x --its y"), "idle") == "idle"
    assert caplog.messages == []


def test_nobody_can_tell_when_a_command_reads_the_line(started, said, caplog):
    source = "@command\ndef idle(): ...\n@command\ndef own(line: __import__('kubed.core').core.Arguments): ...\n"
    said(started("--mine", source), "idle")
    assert caplog.messages == []


def test_a_module_that_may_come_has_its_time(make, written, caplog, monkeypatch):
    written.write(
        "plug", HEAD + "class Plug(KubedModule): ...\nsetting('late', str, default='')"
    )
    dist(written.root, "plug", "modules.kubed.io", {"plug": "plug:Plug"})
    make(
        "@command\ndef idle(): ...\n@command\ndef init(modules: Modules): modules.load('plug')"
    )
    for line, told in [("--late x", []), ("--later x", ["nothing takes --later"])]:
        app = App("acme", file="acme.main", autoload=False, args=line.split())
        app.run("idle")
        assert caplog.messages == []  # it may be for a module
        app.run("init")
        app.run("idle")
        assert [each.partition("know: ")[2] for each in caplog.messages] == told
    (written.root / "main.py").write_text(
        "from kubed.core import App, command\n@command\ndef idle(): ...\n"
        "App('acme', autoload=False).run('idle')\nprint('over', flush=True)"
    )
    done = subprocess.run(
        [sys.executable, "-u", "main.py", "--later"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=written.root,
    )
    over, last = done.stdout.splitlines()  # nothing ever came
    assert over == "over" and "nothing takes --later" in last


# --- Words -------------------------------------------------------------------------------


def test_a_word_by_its_position(started, said):
    app = started("show --port 9 a b", SOURCE + WORDS)
    assert said(app, app.config.entrypoint) == "9 []"
    assert app.config.rest == ["a", "b"]
    app = started("", SOURCE + WORDS)
    assert (app.config.entrypoint, app.config.rest) == ("idle", [])
    app = started("-- --odd -x", SOURCE + WORDS)
    assert (app.config.entrypoint, app.config.rest) == ("--odd", ["-x"])


def test_the_order_of_declaring_plays_no_part(started):
    app = started("a b", "setting('b', str, arg=2)\nsetting('a', str, arg=1)")
    assert (app.config.a, app.config.b) == ("a", "b")


def test_a_word_after_an_unknown_flag_is_not_guessed(started):
    app = started("idle --prot 9", SOURCE + WORDS)
    assert app.config.entrypoint == "idle"
    with pytest.raises(Invalid, match="nobody can tell which word is the one for rest"):
        _ = app.config.rest
    with pytest.raises(Invalid, match="--prot is no flag of a setting"):
        _ = started("--prot s3cret idle", SOURCE + WORDS).config.entrypoint


def test_a_word_is_not_used_twice(started, said):
    app = started("first", SOURCE + WORDS)
    with pytest.raises(
        Miswired, match="word 1 of the line is the setting 'entrypoint'"
    ):
        app.run(*app._args.words)  # as app.run(*sys.argv[1:]) does
    app = started("first", SOURCE + WORDS)
    assert app.config.entrypoint == "first"
    with pytest.raises(Miswired, match="give the setting a flag in place of arg=1"):
        app.run(*app._args.words)
    assert said(app, app.config.entrypoint) == "first"
    # A command that doesn't ask for it is none of its business.
    app = started("deploy x", SOURCE + WORDS)
    assert said(app, *app._args.words) == "x False 0"


def test_more_words_than_there_are_places(started, said, caplog):
    app = started(
        "idle s3cret y",
        "setting('a', str, default='', arg=1)\n@command\ndef idle(): ...",
    )
    said(app, app.config.a)
    assert [each.partition("know: ")[2] for each in caplog.messages] == [
        "no setting has a place for the last 2 of its words"
    ]


@pytest.mark.parametrize(
    ("source", "why"),
    [
        (
            "setting('a', str, arg=1)\nsetting('b', str, arg=1)",
            "more than one setting has the word 1",
        ),
        (
            "setting('a', list[str], arg=1)\nsetting('b', str, arg=2)",
            "a list has to be the last",
        ),
    ],
)
def test_two_keys_for_one_word(started, source, why):
    app = started("x y", source)
    for name in "ab":
        with pytest.raises(Miswired, match=why):
            _ = app.config[name]


def test_a_secret_by_a_word_is_masked(logs, started, capsys):
    source = """
import logging
from pydantic import SecretStr
setting("token", SecretStr, arg=1)
@command
def idle(token: Setting[SecretStr]): logging.getLogger("x").error("it is %s", token.value.get_secret_value())
"""
    assert started("s3cret-token", source).run("idle") == 0
    said = capsys.readouterr().err
    assert "s3cret" not in said and "it is ***" in said


# --- Help --------------------------------------------------------------------------------


def test_help_says_what_the_app_is_started_with(started, said):
    app = started("--help", "remove(Command, 'schema')" + SOURCE + WORDS)
    assert said(app, app.config.entrypoint) == textwrap.dedent("""\
        usage: acme ENTRYPOINT REST... [flags]

        commands:
          validate  Checks the whole config
          idle
          show
          deploy
          first

        arguments:
          ENTRYPOINT  What to do. [env ENTRYPOINT, default idle]
          REST        [env REST]

        global flags:
          --port NUMBER       Where. [env PORT, default 80]
          --tags TEXT...      [env TAGS]
          --config-file TEXT  The config file [env CONFIG_FILE]""")
    assert said(app, "show") == ""  # once, and nothing is run after it


def test_help_of_an_app_that_runs_one_command(started, said):
    source = "@command\ndef serve(loud: Annotated[bool, Field(arg='--loud')] = False):\n    '''Serves.'''\n    SEEN.append(1)"
    shown = said(started("--help", SOURCE + source), "serve")
    assert shown.startswith("usage: acme [flags]\n\nServes.")
    assert "--loud" not in shown and "--config-file" in shown
    # A word is for somebody, and the line is handed on later.
    app = started("deploy --help", SOURCE)
    assert said(app, "idle") == "idle"
    assert "usage: acme deploy NAME" in said(app, "deploy", "--help")


def test_help_comes_before_what_is_missing(started, capsys):
    with pytest.raises(SystemExit) as left:
        _ = started("--help", "setting('entrypoint', str, arg=1)").config.entrypoint
    assert left.value.code == 0
    assert capsys.readouterr().out.startswith("usage: acme ENTRYPOINT")


def test_a_number_is_no_place_of_a_command(started):
    source = "@command\ndef it(x: Annotated[str, Field(arg=1)] = ''): ..."
    with pytest.raises(Miswired, match='each with arg="name"'):
        started("", source).run("it")


def test_a_real_process(tmp_path):
    (tmp_path / "main.py").write_text(
        textwrap.dedent("""
        import sys
        from kubed.core import App, KubedError, Setting, command, setting
        setting("entrypoint", str, default="breakfast", arg=1)
        setting("port", int, default=80)
        @command
        def breakfast(port: Setting[int]): return f"breakfast {port}"
        @command
        def dinner(port: Setting[int]): return f"dinner {port}"
        def main():
            app = App("shop", autoload=False)
            try: return app.run(app.config.entrypoint)
            except KubedError as error: return app.report(error)
        sys.exit(main())
    """)
    )

    def run(*words: str):
        command = [sys.executable, "main.py", *words]
        return subprocess.run(command, capture_output=True, text=True, cwd=tmp_path)

    assert run().stdout == "breakfast 80\n"
    assert run("dinner", "--port", "9").stdout == "dinner 9\n"
    assert "nothing takes --prot" in run("dinner", "--prot=9").stderr
    wrong = run("--port", "x")
    assert (wrong.returncode, wrong.stdout) == (2, "")
