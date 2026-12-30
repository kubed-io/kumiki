"""``python -m kubed.mcp.pyroscope``, the command that images run."""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import sysconfig
from pathlib import Path

import yaml


def test_the_real_entry_point_in_this_environment(tmp_path: Path) -> None:
    run = [sys.executable, "-m", "kubed.mcp.pyroscope"]
    wrote = subprocess.run(
        [*run, "--write", "fastmcp-slim"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert wrote.returncode == 0, wrote.stderr
    mappings = yaml.safe_load(wrote.stdout)["source_code"]["mappings"]
    assert mappings[0]["source"] == {"local": {"path": "fastmcp"}}
    assert mappings[-1]["source"] == {
        "github": {
            "owner": "python",
            "repo": "cpython",
            "ref": f"v{platform.python_version()}",
            "path": "Lib",
        }
    }
    stdlib = sysconfig.get_paths()["stdlib"].rstrip("/") + "/"
    assert mappings[-1]["path"][0]["prefix"] == stdlib
    checked = subprocess.run(
        [*run, "--check", "fastmcp-slim"],
        input=wrote.stdout,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr

    # A source checkout in the working directory does not stand in for the installed one.
    info = tmp_path / "fastmcp_slim-9.9.9.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: fastmcp-slim\nVersion: 9.9.9\n"
        "Project-URL: Repository, https://github.com/PrefectHQ/fastmcp\n"
    )
    (info / "RECORD").write_text("fastmcp/__init__.py,,\n")
    (tmp_path / "fastmcp").mkdir()
    (tmp_path / "fastmcp" / "__init__.py").write_text("")
    shadowed = subprocess.run(
        [*run, "--write", "fastmcp-slim"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": ""},
    )
    assert shadowed.returncode == 0, shadowed.stderr
    assert shadowed.stdout == wrote.stdout
    assert str(tmp_path) not in shadowed.stdout
