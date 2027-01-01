"""An input that is marked in the place of its default, as FastAPI and Typer have it."""

from __future__ import annotations

import pytest

from kubed.core import App
from kubed.core.errors import Invalid

SOURCE = """
from __future__ import annotations
from typing import Annotated
from kubed.core import Command, Field, Label, command, service

class Db: ...

@command
async def add(
    db: Db,
    number: int = Field(arg="number", doc="How many."),
    loud: bool = Field(False, arg="--loud"),
    who: str | None = Field(None, env="ADD_WHO"),
    other: int = 5,
) -> str:
    return f"{type(db).__name__} {number!r} {loud!r} {who!r} {other!r}"

@service
class Invoices:
    @command("submitted")
    async def submit(self, number: int = Field(3, arg="number")) -> str:
        return f"invoice {number!r}"

@command
async def calls(submitted: Annotated[Command, Label("submitted")]) -> str:
    return f"{await submitted()}, {await submitted(number=9)}"
"""


@pytest.fixture
def shop(written, monkeypatch):
    monkeypatch.delenv("ADD_WHO", raising=False)
    written.load("shop.main", SOURCE)
    return App("shop", file="shop.main", autoload=False)


@pytest.mark.parametrize(
    ("words", "said"),
    [
        (["add", "7"], "Db 7 False None 5"),
        (["add", "7", "--loud"], "Db 7 True None 5"),
        (["submitted"], "invoice 3"),
        (["submitted", "4"], "invoice 4"),
        (["calls"], "invoice 3, invoice 9"),
    ],
)
def test_it_is_as_when_it_is_marked_by_its_type(shop, capsys, words, said):
    assert shop.run(*words) == 0
    assert capsys.readouterr().out == said + "\n"


def test_its_env_var_and_what_is_missing(shop, capsys, monkeypatch):
    monkeypatch.setenv("ADD_WHO", "ann")
    shop.run("add", "1")
    assert "'ann'" in capsys.readouterr().out
    with pytest.raises(Invalid, match="add needs NUMBER"):
        shop.run("add")


def test_the_help_has_it(shop, capsys):
    shop.run("add", "--help")
    said = capsys.readouterr().out
    assert said.startswith("usage: shop add NUMBER [flags]\n")  # WHO can't be typed
    assert "How many." in said and "[env ADD_WHO]" in said
