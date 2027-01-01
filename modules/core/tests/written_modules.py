"""Modules that a test writes, installs and imports, and that are gone when it ends."""

from __future__ import annotations

import importlib
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from kubed.core.registry import changes, hooks, plugin, registry


class Written:
    """Writes modules into a folder that is on ``sys.path`` for this test alone."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, name: str, source: str) -> None:
        """``name`` may be dotted: each package above it is made."""
        *packages, last = name.split(".")
        folder = self.root
        for package in packages:
            folder = folder / package
            folder.mkdir(exist_ok=True)
            (folder / "__init__.py").touch()
        (folder / f"{last}.py").write_text(textwrap.dedent(source))
        importlib.invalidate_caches()

    def load(self, name: str, source: str) -> ModuleType:
        self.write(name, source)
        return importlib.import_module(name)


@pytest.fixture
def written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Written]:
    """The modules go, and what they registered goes with the copy it was put in. So
    does the logging of an app that ran."""
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))
    monkeypatch.setattr(changes, "CHANGES", list(changes.CHANGES))
    monkeypatch.setattr(registry, "APPS", set(registry.APPS))
    monkeypatch.setattr(plugin, "PLUGINS", list(plugin.PLUGINS))
    monkeypatch.setattr(hooks, "HOOKS", list(hooks.HOOKS))
    monkeypatch.setattr(registry, "TRAITED", list(registry.TRAITED))
    monkeypatch.setattr(registry, "MARKED", list(registry.MARKED))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    before = set(sys.modules)
    yield Written(tmp_path)
    if (setup := sys.modules.get("kubed.core.logs.setup")) is not None:
        setup.LOGS.undo()
    for name in set(sys.modules) - before:
        module = sys.modules[name]  # a namespace has a path, and no file
        where = getattr(module, "__file__", None) or getattr(module, "__path__", "")
        if str(tmp_path) in str(where):
            del sys.modules[name]
    importlib.invalidate_caches()
