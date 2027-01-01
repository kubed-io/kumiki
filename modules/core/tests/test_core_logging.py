"""What an app that runs logs, where it goes and how it looks."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys

import pytest

from kubed.core import App, KubedError, Logging, Unavailable, hold, quiet
from kubed.core.errors import Denied, Misconfigured, level_of
from kubed.core.logs import loggers
from kubed.core.logs.key import SETTINGS
from kubed.core.logs.setup import LOGS

pytestmark = pytest.mark.unit

HEAD = """
import logging
from typing import Annotated
from kubed.core import (
    App, Config, Field, Label, Logging, KubedModule, Property, Run, Server, Unavailable, before,
    command, config, hold, key, provide, quiet, remove, worker,
)
log = logging.getLogger("acme.poll")
"""
TIME = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z"


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch):
    for name in ("LOG_LEVEL", "LOG_LEVELS", "LOG_FORMAT", "CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(loggers, "_QUIET", {})
    monkeypatch.setattr(loggers, "_HELD", {})


@pytest.fixture
def make(written):
    def make(source: str, **modules: str) -> App:
        sys.modules.pop("acme.main", None)
        written.load("acme.main", HEAD + source)
        app = App("acme", file="acme.main", autoload=False, version="1.2")
        for each, its in modules.items():
            app.load(written.load(each, HEAD + its).Plug)
        return app

    return make


@pytest.fixture
def said(make, capsys):
    """The lines that a command ``go`` with this body logs, without their times."""

    def said(body: str, *words: str, before: str = "", **modules: str) -> list[str]:
        app = make(f"{before}\n@command\ndef go():\n    {body}\n", **modules)
        assert app.run("go", *words) == 0
        lines = capsys.readouterr().err.splitlines()
        return [re.sub(f"^{TIME} ", "", line) for line in lines]

    return said


# --- How a line looks -------------------------------------------------------------------


def test_a_line_has_its_time_in_utc(make, capsys):
    make("@command\ndef go(): log.info('hi')").run("go")
    assert re.fullmatch(f"{TIME} INFO acme.poll: hi\n", capsys.readouterr().err)


GONE = 'Unavailable("no answer", detail="a host")'


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("log.info('polled %d', 3)", "INFO acme.poll: polled 3"),
        ("log.debug('x')", None),
        (
            "log.warning('slow', extra={'s': 4.2, 'why': 'two words', 'n': None})",
            'WARNING acme.poll: slow s=4.2 why="two words" n=null',
        ),
        (
            f"log.error('failed', exc_info={GONE}, extra={{'n': 1}})",
            'ERROR acme.poll: failed: no answer (detail="a host") n=1',
        ),
        (
            f"log.error('failed', exc_info=ExceptionGroup('', [{GONE}, Unavailable('b')]))",
            'ERROR acme.poll: failed: no answer (detail="a host"); b',
        ),
        ("log.info('a %d', 'b')", "INFO acme.poll: a %d ('b',) ("),
        ("log.info('\\x1b[2J\\r')", "INFO acme.poll: \\x1b[2J\\x0d"),
        ("log.info('', extra={'color_message': 'x'})", "INFO acme.poll: "),
    ],
)
def test_text(said, body, line):
    lines = said(body)
    if line is None:
        assert lines == []
    else:
        assert len(lines) == 1 and lines[0].startswith(line)


def test_nobody_can_pass_a_text_off_as_a_line(said):
    lines = said("log.info('a\\n2026-01-01T00:00:00.000Z INFO b: c')")
    assert lines == ["INFO acme.poll: a", "  2026-01-01T00:00:00.000Z INFO b: c"]


BUG = """try: raise ValueError("a bug")
    except ValueError as error: log.error("oh", exc_info=error)"""


def test_a_bug_has_its_traceback_and_a_foreseen_error_has_it_at_debug(said, make):
    lines = said(BUG)
    assert lines[:2] == ["ERROR acme.poll: oh", "  Traceback (most recent call last):"]
    assert lines[-1] == "  ValueError: a bug"
    foreseen = BUG.replace("ValueError", "Unavailable")
    assert said(foreseen) == ["ERROR acme.poll: oh: a bug"]
    assert said(foreseen, "--log-levels", "acme=debug")[-1].endswith(
        ".Unavailable: a bug"
    )


def test_json(make, capsys):
    app = make(f"""
class Gone(Unavailable):
    code = "gone"
    def log_fields(self): return {{**super().log_fields(), "port": 443}}
@command
def go():
    log.info("é %s", "x", extra={{"level": 1, "nan": float("nan"), "of": {{1: [log]}}}})
    try: open("/nowhere")
    except OSError as error: gone = Gone("no answer", detail="host"); gone.__cause__ = error
    log.error("failed", exc_info=gone)
    {BUG}
""")
    app.run("--log-format", "JSON", "go")
    first, second, third = map(json.loads, capsys.readouterr().err.splitlines())
    assert re.fullmatch(TIME, first.pop("time"))
    assert first == {
        "level": "INFO",
        "logger": "acme.poll",
        "message": "é x",
        "level_": 1,
        "nan": "nan",
        "of": {"1": ["<Logger acme.poll (INFO)>"]},
    }
    (error,) = second["errors"]
    assert error.pop("cause").startswith("FileNotFoundError: [Errno 2]")
    assert error == {
        "type": "Gone",
        "code": "gone",
        "message": "no answer",
        "detail": "host",
        "port": 443,
    }
    assert "traceback" not in second
    assert third["errors"] == [{"type": "ValueError", "message": "a bug"}]
    assert third["traceback"].endswith("ValueError: a bug")


def test_what_breaks_while_it_is_written_breaks_no_line(said):
    broken = """
class Bad:
    def __str__(self): raise RuntimeError
    __repr__ = __str__
class Gone(Unavailable):
    def log_fields(self): raise KeyError("port")
circle = []
circle.append(circle)
"""
    body = """log.info(Bad())
    log.info("a", extra={"bad": Bad(), "circle": circle})
    log.info("b", exc_info=Gone("no answer"))"""
    first, second, third = said(body, before=broken)
    assert first.startswith("INFO acme.poll: <Bad>")
    assert second.startswith("INFO acme.poll: a bad=<Bad> circle=[[")
    assert third == (
        'INFO acme.poll: b: no answer (detail="its log_fields failed: KeyError")'
    )


# --- What is set ------------------------------------------------------------------------

THREE = "log.debug('d'); log.info('i'); logging.getLogger('other').info('o')"


@pytest.mark.parametrize(
    ("words", "env", "has"),
    [
        ("", {}, "io"),
        ("--log-level debug", {}, "dio"),
        ("--log-level=warning", {"LOG_LEVEL": "DEBUG"}, ""),
        ("", {"LOG_LEVEL": " Debug "}, "dio"),
        ("", {"LOG_LEVEL": ""}, "io"),
        ("", {"LOG_LEVELS": "acme = debug, other=error,"}, "di"),
        ("", {"LOG_LEVELS": '{"acme.poll": "debug"}'}, "dio"),
        ("--log-levels root=error,acme=info", {}, "i"),
    ],
)
def test_levels(said, monkeypatch, words, env, has):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    lines = [
        line
        for line in said(THREE, *words.split())
        if "acme" in line or "other" in line
    ]
    assert "".join(line[-1] for line in lines) == has


def test_the_file_and_a_pattern(said, tmp_path):
    file = tmp_path / "app.yaml"
    file.write_text(
        "logging:\n  format: '%(name)s|%(trace)s|%(message)s'\n  levels: {acme: error}\n"
    )
    assert said(THREE, "--config-file", str(file)) == ["other|-|o"]


@pytest.mark.parametrize(
    ("env", "value", "why"),
    [
        ("LOG_LEVEL", "loud", "Input should be 'CRITICAL'"),
        ("LOG_FORMAT", "pretty", "it is neither text, json nor a pattern"),
        ("LOG_FORMAT", "%(levelname)d", "it is neither text, json nor a pattern"),
        ("LOG_LEVELS", "acme", "it is written as name=level"),
        ("LOG_LEVELS", "=debug", "the name of a logger is missing"),
        ("LOG_LEVELS", "{acme", "it isn't valid JSON"),
    ],
)
def test_a_wrong_one_is_a_setup_error_in_one_line(make, monkeypatch, env, value, why):
    monkeypatch.setenv(env, value)
    app = make("@command\ndef go(): raise AssertionError")
    with pytest.raises(Misconfigured, match=why) as wrong:
        app.run("go")
    assert f"(env {env})" in str(wrong.value) and "\n" not in str(wrong.value)
    assert app.run("go", "--help") == 0


def test_what_is_said_of_the_key_beside_its_class_is_true():
    from kubed.config import Key

    true = Key("logging", Logging).settings
    names = ("path", "type", "env", "arg", "kind", "doc", "required")
    for ours, one in zip(SETTINGS, true, strict=True):
        for name in names:
            assert getattr(ours, name) == getattr(one, name)
    assert Logging().model_dump() == {"level": "INFO", "format": "text", "levels": {}}


# --- Marks ------------------------------------------------------------------------------

MARKS = """
quiet("noisy")
quiet("traffic", at_debug=True)
hold("args")
"""
EACH = """for name in ("noisy", "traffic", "args", "args.below"):
        for level in (10, 20, 30): logging.getLogger(name).log(level, name)"""


@pytest.mark.parametrize(
    ("words", "has"),
    [
        ((), {"noisy": "W", "traffic": "W", "args": "IW", "args.below": "IW"}),
        (
            ("--log-level", "debug"),
            {"noisy": "W", "traffic": "DIW", "args": "IW", "args.below": "IW"},
        ),
        (
            ("--log-levels", "noisy=debug,args=debug,args.below=debug"),
            {"noisy": "DIW", "traffic": "W", "args": "IW", "args.below": "IW"},
        ),
        (("--log-level", "error"), {}),
    ],
)
def test_marks(said, words, has):
    found: dict[str, str] = {}
    for line in said(EACH, *words, before=MARKS):
        level, name, *_ = line.split()
        if name != "kubed.core:" and name != "asyncio:":
            found[name[:-1]] = found.get(name[:-1], "") + level[0]
    assert found == has


def test_at_debug_the_app_says_which_are_marked(said):
    lines = said("quiet('late')", "--log-level", "debug", before=MARKS)
    assert (
        "DEBUG kubed.core: these loggers are quiet, until LOG_LEVELS names them: noisy"
        in lines
    )
    assert "DEBUG kubed.core: these loggers are held, whatever is set: args" in lines
    assert not any("these loggers" in line for line in said("...", before=MARKS))


def test_a_mark_that_comes_late_counts_and_the_stricter_one_wins(said):
    body = """quiet("late"); hold("deep", at="warning"); hold("deep")
    quiet("traffic")
    for name in ("late", "deep", "traffic"): logging.getLogger(name).info("no")"""
    lines = said(body, "--log-level", "debug", before=MARKS)
    assert not [line for line in lines if line.endswith(": no")]


@pytest.mark.parametrize("wrong", [lambda: quiet(""), lambda: hold("a", at="loud")])
def test_a_wrong_mark(wrong):
    with pytest.raises(ValueError, match="is no"):
        wrong()


# --- Errors -----------------------------------------------------------------------------


def test_a_class_raises_what_the_place_says_and_never_lowers_it():
    class Serious(Denied):
        log_level = logging.ERROR

    class Nothing(Unavailable):
        log_level = logging.DEBUG

    assert level_of(Serious("x"), logging.WARNING) == logging.ERROR
    assert level_of(Nothing("x"), logging.WARNING) == logging.WARNING
    assert level_of(Nothing("x")) == logging.DEBUG
    assert level_of(KubedError("x")) == logging.WARNING
    assert level_of(ValueError("x")) == logging.ERROR


# --- Whose it is ------------------------------------------------------------------------


def test_an_apps_own_section_and_a_modules(said):
    own = """
@config("logging")
class Own(Logging):
    level: str = Field("DEBUG", env="LOG_LEVEL", arg="--log-level")
"""
    assert "DEBUG acme.poll: d" in said(THREE, before=own)
    assert "DEBUG acme.poll: d" not in said(THREE, "--log-level", "INFO", before=own)
    assert "DEBUG acme.poll: d" in said(
        THREE, plug=own + "class Plug(KubedModule): ..."
    )


def test_one_that_is_no_key_but_made(said):
    plug = """
class Plug(KubedModule):
    @provide(symbol=Annotated[Property, Label("logging")])
    def quieter(self): return Logging(level="warning")
"""
    assert said("log.info('i'); log.warning('w')", plug=plug) == [
        "WARNING acme.poll: w"
    ]


def test_what_a_module_logs_while_it_is_loaded(written, capsys, make):
    source = """
class Plug(KubedModule):
    def on_load(self): log.info("loading"); quiet("noisy")
@config("logging")
class Own(Logging):
    format: str = Field("json", env="LOG_FORMAT", arg="--log-format")
"""
    app = make(
        "@command\ndef go(): log.info('ran'); logging.getLogger('noisy').info('x')"
    )
    written.load("plug", HEAD + source)
    app.modules.load_all = lambda: app.load(sys.modules["plug"].Plug)
    app.autoload = True
    app.run("go")
    first, second = capsys.readouterr().err.splitlines()
    assert first.endswith("INFO acme.poll: loading")
    assert json.loads(second)["message"] == "ran"


def test_an_app_that_removes_it_has_python_as_it_is(said):
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    took = 'remove(Property, "logging")'
    assert said("log.info('x')", before=took) == []
    assert root.handlers == before and root.level == level


def test_an_apps_hook_has_the_last_word(said):
    hook = """
@before()
def own():
    logging.getLogger().handlers[-1].setFormatter(logging.Formatter("mine %(message)s"))
"""
    assert said("log.info('x')", before=hook) == ["mine x"]


def test_only_what_writes_to_the_terminal_is_taken_off(said, tmp_path):
    file = tmp_path / "x.log"
    own = f"""
import sys
lib = logging.getLogger("acme.lib")
lib.propagate = False
lib.handlers = [logging.StreamHandler(), logging.StreamHandler(sys.stdout),
    logging.FileHandler({str(file)!r}, delay=True)]
"""
    assert said("lib.warning('x')", before=own) == ["WARNING acme.lib: x"]
    assert file.read_text() == "x\n"
    lib = logging.getLogger("acme.lib")
    assert len(lib.handlers) == 1
    LOGS.undo()
    assert len(lib.handlers) == 3 and lib.propagate is False
    for each in lib.handlers:
        each.close()
    lib.handlers, lib.propagate = [], True


def test_what_a_library_puts_up_in_the_middle_is_taken_off_before_it_writes(said):
    late = """lib = logging.getLogger("acme.late")
    lib.addHandler(logging.StreamHandler())
    lib.propagate = False
    logging.getLogger("acme.late.part").warning("x")
    log.info("y")"""
    assert said(late) == ["WARNING acme.late.part: x", "INFO acme.poll: y"]
    LOGS.undo()
    lib = logging.getLogger("acme.late")
    assert len(lib.handlers) == 1 and lib.propagate is False
    lib.handlers, lib.propagate = [], True


def test_a_test_that_listens_hears_more_than_is_written(said, caplog):
    caplog.set_level(logging.DEBUG)
    assert said(THREE) == ["INFO acme.poll: i", "INFO other: o"]
    assert [each for each in caplog.messages if len(each) == 1] == ["d", "i", "o"]


def test_a_second_run_has_nothing_of_the_first(make, capsys):
    app = make(f"@command\ndef go(): {THREE}")
    app.run("go", "--log-levels", "acme=error", "--log-format", "json")
    capsys.readouterr()
    app.run("go")
    assert [line[25:] for line in capsys.readouterr().err.splitlines()] == [
        "INFO acme.poll: i",
        "INFO other: o",
    ]
    assert logging.getLogger().handlers.count(LOGS.handler) == 1


# --- What serves ------------------------------------------------------------------------


def test_what_serves_says_when_it_begins_and_ends(make, capsys):
    app = make("""
@provide(symbol=Server)
class Lines(Server):
    def __init__(self, app: Run): self.app = app
    async def serve(self): self.app.stop()
    async def stop(self): ...
@worker(every=60)
def poll(): ...
@worker
def other(): ...
""")
    assert app.run("serve") == 0
    lines = [line[25:] for line in capsys.readouterr().err.splitlines()]
    assert lines[:3] == [
        "INFO kubed.core: acme 1.2 serves Lines",
        "INFO kubed.core: nothing has started the worker poll, the worker other",
        "INFO kubed.core: stopping Lines: it was told to",
    ]
    assert re.fullmatch(
        r"INFO kubed.core: stopped Lines, after \d\.\d s. It had served for 0:00:0\d",
        lines[3],
    )


def test_what_a_servers_library_puts_up_is_taken_off(make, capsys):
    app = make("""
@provide(symbol=Server)
class Lines(Server):
    def __init__(self): logging.getLogger("acme.lib").addHandler(logging.StreamHandler())
    async def serve(self): logging.getLogger("acme.lib").info("once")
    async def stop(self): ...
""")
    app.run("serve")
    assert capsys.readouterr().err.count("once") == 1


@pytest.mark.parametrize(
    ("does", "why"),
    [("...", "what it served has ended"), (f"raise {GONE}", "an error ended it")],
)
def test_it_says_why_it_stops(make, capsys, does, why):
    app = make(f"""
@provide(symbol=Server)
class Lines(Server):
    async def serve(self): {does}
    async def stop(self): ...
""")
    try:
        app.run("serve")
    except KubedError as error:
        app.report(error)
        assert 'ERROR kubed.core: acme ended: no answer (detail="a host")' in (
            err := capsys.readouterr().err
        )
    else:
        err = capsys.readouterr().err
    assert f"stopping Lines: {why}\n" in err


# --- What it costs, and who has none ----------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "[App('a', version='1').run(each) for each in ('--help', '--version')]",
        "import kubed.core",
    ],
)
def test_who_logs_nothing_loads_nothing(line):
    code = f"""
import logging, sys
from kubed.core import App
before = logging.getLogger().handlers[:], logging.getLogRecordFactory()
{line}
assert before == (logging.getLogger().handlers, logging.getLogRecordFactory())
assert not {{"pydantic", "kubed.core.logs.setup"}} & set(sys.modules)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_an_app_that_logs_loads_no_pydantic():
    code = """
import logging, sys
from kubed.core import App, command
@command
def go(): logging.getLogger("x").info("at amqp://a:b@example.com")
App("a", autoload=False).run("go")
assert "pydantic" not in sys.modules
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stderr.endswith("INFO x: at amqp://***@example.com\n")
