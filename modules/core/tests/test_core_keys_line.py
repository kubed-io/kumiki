"""The keys of the config and the command line, the file and the runs of an app."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import asyncio
import importlib
import subprocess
import sys
import threading
from typing import Annotated

import pytest
from app_ends import again
from entrypoint_dists import dist
from test_core_keys import HEAD, PAGE, RABBIT, make, nothing_set, value

from kubed.core import Arguments, Invalid, Label, Setting
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

APP = (
    PAGE
    + """
NAME = Annotated[str, Field(arg="name")]
setting("debug", bool, default=False)
setting("tags", list[str], default=[])
setting("site_name", str, default="none")
setting("broken", int, default=1)
class Client:
    def __init__(self): SEEN.append("client")
@command
def show(page: Page): return page.description
@command
def idle(): return "idle"
@command
def every(debug: Setting[bool], tags: Setting[list[str]], site_name: Setting[str]):
    return f"{debug} {tags} {site_name}"
@command
def send(client: Client, name: NAME, loud: Annotated[bool, Field(arg="--loud")] = False):
    return f"{name} {loud}"
@commands
class Service:
    @command
    def find(self, name: NAME, description: Setting[str]): return f"{name}: {description}"
@command
def broken(broken: Setting[int]): return broken
"""
)


@pytest.fixture
def said(make, capsys):
    app, _ = make(APP)

    def run(*words: str) -> str:
        assert again(app).run(*words) == 0
        return capsys.readouterr().out.strip()

    return run


# --- Flags -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "printed"),
    [
        ("show", "nothing yet"),
        ("--description x show", "x"),
        ("show --description x", "x"),
        ("show --description=x=y", "x=y"),
        ("--description x service find bob", "bob: x"),
        ("service --description x find bob", "bob: x"),
        ("service find --description x bob", "bob: x"),
        ("service find bob --description x", "bob: x"),
        ("--debug every --tags a --site-name s --tags b", 'True ["a","b"] s'),
        ("every --debug --no-debug", "False [] none"),
        ("show --description a --description b", "b"),
        ("send --debug bob --loud", "bob True"),
        ("send -- --debug", "--debug False"),
        ("--debug -- send bob", "bob False"),
        ("idle --broken x", "idle"),  # nothing asks for it, so nothing checks it
        ("show --description  ", "nothing yet"),
    ],
)
def test_a_keys_flag_may_stand_anywhere(said, line, printed):
    words = line.split(" ") if line.endswith("  ") else line.split()
    assert (
        said(*[w for i, w in enumerate(words) if w or i == len(words) - 1]) == printed
    )


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ("send bob --descripton x", "send doesn't take --descripton$"),
        ("send bob --description", "--description: expected one argument"),
        ("--descripton x send bob", "no command '--descripton'"),
        ("send bob --debug=s3", "--debug"),
        ("--debug", "no command was given"),
    ],
)
def test_a_mistyped_line_builds_nothing(make, line, why):
    app, module = make(APP)
    with pytest.raises((Invalid, Missing), match=why):
        app.run(*line.split())
    assert module.SEEN == []


def test_a_flag_of_a_key_and_of_the_command(make):
    app, _ = make(
        APP
        + """
@command
def other(description: Annotated[int, Field(arg="--description")] = 0): ...
@command
def short(description: Annotated[str, Field(arg="-d --description")] = ""): ...
@command
def off(no_debug: Annotated[str, Field(arg="--no-debug")] = ""): ...
@command
def same(text: Annotated[str, Field(arg="--description")], debug: Annotated[bool, Field(arg="--debug")],
         tags: Annotated[list[str], Field(arg="--tags")], page: Page):
    return f"{text} {page.description} {debug} {tags}"
"""
    )
    for name in ("other", "short", "off"):
        with pytest.raises(Miswired, match=f"^{name} and the setting '(desc|debug)"):
            app.run(name)
    assert app.run("idle") == 0


def test_the_same_flag_of_both_gives_both_its_value(make, capsys):
    app, _ = make(
        APP
        + """
@command
def same(text: Annotated[str, Field(arg="--description")], page: Page,
         debug: Annotated[bool, Field(arg="--debug")] = False, tags: Annotated[list[str], Field(arg="--tags")] = ()):
    return f"{text} {page.description} {debug} {tags}"
"""
    )
    assert app.run("--tags", "1", "same", "--description", "x", "--debug") == 0
    assert capsys.readouterr().out == "x x True ['1']\n"
    with pytest.raises(Invalid, match="same needs --description"):
        app.run("same")


def test_a_clashing_flag_is_an_error_when_it_is_used(make):
    app, _ = make(APP + "setting('no_debug', str, default='')\n")
    assert app.run("idle") == 0
    for line in (["--debug"], ["--no-debug"]):
        with pytest.raises(
            Miswired, match="more than one setting has the flag --no-debug"
        ):
            app.run("idle", *line)


def test_the_flag_of_a_key_that_two_modules_have(make):
    plug = "class Plug(KubedModule): ...\nsetting('name', str, default='x')\n"
    app, _ = make(APP, one=plug, two=plug)
    assert app.run("idle") == 0
    with pytest.raises(Missing, match="more than one module"):
        app.run("idle", "--name", "x")


def test_a_moved_keys_flag(make, capsys):
    app, _ = make(
        "move(Setting, 'rabbitmq', 'broker')\n",
        plug=RABBIT
        + "@command\ndef url(connection: Connection): return connection.url\n",
    )
    assert app.run("url", "--broker-url", "x") == 0
    assert capsys.readouterr().out == "x\n"
    with pytest.raises(Invalid, match="doesn't take --rabbitmq-url"):
        app.run("url", "--rabbitmq-url", "x")


def test_a_key_named_like_a_command(make, capsys):
    app, _ = make(
        APP
        + "setting('show', str, default='')\n@command\ndef it(show: Setting[str]): return show"
    )
    assert app.run("it", "--show", "show") == 0
    assert again(app).run("--show", "it", "show") == 0
    assert capsys.readouterr().out == "show\nnothing yet\n"


# --- The file ----------------------------------------------------------------------------


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("description: file\nbroken: s3cret\n")
    return path


def test_each_source_over_the_one_before(said, file, monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_FILE", str(file))
    assert said("show") == "file"
    monkeypatch.setenv("DESCRIPTION", "env")
    assert said("show") == "env"
    assert said("show", "--description", "flag") == "flag"
    monkeypatch.setenv("DESCRIPTION", " ")
    other = tmp_path / "other.yaml"
    other.write_text("description: other\n")
    assert said("--config-file", str(other), "show") == "other"
    monkeypatch.setenv("CONFIG_FILE", "")
    assert said("show") == "nothing yet"


def test_a_wrong_value_ends_the_app_with_2(make, file, capsys, monkeypatch):
    app, _ = make(APP)
    with pytest.raises(Misconfigured) as failed:
        app.run("broken", "--config-file", str(file))
    assert app.report(failed.value) == 2
    said = capsys.readouterr().err
    assert said.splitlines() == [
        f"acme: broken (file {file}): Input should be a valid integer, unable to parse string as an integer",
        "  while building the setting 'broken'",
    ]
    assert "s3cret" not in said
    with pytest.raises(ValueError, match="does not exist"):
        again(app).run("broken", "--config-file", "nowhere.yaml")
    assert again(app).run("idle", "--config-file", "nowhere.yaml") == 0


def test_the_file_is_read_once_and_an_unknown_name_is_one_warning(
    make,
    file,
    caplog,
    monkeypatch,
):
    from kubed.config.sources import file as file_module

    reads, parse = [], file_module._parse_file
    monkeypatch.setattr(
        file_module, "_parse_file", lambda p: reads.append(p) or parse(p)
    )
    file.write_text("descripton: s3cret\nrabbitmq: {}\ndebug: true\n")
    monkeypatch.setenv("CONFIG_FILE", str(file))
    app, _ = make(APP + "move(Setting, 'rabbitmq', 'broker')", plug=RABBIT)
    assert app.run("idle") == 0
    assert reads == [] and caplog.messages == []
    assert app.run("every") == 0
    assert app.run("show") == 0
    assert len(reads) == 1
    assert len(caplog.messages) == 1
    said = caplog.messages[0]
    assert said.startswith(
        f"{file} has 'descripton', 'rabbitmq' (it is 'broker' by now), and there is no"
    )
    assert "s3cret" not in said


@pytest.mark.parametrize("words", [["url"], ["deep", "url"]])
def test_a_key_that_a_hook_loads_is_known_to_the_file(
    words,
    make,
    written,
    file,
    caplog,
    monkeypatch,
):
    """The config itself can say which modules are loaded."""
    written.write("plug", HEAD + RABBIT)
    file.write_text("modules: [plug]\nrabbitmq: {url: file}\n")
    monkeypatch.setenv("CONFIG_FILE", str(file))
    app, _ = make(
        """
setting("modules", list[str], default=[])
@before()
def choose(modules: Setting[list[str]], loader: Modules):
    import importlib
    for name in modules: loader.load(importlib.import_module(name).Plug)
@command
async def url(container: Container): return (await container.get(Setting, "rabbitmq")).value.url
@command
def fails(): raise LookupError
@commands
class Deep:
    @command
    async def url(self, container: Container): return await url(container)
"""
    )
    assert app.run(*words) == 0
    assert caplog.messages == []
    file.write_text("module: [plug]\n")  # it loads nothing, and the command fails
    with pytest.raises(LookupError):
        again(app).run("fails")
    assert len(caplog.messages) == 1 and "'module'" in caplog.messages[0]


# --- Runs, and no run ----------------------------------------------------------------------


def test_each_app_has_its_own_values_and_keeps_them(make, capsys):
    app, _ = make(
        APP
        + "@command\ndef add(tags: Setting[list[str]]):\n    tags.value.append('x')\n    return str(tags.value)"
    )
    assert app.run("show", "--description", "one") == 0
    assert app.run("show") == 0
    with pytest.raises(TooLate, match="--description can't set it now"):
        app.run("show", "--description", "two")
    other = again(app)
    assert other.run("show") == 0
    assert other.run("add") == again(app).run("add") == 0
    assert capsys.readouterr().out == "one\none\nnothing yet\n['x']\n['x']\n"


def test_two_apps_in_one_process(make, capsys):
    one, _ = make(APP)
    two, _ = make(
        "setting('other', str, default='two')\n@command\ndef show(other: Setting[str]): return other",
        "other",
    )
    assert two.container.names(Setting) == ["other"]
    assert one.run("show", "--description", "a") == two.run("show", "--other", "b") == 0
    with pytest.raises(Invalid, match="--description"):
        two.run("show", "--description", "a")
    assert capsys.readouterr().out == "a\nb\n"


def test_a_key_that_was_read_before_the_run(make, capsys, file):
    app, _ = make(APP)
    assert asyncio.run(value(app, "description")) == "nothing yet"
    with pytest.raises(TooLate, match="'description' was read before the line"):
        app.run("show", "--description", "x")
    with pytest.raises(TooLate, match="the config file was read before"):
        app.run("show", "--config-file", str(file))
    assert again(app).run("show", "--description", "x") == 0
    assert capsys.readouterr().out == "x\n"


async def test_code_wins_over_the_flag(make):
    app, _ = make(APP)
    app.container.provide(Annotated[Setting, Label("description")], "code")
    app.container.values[Arguments] = line = Arguments(["--description", "flag"])
    app.container.meanings.settings.take(line)
    assert line.left == []
    assert await value(app, "description") == "code"


def test_a_module_that_is_loaded_while_the_line_is_open(make, written, capsys):
    """What a command that takes a word loads has its flags for the next one."""
    written.write(
        "plug",
        HEAD
        + RABBIT
        + "@command('cloud url')\ndef url(connection: Connection): return connection.url\n",
    )
    app, _ = make(
        PAGE
        + """
from kubed.core import Arguments
@command
async def cloud(container: Container, modules: Modules, args: Arguments):
    import plug
    modules.load(plug.Plug)
    return await (await container.get(Command, f"cloud {args.word()}"))()
"""
    )
    assert app.run("cloud", "url", "--rabbitmq-url", "x") == 0
    assert capsys.readouterr().out == "x\n"


def test_a_modules_command_has_its_keys(make, capsys):
    url = "@command\ndef url(connection: Connection): return connection.url\n"
    app, _ = make(PAGE, plug=RABBIT + url)
    assert app.run("url", "--rabbitmq-url", "x") == 0
    assert capsys.readouterr().out == "x\n"


def test_a_hook_loads_a_module_too_late_for_its_flags(make, written):
    written.write("plug", HEAD + RABBIT)
    app, _ = make(
        PAGE
        + "@before()\ndef more(modules: Modules):\n    import plug\n    modules.load(plug.Plug)\n"
        + "@command\ndef idle(): ..."
    )
    with pytest.raises(Invalid, match="--rabbitmq-url"):
        app.run("idle", "--rabbitmq-url", "x")
    assert app.run("idle") == 0
    assert app.run("idle", "--rabbitmq-url", "x") == 0


async def test_threads_and_tasks_read_it_once(make, monkeypatch):
    app, _ = make(APP)
    from kubed.config import Key

    monkeypatch.setenv("DESCRIPTION", "x")
    reads, read = [], Key.merged
    monkeypatch.setattr(
        Key, "merged", lambda self, *a, **k: reads.append(self) or read(self, *a, **k)
    )

    def ask(description: Setting[str]): return description  # fmt: skip

    ask.__annotations__["description"] = Setting[str]
    found: list[str] = []
    asks = [
        threading.Thread(target=lambda: found.append(app.container.build_now(ask)))
        for _ in range(8)
    ]
    for each in asks:
        each.start()
    for each in asks:
        each.join()
    assert found == ["x"] * 8
    await asyncio.gather(*(value(app, "description") for _ in range(8)))
    assert len(reads) == 1


async def test_a_reload_declares_it_again(make):
    app, module = make(APP)
    assert await value(app, "description") == "nothing yet"
    importlib.reload(module)
    assert await value(app, "description") == "nothing yet"
    assert (await app.container.get(module.Page)).description == "nothing yet"


# --- What it costs -----------------------------------------------------------------------


def test_pydantic_is_loaded_when_a_text_is_read_and_not_before():
    code = (
        "import sys, kubed.core.app\n"
        "from kubed.core import App, command, setting\n"
        "@command\ndef idle(): ...\n"
        "assert App('a', autoload=False).run('idle') == 0\n"
        "setting('a', str, default='')\n"
        "assert App('a', autoload=False).config.a == ''\n"
        "assert not {'pydantic', 'yaml'} & set(sys.modules)\n"
        "assert App('a', args=['--a', 'x'], autoload=False).config.a == 'x'\n"
        "assert 'pydantic' in sys.modules\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
