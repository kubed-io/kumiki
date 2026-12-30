"""The server serves the skills of the repository's plugin."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from kubed.devtools.app import build
from kubed.mcp import load_config

SKILLS = Path(__file__).parents[3] / "plugin" / "skills"


async def served(skill: Path) -> str:
    """The text the server gives for ``skill``, which it must also list."""
    uri = f"skill://kumiki/{skill.relative_to(SKILLS).as_posix()}"
    mcp = build(load_config(config={}))
    async with Client(mcp.server) as client:
        assert uri in {str(each.uri) for each in await client.list_resources()}
        [content] = await client.read_resource(uri)
    return content.text


async def test_the_quickmcp_skill_is_listed_and_read():
    skill = SKILLS / "quickmcp" / "SKILL.md"
    assert await served(skill) == skill.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "skill", sorted(SKILLS.rglob("SKILL.md")), ids=lambda path: path.parent.name
)
async def test_every_skill_in_the_plugin_is_served(skill):
    assert await served(skill)
