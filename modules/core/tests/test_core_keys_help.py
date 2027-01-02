# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys
"""``--help`` lists the keys' flags for every command, and reads none of them."""

from __future__ import annotations

import textwrap

import pytest
from entrypoint_dists import dist
from test_core_keys import HEAD, PAGE, RABBIT, make, nothing_set

from kubed.core import ConfigService, Invalid
from kubed.core.errors import Missing
from kubed.core.registry.inputs import without_values

pytestmark = pytest.mark.unit

APP = (
    "from pydantic import SecretStr\n"
    + PAGE
    + """
setting("token", SecretStr, default="s3cret", doc="Who it is.")
setting("needed", int)
setting("retries", int, default=0)
setting("debug", bool, default=True)
setting("broker", str, default="amqp://guest:s3cret@example.com", env="AT")
class Tenant:
    def __init__(self, name: Annotated[str, Field(arg="--tenant")] = "main"): ...
@command
def idle(): SEEN.append("ran")
@hook("command:*:before")
def told(needed: Setting[int]): SEEN.append("hook")
@commands
class Service:
    '''Services.'''
    def __init__(self, tenant: Tenant): ...
    @command
    def find(self, name: Annotated[str, Field(arg="name")],
             description: Annotated[str, Field(arg="--description", doc="Its own.")] = "x"):
        '''Finds one.'''
"""
)
GLOBAL = """\
global flags:
  --description TEXT  What it is. [env DESCRIPTION, default nothing yet]
  --token SECRET      Who it is. [env TOKEN]
  --needed NUMBER     [env NEEDED]
  --retries NUMBER    [env RETRIES, default 0]
  --no-debug          [env DEBUG]
  --broker TEXT       [env AT, default amqp://***@example.com]
  --config-file TEXT  The config file [env ACME_CONFIG_FILE or CONFIG_FILE]
"""


@pytest.fixture
def helped(make, capsys, monkeypatch):
    from kubed.config import Key

    def read(*_, **__):
        raise AssertionError("a key was read")

    monkeypatch.setattr(Key, "read", read)
    app, module = make(APP)

    def run(line: str) -> str:
        assert app.run(*line.split()) == 0
        # Who says what the flags are is there, and nothing that they are for.
        assert module.SEEN == [] and {*app.container.built} <= {ConfigService}
        return capsys.readouterr().out

    return run


@pytest.mark.parametrize("line", ["--help", "idle --help", "service --help"])
def test_they_come_last_for_every_command_and_for_the_app(helped, line):
    said = helped(line)
    assert said.endswith("\n\n" + GLOBAL)
    assert said.splitlines()[0].endswith("[flags]")


def test_a_flag_that_the_command_has_too_is_said_once(helped):
    assert helped("service find --help") == textwrap.dedent("""\
        usage: acme service find NAME [flags]

        Finds one.

        arguments:
          NAME  [required]

        flags:
          --description TEXT  Its own. [default x]

        shared flags:
          --tenant TEXT  [default main]

        """) + GLOBAL.replace(GLOBAL.splitlines(True)[1], "")


@pytest.mark.parametrize(
    "line",
    [
        "--description idle service find --help",
        "--help --token idle service find",
        "service --needed x --no-debug find --help",
        "--debug service --tenant t --retries=3 find --config-file nowhere --help",
    ],
)
def test_they_may_stand_before_and_between_the_words(helped, line):
    assert helped(line).startswith("usage: acme service find NAME [flags]\n")


def test_without_a_key_there_are_no_global_flags(make, capsys):
    app, _ = make("@command\ndef idle(): ...\n")
    assert app.run("idle", "--help") == 0
    assert capsys.readouterr().out == "usage: acme idle\n"


def test_the_keys_of_modules(make, capsys):
    tools = (
        "class Plug(KubedModule): ...\nsetting('late', str, default='')\n"
        "@command\ndef url(late: Setting[str]): ...\n"
    )
    move = "move(Setting, 'rabbitmq', 'broker')\n"
    app, _ = make(PAGE + move, plug=RABBIT, tools=tools)
    assert app.run("url", "--late", "x", "--help") == 0
    said = capsys.readouterr().out
    assert [line.split()[0] for line in said.splitlines() if "  --" in line] == [
        "--broker-url",
        "--broker-size",
        "--late",
        "--description",
        "--config-file",
    ]
    assert "--broker-url TEXT" in said and "--rabbitmq-url" not in said


# --- What is wrong with a line is said without what could be a secret ----------------


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("idle --secert s3cret", "idle doesn't take --secert"),
        ("idle --secert=s3cret", "idle doesn't take --secert"),
        ("idle -ps3cret", "idle doesn't take -p"),
        (
            "idle a b --secert s3cret --other=s3cret",
            "idle doesn't take a b --secert --other",
        ),
        ("idle --secert -- s3cret", "idle doesn't take --secert"),
        ("idle -- a", "idle doesn't take a"),
        ("idle a -53", "idle doesn't take a -53"),
        (
            "service --secert=s3cret find",
            "--secert is for nothing that comes before it",
        ),
    ],
)
def test_a_mistyped_flag_is_named_alone(make, line, said):
    app, _ = make(
        "@command\ndef idle(): ...\n@commands\nclass Service:\n    @command\n    def find(self): ...\n"
    )
    with pytest.raises(Invalid) as failed:
        app.run(*line.split())
    assert str(failed.value) == said


def test_before_the_command_too(make):
    app, _ = make("@command\ndef idle(): ...\n")
    with pytest.raises(Missing, match="no command '--secert': it has") as failed:
        app.run("--secert=s3cret", "idle")
    assert "s3cret" not in str(failed.value)
    assert without_values(["--a b", "-"]) == "--a"
