"""``--help`` explains the command that the words lead to, and runs nothing."""

from __future__ import annotations

import textwrap

import pytest
from entrypoint_dists import dist

from kubed.core import App, KubedError

pytestmark = pytest.mark.unit

MAIN = """
from __future__ import annotations
import enum
from dataclasses import dataclass
from typing import Annotated, Literal
from kubed.config import Field
from kubed.core import (
    App, Arguments, Command, Container, Host, Setting, command, commands, hook,
    remove, traits,
)
remove(Setting, "logging")  # whose flags are in every help
SEEN = []
class Client:
    def __init__(self, host: Annotated[str, Field(arg="--host", env="HOST_OF_IT")] = "example.com"):
        SEEN.append("connected")
@dataclass
class Tenant:
    client: Client
    name: Annotated[str, Field(arg="--tenant", doc="Whose it is")] = "default"
@command
class Ecs:
    '''Everything of ECS. And more of it.

    The whole story.
    '''
    def __init__(self, client: Client, cluster: Annotated[str, Field(arg="--cluster")] = "main"): ...
    async def __call__(self, box: Container, args: Arguments):
        return await (await box.get(Command, f"ecs {args.word()}"))()
@commands("ecs service")
class Service:
    '''Services of a cluster.'''
    def __init__(self, ecs: Ecs, tenant: Tenant): ...
    @command
    def update_image(
        self,
        name: Annotated[str, Field(arg="name", doc="The service")],
        image: Annotated[str, Field(arg="image")] = "latest",
        wait: Annotated[bool, Field(arg="-w --wait", doc="Until it is out")] = False,
    ):
        '''Gives a service another image.'''
        SEEN.append("ran")
    @command
    def list(self): SEEN.append("ran")
@commands("ecs task")
@dataclass
class Task:
    ecs: Ecs
    @command
    def run(self): ...
@hook("command:*:before")
def told(): SEEN.append("hook")
@command
def kinds(
    how: Annotated[Literal["a", "b"], Field(arg="--how")],
    many: Annotated[list[int], Field(arg="--many")] = [],
    on: Annotated[bool, Field(arg="--on")] = True,
    secret: Annotated[str | None, Field(arg="-s --secret")] = None,
    each: Annotated[list[str], Field(arg="each")] = [],
    code_only: int = 3,
): ...
"""


@pytest.fixture
def helped(written, capsys):
    """What a line prints, and the exit code, and that nothing was done for it."""

    def run(line: str, source: str = "", **given):
        module = written.load("acme.main", MAIN + source)
        app = App("cloud", file="acme.main", **given)
        code = app.run(*line.split())
        assert module.SEEN == []
        said = capsys.readouterr()
        return int(code), said.out or said.err

    return run


def test_it_is_about_one_command_and_what_is_on_the_way(helped):
    assert helped("ecs --cluster x service update-image --help") == (
        0,
        textwrap.dedent("""\
        usage: cloud ecs service update-image NAME IMAGE [flags]

        Gives a service another image.

        arguments:
          NAME   The service [required]
          IMAGE  [default latest]

        flags:
          -w, --wait  Until it is out

        shared flags:
          --host TEXT     [env HOST_OF_IT, default example.com]
          --cluster TEXT  [default main]
          --tenant TEXT   Whose it is [default default]
        """),
    )


@pytest.mark.parametrize(
    "line",
    [
        "--help ecs service update-image",
        "ecs --help service update-image",
        "ecs service --tenant t update-image --help",
        "ecs service update-image web --wait --help",
        "ecs service update-image web v2 more --help",
    ],
)
def test_it_may_stand_anywhere(helped, line):
    code, said = helped(line)
    assert code == 0
    assert said.startswith("usage: cloud ecs service update-image NAME IMAGE [flags]\n")


def test_short_of_a_command_it_lists_the_next_words_alone(helped):
    _, said = helped("--help")
    assert said.split("\n\n")[1].split("\n")[0] == "commands:"
    assert "  ecs       Everything of ECS\n" in said
    assert "  kinds\n" in said
    assert "service" not in said
    _, said = helped("ecs --help")
    assert "The whole story." in said
    assert "  service  Services of a cluster\n  task\n" in said
    assert "update-image" not in said
    _, said = helped("ecs service --help")
    assert "Services of a cluster.\n" in said
    assert "  update-image  Gives a service another image\n  list\n" in said


def test_a_word_that_leads_nowhere_is_said_with_what_there_is(helped):
    code, said = helped("ecs servce --help")
    assert code == 2
    assert said.startswith("cloud: there is no 'servce' here\n\nusage: cloud ecs ")
    assert "  service  " in said


def test_each_kind_of_input(helped):
    _, said = helped("kinds --help")
    assert "usage: cloud kinds EACH... [flags]" in said
    assert "  --how a|b          [required]\n" in said
    assert "  --many NUMBER...\n" in said
    assert "  --no-on\n" in said
    assert "  -s, --secret TEXT\n" in said
    assert "code" not in said  # nobody can type that one


def test_one_letter_is_enough(helped):
    assert helped("-h") == helped("--help")
    assert helped("ecs service update-image -h") == helped(
        "ecs service update-image --help"
    )


def test_one_letter_is_no_commands_own(helped):
    source = "@command\ndef other(host: Annotated[str, Field(arg='-h --host')]): ..."
    with pytest.raises(KubedError, match="host has arg='-h --host', and -h is the app"):
        helped("other", source)


def test_a_default_of_several_is_written_as_json(helped):
    source = """
from kubed.core import setting
setting("days", default=frozenset({"tue", "mon"}))
setting("ports", default=[80, 443])
"""
    _, said = helped("--help", source)
    assert '--days TEXT...      [env DAYS, default ["mon", "tue"]]' in said
    assert "--ports TEXT...     [env PORTS, default [80, 443]]" in said


def test_after_two_dashes_it_is_a_value(helped, written):
    module = written.load(
        "shop.main",
        MAIN
        + "@command\ndef say(what: Annotated[str, Field(arg='what')]): print(what)",
    )
    assert App("shop", file="shop.main").run("say", "--", "--help") == 0
    assert module.SEEN == ["hook"]


def test_the_commands_of_a_module_are_listed_like_the_apps(helped, written, tmp_path):
    written.write(
        "plug",
        "from kubed.core import KubedModule, command\nclass Plug(KubedModule): ...\n"
        "@command('far go')\ndef go():\n    '''Goes.'''\n"
        "@command\ndef stay():\n    '''Stays.'''",
    )
    dist(tmp_path, "plug", "modules.kubed.io", {"plug": "plug:Plug"})
    _, said = helped("--help")
    assert "  far\n" in said
    assert "  stay      Stays\n" in said
    _, said = helped("far go --help")
    assert said == "usage: cloud far go\n\nGoes.\n"


def test_a_trait_and_a_class_that_dataclass_describes(helped):
    _, said = helped(
        "thing get --help",
        """
class Readable:
    def __init__(self, of: Host[object], by: Annotated[str, Field(arg="--by")] = "me"): ...
    @command
    def get(self, name: Annotated[str, Field(arg="name")]): '''Gets one.'''
@commands
@traits(Readable)
@dataclass
class Thing: ...
""",
    )
    assert said == textwrap.dedent("""\
        usage: cloud thing get NAME [flags]

        Gets one.

        arguments:
          NAME  [required]

        shared flags:
          --by TEXT  [default me]
        """)


def test_the_version_is_the_apps_alone(helped):
    assert helped("--version", version="1.2.3") == (0, "cloud 1.2.3\n")


def test_the_version_that_its_package_says(helped, written):
    written.write("acme.other", "")
    (written.root / "acme" / "__init__.py").write_text("__version__ = '4.5'")
    assert helped("--version") == (0, "cloud 4.5\n")


def test_a_version_that_nobody_says(helped):
    with pytest.raises(KubedError, match="nothing says the version of cloud"):
        helped("--version")


def test_a_flag_of_a_command_called_version_is_its_own(written, capsys):
    source = "@command\ndef roll(to: Annotated[str, Field(arg='--version')]): print(to)"
    written.load("acme.main", MAIN + source)
    App("cloud", file="acme.main").run("roll", "--version", "3")
    assert capsys.readouterr().out == "3\n"
