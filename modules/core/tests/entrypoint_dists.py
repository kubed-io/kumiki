"""Fake installed distributions for entry-point tests.

A fake distribution is a real ``.dist-info`` directory in a test's ``tmp_path``, put on
``sys.path`` for that test only, so ``importlib.metadata`` reads it as it reads any install and
the real installed metadata is never touched.
"""

from __future__ import annotations

import importlib
import re
import sys
import textwrap
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

_FAKE = re.compile(r"^m[0-9a-f]{8}_")


def dist(
    root: Path, name: str, group: str, points: dict[str, str], **files: str
) -> str:
    """Writes ``<name>-1.0.dist-info`` and the files it names into ``root``.

    ``points`` maps an entry's name to ``"file:attr"``, where a leading ``@`` in the file
    stands for this call's prefix; ``files`` maps a file's name to its source. Returns that
    prefix, which makes each file's name unique to this call.
    """
    tag = uuid.uuid4().hex[:8]
    info = root / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(exist_ok=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n"
    )
    lines = [f"[{group}]"] + [
        f"{k} = {v.replace('@', f'm{tag}_')}" for k, v in points.items()
    ]
    existing = info / "entry_points.txt"
    prior = existing.read_text() if existing.exists() else ""
    existing.write_text(prior + "\n".join(lines) + "\n")
    for file, source in files.items():
        (root / f"m{tag}_{file}.py").write_text(textwrap.dedent(source))
    return f"m{tag}_"


def installed(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Puts ``root`` on sys.path, as a pip install would; the monkeypatch takes it off."""
    monkeypatch.syspath_prepend(str(root))
    importlib.invalidate_caches()


@pytest.fixture
def fake_files() -> Iterator[None]:
    """Forgets every fake file a test imported, so none leaks into the next."""
    yield
    for name in [n for n in sys.modules if _FAKE.match(n)]:
        del sys.modules[name]
    importlib.invalidate_caches()
