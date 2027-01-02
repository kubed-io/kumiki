"""``remove(Hook, "command:start:before:connect")``: an app doesn't want a hook that a module brings."""

from __future__ import annotations

import pytest

from kubed.core import App, Hook, Hooks

pytestmark = pytest.mark.unit

MODULE = """
from kubed.core import KubedModule, command, hook
SEEN = []
@hook("command:start:before")
@hook("command:other:before")
def connect(): SEEN.append("connects")
@hook("command:start:after")
def goodbye(): SEEN.append("says goodbye")
def no_hook(): ...
class RabbitModule(KubedModule):
    @hook("command:start:before")
    def warm(self): SEEN.append("warms")
"""
SOURCE = """
import rabbits
from rabbits import RabbitModule, SEEN
from kubed.core import App, Container, Hook, KubedModule, command, hook, remove
@command
def start(): SEEN.append("start")
@command
def other(): SEEN.append("other")
"""


@pytest.fixture
def started(written):
    def made(more: str = "", *modules: str) -> tuple[App, list[str]]:
        module = written.load("rabbits", MODULE)
        main = written.load("feed.main", SOURCE + more)
        app = App("feed", file="feed.main", autoload=False, args=[])
        for each in (module.RabbitModule, *(getattr(main, name) for name in modules)):
            app.load(each)
        return app, module.SEEN

    return made


@pytest.mark.parametrize(
    ("more", "left"),
    [
        ("", ["connects", "warms", "start", "says goodbye"]),
        (
            'remove(Hook, "command:start:before:connect")',
            ["warms", "start", "says goodbye"],
        ),
        (
            'remove(Hook, "command:start:before:warm")',
            ["connects", "start", "says goodbye"],
        ),
        (
            'remove(Hook, "*:connect")\n'
            'remove(Hook, "command:start:after:rabbits.goodbye")',
            ["warms", "start"],
        ),
        ('remove(Hook, "command:start:*")', ["start"]),
    ],
)
def test_that_one_is_not_called_any_more(started, more, left):
    app, seen = started(more)
    app.run("start")
    assert seen == left


def test_only_where_it_is_said(started):
    app, seen = started('remove(Hook, "command:start:before:connect")')
    app.run("other")
    assert seen == ["connects", "other"]


def test_in_a_command_it_is_for_this_app_alone(started):
    app, seen = started("""
@command
def quiet(container: Container):
    container.remove(Hook, "command:start:before:connect")
    container.remove(Hook, "command:start:before:warm")
""")
    app.run("quiet")
    app.run("start")
    assert seen == ["start", "says goodbye"]
    seen.clear()
    again = App("feed", file="feed.main", autoload=False, args=[])
    again.load(next(m for m in app.modules.loaded if m.__name__ == "RabbitModule"))
    again.run("start")
    assert seen == ["connects", "warms", "start", "says goodbye"]


def test_a_module_removes_what_another_brings_and_nothing_of_the_apps(written, started):
    app, seen = started("""
@hook("command:start:before")
def mine(): SEEN.append("mine")
""")
    carrots = written.load(
        "carrots",
        """
from kubed.core import Hook, KubedModule, remove
class CarrotModule(KubedModule):
    def on_load(self):
        self.container.remove(Hook, "command:start:before:connect")
        self.container.remove(Hook, "command:start:before:mine")
remove(Hook, "command:start:after:goodbye")
""",
    )
    app.load(carrots.CarrotModule)
    app.run("start")
    assert seen == ["warms", "mine", "start"]


def test_they_are_listed_and_two_of_one_name_are_told_apart(started):
    more = "@hook('command:start:before')\ndef connect(): SEEN.append('the app connects')\n"
    app, seen = started(more)
    assert sorted(app.container.names(Hook, "command:start:*")) == [
        "command:start:after:goodbye",
        "command:start:before:connect",
        "command:start:before:warm",
    ]
    found = app.container._now(Hooks, (), None).find("command:start:before")
    assert [f"{each.file}.{each.name}" for each in found] == [
        "rabbits.connect",
        "rabbits.warm",
        "feed.main.connect",
    ]
    app.container.remove(Hook, "command:start:before:rabbits.connect")
    app.run("start")
    assert seen == ["warms", "the app connects", "start", "says goodbye"]


def test_at_the_top_of_a_file_the_apps_own_is_not_meant(started):
    app, seen = started("""
@hook("command:start:before")
def connect(): SEEN.append("the app connects")
remove(Hook, "command:start:before:connect")
""")
    app.run("start")
    assert seen == ["warms", "the app connects", "start", "says goodbye"]


@pytest.mark.parametrize(
    ("name", "left"),
    [("", ["connects", "carrots"]), ("carrots.", ["connects"]), ("*", [])],
)
def test_two_modules_with_one_name_are_not_in_each_others_way(
    written, started, name, left
):
    """Both are called, and each can be removed alone."""
    removes = f'remove(Hook, "command:start:before:{name}connect")\n' if name else ""
    app, seen = started(removes)
    other = """
from kubed.core import KubedModule, hook
from rabbits import SEEN
@hook("command:start:before")
def connect(): SEEN.append("carrots")
class CarrotModule(KubedModule): ...
"""
    app.load(written.load("carrots", other).CarrotModule)
    app.run("start")
    assert sorted(seen) == sorted([*left, "warms", "start", "says goodbye"])


def test_what_makes_no_sense_is_an_error(started):
    for line in ("remove(Hook)", "__import__('kubed.core').core.move(Hook, 'a', 'b')"):
        with pytest.raises(TypeError, match=r"name of|where its name"):
            started(line)
