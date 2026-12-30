"""``Implementations`` and ``mcp.add_group``, through a real FastMCP Client."""

from __future__ import annotations

import sys

import pytest
from entrypoint_dists import dist, fake_modules, installed  # noqa: F401
from fastmcp import Client

from kubed.mcp import Inject, QuickMCP
from kubed.mcp.entrypoints import Group, Implementations

pytestmark = pytest.mark.unit

GROUP = "backends.demo.kubed.io"


@pytest.fixture(autouse=True)
def _forget(fake_modules):  # noqa: F811
    yield


class Backend:
    kind = ""


def _imported(prefix):
    return [m for m in sys.modules if m.startswith(prefix)]


# --- Implementations and mcp.add_group -------------------------------------------------

BUILT: list[object] = []


class Store:
    pass


class Counter:
    pass


class Keyed(Backend):
    kind = "keyed"

    def __init__(self, store: Store) -> None:
        self.store = store
        BUILT.append(self)


class Plain(Backend):
    kind = "plain"


_KEYED_INIT = Keyed.__init__


class Service:
    def __init__(self, backends: Implementations[Backend]) -> None:
        self.backends = backends


@pytest.fixture
def served():
    BUILT.clear()

    def make(lifetime="singleton"):
        mcp = QuickMCP("t", environ={})
        mcp.singleton(Store)
        group = Group(GROUP, base=Backend, name_attr="kind", lifetime=lifetime)
        group.add("keyed", Keyed)
        group.add("plain", Plain)
        mcp.add_group(group)
        return mcp, group

    return make


async def test_a_tool_takes_implementations_and_loads_by_name(served):  # ENT-9, ENT-10
    mcp, _ = served()

    @mcp.tool
    async def run(kind: str, backends: Inject[Implementations[Backend]]) -> str:
        return type(await backends.load(kind)).__name__

    async with Client(mcp.server) as client:
        assert (await client.call_tool("run", {"kind": "keyed"})).data == "Keyed"
        assert (await client.call_tool("run", {"kind": "plain"})).data == "Plain"


async def test_an_implementation_is_built_by_annotation_with_nothing_wrapped(
    served,
):  # ENT-1
    mcp, _ = served()
    store = await mcp.resolve(Store)

    @mcp.tool
    async def run(backends: Inject[Implementations[Backend]]) -> bool:
        built = await backends.load("keyed")
        return built.store is store and Keyed.__init__ is _KEYED_INIT

    async with Client(mcp.server) as client:
        assert (await client.call_tool("run", {})).data is True


async def test_a_singleton_group_builds_once_and_keeps_it(served):  # ENT-10
    mcp, _ = served()

    @mcp.tool
    async def run(backends: Inject[Implementations[Backend]]) -> bool:
        return await backends.load("keyed") is await backends.load("keyed")

    async with Client(mcp.server) as client:
        assert (await client.call_tool("run", {})).data is True
        assert (await client.call_tool("run", {})).data is True
    assert len(BUILT) == 1


async def test_a_transient_group_builds_once_per_call(served):  # DI-8
    mcp, _ = served("transient")

    @mcp.tool
    async def run(backends: Inject[Implementations[Backend]]) -> bool:
        return await backends.load("keyed") is await backends.load("keyed")

    async with Client(mcp.server) as client:
        assert (await client.call_tool("run", {})).data is True
        assert len(BUILT) == 1
        assert (await client.call_tool("run", {})).data is True
        assert len(BUILT) == 2


async def test_load_answers_only_the_groups_names(served):  # ENT-10, ENT-5
    mcp, _ = served()
    mcp.singleton(Counter)

    @mcp.tool
    async def run(backends: Inject[Implementations[Backend]]) -> str:
        try:
            await backends.load("Counter")
        except LookupError as error:
            return str(error)
        return "loaded"

    async with Client(mcp.server) as client:
        said = (await client.call_tool("run", {})).data
    assert "'Counter'" in said and "keyed, plain" in said


async def test_names_are_the_groups_names(served):
    mcp, group = served()
    backends = await mcp.resolve(Implementations[Backend])
    assert backends.names == group.names == ("keyed", "plain")


async def test_a_singleton_cannot_take_a_transient_groups_implementations(
    served,
):  # ENT-10, DI-9
    mcp, _ = served("transient")
    mcp.singleton(Service)
    with pytest.raises(
        TypeError,
        match=r"Service is a singleton and cannot depend on .*Implementations.*transient",
    ):
        await mcp.resolve(Service)


async def test_override_replaces_one_implementation(served):  # ENT-8
    mcp, _ = served()
    fake = Keyed(Store())
    mcp.override(Keyed, fake)
    backends = await mcp.resolve(Implementations[Backend])
    assert await backends.load("keyed") is fake
    assert isinstance(await backends.load("plain"), Plain)


async def test_an_explicit_recipe_for_the_class_wins(served):  # ENT-10
    mcp, _ = served()
    mine = Keyed(Store())
    mcp.singleton(Keyed, lambda: mine)
    backends = await mcp.resolve(Implementations[Backend])
    assert await backends.load("keyed") is mine


def test_add_group_without_a_base_is_a_type_error():  # ENT-9
    with pytest.raises(TypeError, match="base"):
        QuickMCP("t", environ={}).add_group(Group(GROUP))


def test_add_group_twice_for_one_base_is_a_value_error():  # ENT-9
    mcp = QuickMCP("t", environ={})
    mcp.add_group(Group(GROUP, base=Backend))
    with pytest.raises(ValueError, match=rf"{GROUP}.*other\.kubed\.io"):
        mcp.add_group(Group("other.kubed.io", base=Backend))


def test_add_group_after_serving_starts_is_a_runtime_error():  # ENT-9
    mcp = QuickMCP("t", environ={})
    mcp.server.http_app()
    with pytest.raises(RuntimeError, match="serving"):
        mcp.add_group(Group(GROUP, base=Backend))


async def test_mcp_resolve_of_implementations_is_a_singleton_outside_a_call(
    served,
):  # DI-18
    mcp, _ = served()
    assert isinstance(
        await (await mcp.resolve(Implementations[Backend])).load("plain"), Plain
    )


class Sess:
    pass


class NeedsSess(Backend):
    kind = "needs"

    def __init__(self, sess: Sess) -> None:
        self.sess = sess


async def test_a_load_time_lifetime_clash_names_the_group(served):  # ENT-10, DI-9
    mcp, group = served()
    mcp.transient(Sess)
    group.add("needs", NeedsSess)
    backends = await mcp.resolve(Implementations[Backend])
    with pytest.raises(
        TypeError, match=rf"{GROUP} is a singleton group.*NeedsSess.*Sess"
    ):
        await backends.load("needs")


_MODULE = """
from test_entrypoints import Backend, Store


class Echo(Backend):
    kind = "echo"

    def __init__(self, store: Store) -> None:
        self.store = store
"""


async def test_an_installed_entry_point_loads_through_implementations(
    tmp_path, monkeypatch
):  # ENT-9, ENT-10
    prefix = dist(tmp_path, "demo-x", GROUP, {"echo": "@echo:Echo"}, echo=_MODULE)
    installed(monkeypatch, tmp_path)
    mcp = QuickMCP("t", environ={})
    mcp.singleton(Store)
    mcp.add_group(Group(GROUP, base=Backend, name_attr="kind"))

    @mcp.tool
    async def run(backends: Inject[Implementations[Backend]]) -> str:
        built = await backends.load("echo")
        return f"{type(built).__name__} {isinstance(built.store, Store)}"

    async with Client(mcp.server) as client:
        assert (await client.call_tool("run", {})).data == "Echo True"
    assert _imported(prefix)


async def test_add_group_resolve_and_names_import_nothing(tmp_path, monkeypatch):
    prefix = dist(tmp_path, "demo-x", GROUP, {"echo": "@echo:Echo"}, echo=_MODULE)
    installed(monkeypatch, tmp_path)
    mcp = QuickMCP("t", environ={})
    mcp.singleton(Store)
    mcp.add_group(Group(GROUP, base=Backend, name_attr="kind"))
    backends = await mcp.resolve(Implementations[Backend])
    assert backends.names == ("echo",)
    assert not _imported(prefix)
    await backends.load("echo")
    assert _imported(prefix)
