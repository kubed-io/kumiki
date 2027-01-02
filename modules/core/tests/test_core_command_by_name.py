"""``stop: Command``: a command that is needed by the name of the parameter."""

from __future__ import annotations

import pytest

from kubed.core import App
from kubed.core.errors import Missing

SOURCE = """
from __future__ import annotations
from typing import Annotated
from kubed.core import Command, KubedModule, Label, command, hook, service
SEEN = []

@service
class Door:
    def __init__(self): SEEN.append("a door is made")

class DoorModule(KubedModule):
    @command("stop")
    async def close_it(self, door: Door): SEEN.append("stop")

@hook("command:stop:before")
def first(): SEEN.append("before stop")

@command
async def work(): SEEN.append("work")

@hook("command:work:after")
async def on_end(stop: Command): await stop()

@command("end-it")
async def end(): SEEN.append("end-it")

@command
async def by_hand(end_it: Command, other: Annotated[Command, Label("work")]):
    await end_it()
    await other()

@command
async def lost(nope: Command): ...
"""


@pytest.fixture
def shop(written):
    module = written.load("shop.main", SOURCE)
    return App("shop", file="shop.main", autoload=False, args=[]), module


def test_a_hook_runs_it_with_its_own_hooks(shop):
    app, module = shop
    app.load(module.DoorModule)
    assert app.run("work") == 0
    assert module.SEEN == ["work", "before stop", "a door is made", "stop"]


def test_an_underscore_is_a_dash_and_a_label_goes_before(shop):
    app, module = shop
    app.load(module.DoorModule)
    assert app.run("by-hand") == 0
    assert module.SEEN[:2] == ["end-it", "work"]


def test_one_that_no_loaded_module_brings_is_missing(shop):
    app, _ = shop
    with pytest.raises(Missing, match="stop"):
        app.run("work")
    with pytest.raises(Missing, match="'nope'"):
        app.run("lost")
