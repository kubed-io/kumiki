"""``@command("serve", "up")``: one command with more than one name."""

from __future__ import annotations

import pytest

from kubed.core import App

MODULE = """
from kubed.core import KubedModule, command
SEEN = []

class ServerModule(KubedModule):
    @command("serve", "up")
    async def hold_it_open(self):
        '''Serves.'''
        SEEN.append("serves")
"""

SOURCE = """
from server_of import SEEN
from kubed.core import Command, CommandEnded, after, before, command, move, remove

@before("up")
def first(): SEEN.append("before up")

@after("serve")
def then(ended: CommandEnded): SEEN.append(f"after serve, as {ended.command}")

@command("one", "two")
def both(): SEEN.append("both")

@after(both)
def by_function(): SEEN.append("after both")

@command
def other(): SEEN.append("other")
"""


@pytest.fixture
def shop(written):
    def made(more=""):
        module = written.load("server_of", MODULE)
        written.load("shop.main", SOURCE + more)
        app = App("shop", file="shop.main", autoload=False, args=[])
        app.load(module.ServerModule)
        return app, module.SEEN

    return made


@pytest.mark.parametrize("name", ["serve", "up"])
def test_a_hook_on_one_name_is_for_each(shop, name):
    app, seen = shop()
    app.run(name)
    assert seen == ["before up", "serves", f"after serve, as {name}"]


def test_by_the_function_and_not_for_another_command(shop):
    app, seen = shop()
    for each in ("one", "two", "other"):
        app.run(each)
    assert seen == ["both", "after both"] * 2 + ["other"]


def test_a_name_that_the_app_gives_another_command_is_no_alias_any_more(shop):
    """A hook on ``serve`` is for what is called so, and ``up`` is another one then."""
    own = '@command("serve")\ndef own(): SEEN.append("own")\n'
    app, seen = shop(own)
    app.run("serve")
    assert seen == ["own", "after serve, as serve"]
    seen.clear()
    app.run("up")
    assert seen == ["before up", "serves"]


def test_one_that_is_removed_or_moved_leaves_the_other(shop):
    app, seen = shop('remove(Command, "serve")')
    app.run("up")
    assert seen[:2] == ["before up", "serves"]


def test_one_that_is_moved_is_still_one_of_its_names(shop):
    app, seen = shop('move(Command, "serve", "open")')
    for each in ("open", "up"):
        app.run(each)
        assert seen == ["before up", "serves", f"after serve, as {each}"]
        seen.clear()


def test_the_help_has_them_in_one_line(shop, capsys):
    app, _ = shop()
    app.run("--help")
    lines = [" ".join(each.split()) for each in capsys.readouterr().out.splitlines()]
    assert "serve, up Serves" in lines and "one, two" in lines


@pytest.mark.parametrize("name", ["open_the_doors", "open-the-doors"])
def test_a_hook_goes_by_the_functions_name_too(shop, name):
    app, seen = shop(f"""
@command
def open_the_doors(): SEEN.append("open")
@after({name!r})
def last(): SEEN.append("last")
move(Command, "serve", "by_hand")       # an underscore that somebody wrote stays
@before("by_hand")
def early(): SEEN.append("early")
@before("no_such")
def never(): SEEN.append("never")
""")
    app.run("open-the-doors")
    assert seen == ["open", "last"]
    seen.clear()
    app.run("by_hand")
    assert seen == ["before up", "early", "serves", "after serve, as by_hand"]
