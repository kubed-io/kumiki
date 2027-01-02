"""``remove(Hook, "connect")``: an app doesn't want a hook that a module brings."""

from __future__ import annotations

import pytest

from kubed.core import App, Hook, KubedError

pytestmark = pytest.mark.unit

MODULE = """
from kubed.core import KubedModule, after, before, command
SEEN = []
@before("start", "other")
def connect(): SEEN.append("connects")
@after("start")
def goodbye(): SEEN.append("says goodbye")
def no_hook(): ...
class RabbitModule(KubedModule):
    @before("start")
    def warm(self): SEEN.append("warms")
"""
SOURCE = """
import rabbits
from rabbits import RabbitModule, SEEN
from kubed.core import App, Container, Hook, KubedModule, before, command, remove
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
        ('remove(Hook, "connect")', ["warms", "start", "says goodbye"]),
        ('remove(Hook, "RabbitModule.warm")', ["connects", "start", "says goodbye"]),
        (
            'remove(Hook, "connect")\nremove(Hook, "rabbits.goodbye")',
            ["warms", "start"],
        ),
    ],
)
def test_that_one_is_not_called_any_more(started, more, left):
    app, seen = started(more)
    app.run("start")
    assert seen == left


def test_at_no_command_that_it_was_for(started):
    app, seen = started('remove(Hook, "connect")')
    app.run("other")
    assert seen == ["other"]


def test_in_a_command_it_is_for_this_app_alone(started):
    app, seen = started("""
@command
def quiet(container: Container):
    container.remove(Hook, "connect")
    container.remove(Hook, "warm")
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
@before("start")
def mine(): SEEN.append("mine")
""")
    carrots = written.load(
        "carrots",
        """
from kubed.core import Hook, KubedModule, remove
class CarrotModule(KubedModule):
    def on_load(self):
        self.container.remove(Hook, "connect")
        self.container.remove(Hook, "mine")
remove(Hook, "goodbye")
""",
    )
    app.load(carrots.CarrotModule)
    app.run("start")
    assert seen == ["warms", "mine", "start"]


def test_they_are_listed_and_two_of_one_name_are_told_apart(started):
    more = "@before('start')\ndef connect(): SEEN.append('the app connects')\n"
    app, seen = started(more)
    names = [each for each in app.container.names(Hook) if "kubed" not in each]
    assert names == [
        "feed.main.connect",
        "rabbits.RabbitModule.warm",
        "rabbits.connect",
        "rabbits.goodbye",
    ]
    app.container.remove(Hook, "rabbits.connect")
    app.run("start")
    assert seen == ["warms", "the app connects", "start", "says goodbye"]


def test_at_the_top_of_a_file_the_apps_own_is_not_meant(started):
    app, seen = started("""
@before("start")
def connect(): SEEN.append("the app connects")
remove(Hook, "connect")
""")
    app.run("start")
    assert seen == ["warms", "the app connects", "start", "says goodbye"]


def test_one_name_in_two_modules_has_to_say_which(written, started):
    app, _ = started("remove(Hook, 'connect')")
    other = """
from kubed.core import KubedModule, before
@before("start")
def connect(): ...
class CarrotModule(KubedModule): ...
"""
    app.load(written.load("carrots", other).CarrotModule)
    with pytest.raises(
        KubedError, match=r"carrots\.connect and rabbits\.connect: say which"
    ):
        app.run("start")


def test_what_makes_no_sense_is_an_error(started):
    for line in ("remove(Hook)", "__import__('kubed.core').core.move(Hook, 'a', 'b')"):
        with pytest.raises(TypeError, match="name of"):
            started(line)
