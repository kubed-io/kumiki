"""An app without a module of its own, and one whose module no package lists."""

from __future__ import annotations

import pytest

from kubed.core import App, Command, KubedError

pytestmark = pytest.mark.unit

SERVICES = """
from kubed.core import command, service
class Db: ...
@service
class Flows:
    def __init__(self, db: Db): self.db = db
    @command
    def flows(self): return type(self.db).__name__
"""
TASKS = """
from kubed.core import command, hook
@command
def migrate(): return "migrated"
@hook("command:migrate:before")
def check(): print("checked")
"""
BILLING = """
from kubed.core import KubedModule, command, hook, service
class Billing(KubedModule): ...
@service
class Invoices:
    @command
    def invoices(self): return "paid"
@hook("command:*:before")
def count(): print("counted")
"""


@pytest.fixture
def script(written, monkeypatch):
    """An app in a script, as ``python main.py`` has it, with ``files`` beside it."""
    import sys

    def make(**files: str) -> App:
        for name, source in files.items():
            written.load(name, source)
        main = sys.modules["__main__"]
        monkeypatch.setattr(
            main, "__file__", str(written.root / "main.py"), raising=False
        )
        monkeypatch.setattr(main, "__spec__", None, raising=False)
        return App("plain", file="__main__", autoload=False)

    return make


@pytest.mark.core_alone
def test_what_an_apps_files_register_counts_once_they_are_imported(script, capsys):
    app = script(services=SERVICES, tasks=TASKS)
    assert app.modules.loaded == {}
    for name in ("flows", "migrate"):
        assert app.run(name) == 0
    assert capsys.readouterr().out == "Db\nchecked\nmigrated\n"


def test_so_do_those_of_a_package(written, capsys):
    written.write("acme.services", SERVICES)
    written.write("acme.tasks", TASKS)
    written.write("acme.main", "from . import services, tasks")
    app = App("acme", file="acme.main", autoload=False)
    for name in ("flows", "migrate"):
        assert app.run(name) == 0
    assert capsys.readouterr().out == "Db\nchecked\nmigrated\n"


def test_a_module_that_no_package_lists_counts_once_it_is_loaded(script, capsys):
    app = script(billing=BILLING, tasks=TASKS)
    assert app.modules.installed == []
    assert app.run("migrate") == 0
    with pytest.raises(KubedError, match="no command 'invoices'"):
        app.run("invoices")
    from billing import Billing

    app.load(Billing)
    assert app.run("invoices") == 0
    assert capsys.readouterr().out == "checked\nmigrated\ncounted\npaid\n"


def test_a_command_that_is_imported_after_they_were_listed(script, written):
    app = script(tasks=TASKS)
    assert "flows" not in app.container.names(Command)
    written.load("services", SERVICES)
    assert "flows" in app.container.names(Command)
    app.container.move(Command, "flows", "streams")
    assert "flows" not in app.container.names(Command)
    assert app.run("streams") == 0
