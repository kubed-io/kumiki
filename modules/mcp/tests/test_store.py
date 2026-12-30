"""The store's engine, built by a ``QuickMCP``'s container."""

from __future__ import annotations

import sys
from typing import ClassVar

import pytest

from kubed.mcp import Inject
from kubed.mcp.store import STORES, Store

pytestmark = pytest.mark.unit


# --- a broken sibling, and an engine the container builds (ENT-1, ENT-4, ENT-5) ---


def _engines_dist(tmp_path, monkeypatch, engine_src):
    from entrypoint_dists import dist, installed

    from kubed.core import Group
    from kubed.store import engines as module

    prefix = dist(
        tmp_path,
        "kubed-memcache",
        "stores.mcp.kubed.io",
        {"memcache": "@eng:CacheEngine"},
        eng=engine_src,
    )
    dist(
        tmp_path,
        "kubed-bad",
        "stores.mcp.kubed.io",
        {"broken": "@b:Broken"},
        b="raise RuntimeError('boom')\n",
    )
    installed(monkeypatch, tmp_path)
    group = Group("stores.mcp.kubed.io", base=module.Engine, required=True)
    monkeypatch.setattr(module, "STORES", group)
    return prefix


async def test_an_engine_is_built_by_the_container(tmp_path, monkeypatch):  # ENT-1
    from fastmcp import Client

    from kubed.mcp import QuickMCP

    class Tag:
        seen: ClassVar[list] = []

    prefix = _engines_dist(
        tmp_path,
        monkeypatch,
        """
        from kubed.mcp.store import MemoryEngine

        class CacheEngine(MemoryEngine):
            def __init__(self, tag: 'Tag'):
                tag.seen.append(self)
        """,
    )
    try:
        import importlib

        importlib.import_module(f"{prefix}eng").Tag = Tag
        mcp = QuickMCP("t", config={"store": {"engine": "memcache"}})
        mcp.singleton(Tag, instance=Tag())

        @mcp.tool
        async def put(store: Inject[Store]) -> int:
            await store.put("k", 1)
            return await store.get("k")

        async with Client(mcp.server) as client:
            assert (await client.call_tool("put", {})).data == 1
        assert len(Tag.seen) == 1
    finally:
        for name in [n for n in sys.modules if n.startswith(prefix)]:
            del sys.modules[name]


async def test_an_engine_that_cannot_be_built_names_the_group_and_distribution(
    tmp_path, monkeypatch
):

    from kubed.mcp import QuickMCP

    prefix = _engines_dist(
        tmp_path,
        monkeypatch,
        """
        from kubed.mcp.store import MemoryEngine

        class CacheEngine(MemoryEngine):
            def __init__(self, needs):
                pass
        """,
    )
    try:
        mcp = QuickMCP("t", config={"store": {"engine": "memcache"}})
        with pytest.raises(TypeError) as caught:
            await mcp._container.resolve(Store)
        text = str(caught.value)
        assert STORES.name in text and "kubed-memcache" in text
        assert "'needs'" in text
    finally:
        for name in [n for n in sys.modules if n.startswith(prefix)]:
            del sys.modules[name]
