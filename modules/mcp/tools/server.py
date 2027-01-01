"""The tools, resources and prompts of a container, in a server of FastMCP."""

from __future__ import annotations

import functools
import inspect
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from fastmcp.apps.config import app_config_to_meta_dict
from fastmcp.prompts.function_prompt import FunctionPrompt, PromptMeta
from fastmcp.server.context import Context
from fastmcp.server.dependencies import (
    get_dependency_parameters,
    without_injected_parameters,
)
from fastmcp.server.sessions import UserSession
from fastmcp.tools.function_tool import FunctionTool, ToolMeta
from fastmcp.utilities.async_utils import call_sync_fn_in_threadpool
from fastmcp.utilities.mime import resolve_ui_mime_type
from fastmcp.utilities.types import find_kwarg_by_type
from pydantic.fields import FieldInfo

from kubed.core import hold, place_of
from kubed.core.errors import Denied, Miswired
from kubed.core.principal import current, is_known
from kubed.core.registry.access import SIGNED_IN, access_of

from ..problems.edge import Edge
from ..problems.failed import answered
from .kinds import Prompt, Resource, Template, Tool
from .records import McpPrompt, McpResource, McpTool

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from kubed.core import Container

# What writes a call's arguments, a URI that was sent or an answer at DEBUG.
_TALKERS = (
    "fastmcp.server.context.to_client",
    "fastmcp.server.mixins.mcp_operations",
    "fastmcp.server.server",
    "mcp.server.runner",
    "mcp.server.sse",
    "mcp.server.streamable_http",
    "mcp.shared.jsonrpc_dispatcher",
    "sse_starlette.sse",
)


def put_in(container: Container, server: FastMCP, *, checked: bool = False) -> FastMCP:
    """Puts every tool, resource and prompt that counts in ``container`` in ``server``,
    and gives that back. Nothing that one of them needs is built before a client asks.

    From then on each request that the server gets is one call of the container, and an
    error that somebody foresaw reaches the client as its message alone.

    ``checked`` is whether what serves it says who asks each time. Then nothing is done
    for a call of which that isn't known.
    """
    filled = functools.partial(_filled, container, checked=checked)
    hold(*_TALKERS)
    for name, tool, _ in container.records(McpTool, use=True):
        with _placed(f"the tool {name}", tool.function):
            server.add_tool(_tool(filled, name, tool))
    for uri, resource in _in_order(container):
        with _placed(f"the resource {uri}", resource.function):
            _add_resource(server, filled, uri, resource)
    for name, prompt, _ in container.records(McpPrompt, use=True):
        with _placed(f"the prompt {name}", prompt.function):
            server.add_prompt(_prompt(filled, name, prompt))
    # Around what is there: another middleware can refuse somebody by an error too.
    server.middleware.insert(0, Edge(container))
    return server


@contextmanager
def _placed(asked: str, function: Callable[..., Any]) -> Iterator[None]:
    try:
        yield
    except Exception as error:
        error.add_note(
            f"in {asked}, {place_of(function)}. A type that nothing provides is read "
            "as an argument"
        )
        raise


def _tool(fill: Callable[..., Any], name: str, tool: McpTool) -> FunctionTool:
    options, function = _with_ui(tool.options), tool.function
    threads = options.get("run_in_thread", True)
    if not threads and options.get("timeout") is not None and not _is_async(function):
        raise Miswired("a timeout can't end what runs with run_in_thread=False")
    filled = fill(function, f"the tool {name}", tool=True, threads=threads)
    return Tool.from_function(filled, metadata=ToolMeta(name=name, **options))


def _prompt(fill: Callable[..., Any], name: str, prompt: McpPrompt) -> FunctionPrompt:
    filled = fill(prompt.function, f"the prompt {name}")
    return Prompt.from_function(
        filled, metadata=PromptMeta(name=name, **prompt.options)
    )


def _add_resource(
    server: FastMCP, fill: Callable[..., Any], uri: str, resource: McpResource
) -> None:
    filled = fill(resource.function, f"the resource {uri}")
    options = _with_ui(resource.options)
    options["mime_type"] = resolve_ui_mime_type(uri, options.get("mime_type"))
    if "{" in uri or inspect.signature(without_injected_parameters(filled)).parameters:
        server.add_template(Template.from_function(filled, uri, **options))
    else:
        options.pop("security", None)  # there is nothing in it to screen
        server.add_resource(Resource.from_function(filled, uri, **options))


def _with_ui(options: dict[str, Any]) -> dict[str, Any]:
    """With ``app`` where FastMCP keeps it, as its own decorators do."""
    options = dict(options)
    if app := options.pop("app", None):
        ui = True if app is True else app_config_to_meta_dict(app)
        options["meta"] = {**(options.get("meta") or {}), "ui": ui}
    return options


def _in_order(container: Container) -> list[tuple[str, McpResource]]:
    """The resources as they are tried: a more exact URI first, since who writes
    ``user://{id}/card`` may not know of a ``user://me/card`` in another file. The app's
    own goes before a module's, also when the two name a parameter differently."""
    there = [
        (uri, each, apps)
        for uri, each, apps in container.records(McpResource, use=True)
    ]
    there.sort(key=lambda one: (_openness(one[0]), not one[2]))
    ordered: dict[str, tuple[str, McpResource, bool]] = {}
    for uri, each, apps in there:
        where = re.sub(r"{[\w-]+", "{", uri)
        first, its, firsts = ordered.setdefault(where, (uri, each, apps))
        if its is not each and firsts == apps:
            raise Miswired(  # FastMCP would read the first and never say so
                f"{first} and {uri} are one URI: {place_of(its.function)} and "
                f"{place_of(each.function)}"
            )
    return [(uri, each) for uri, each, _ in ordered.values()]


def _openness(uri: str) -> list[int]:
    """For each part of ``uri``: whether it is a text, a parameter, or all the rest."""
    return [("{" in part) + ("*}" in part) for part in uri.split("/")]


def _filled(
    container: Container,
    function: Callable[..., Any],
    asked: str,
    *,
    tool: bool = False,
    threads: bool = True,
    checked: bool = False,
) -> Callable[..., Any]:
    """``function`` as FastMCP sees it: async, whatever it is itself, and without the
    parameters that ``container`` fills."""
    needs = container.needs_of(function)
    for name in _asked_of_fastmcp(function, needs.signature):
        needs.pop(name, None)
    for name in needs:
        each = needs.signature.parameters[name]
        if each.kind is each.POSITIONAL_ONLY:
            raise Miswired(f"{name!r} is filled by its name, and is positional-only")

    access = access_of(function) or SIGNED_IN
    if access.public and not _is_endpoint(container, function):
        raise Miswired(
            f"{asked} is @public, and a client signs in to all of MCP or to none of "
            "it: take the mark away, or answer it with an endpoint"
        )

    async def filled(**given: Any) -> Any:
        with answered(asked, tool=tool):
            if checked and not is_known():
                raise Denied("nobody says who asks for this")
            access.check(current())
            # A part of the request. What is called with none, as by a task, is its own.
            async with container.in_call(join=True):
                return await _called(function, given | await needs.fill(), threads)

    made: Any = functools.update_wrapper(filled, function)
    del made.__wrapped__  # or its parameters would be read from there
    made.__signature__ = signature = needs.signature.replace(parameters=needs.left)
    made.__annotations__ = {
        each.name: each.annotation
        for each in needs.left
        if each.annotation is not each.empty
    }
    if signature.return_annotation is not signature.empty:
        made.__annotations__["return"] = signature.return_annotation
    return made


def _is_endpoint(container: Container, function: Callable[..., Any]) -> bool:
    """Whether it answers over HTTP too, which the mark is for then."""
    from kubed.http.endpoints.endpoints import Endpoint

    inner = inspect.unwrap(function)
    there = container.records(Endpoint)
    return any(inspect.unwrap(each.thing.function) is inner for each in there)


def _asked_of_fastmcp(
    function: Callable[..., Any], signature: inspect.Signature
) -> Iterator[str]:
    """What FastMCP fills by itself, and what is marked as an argument."""
    yield from get_dependency_parameters(function)
    for kind in (Context, UserSession):
        if name := find_kwarg_by_type(function, kind):
            yield name
    for name, each in signature.parameters.items():
        extras = getattr(each.annotation, "__metadata__", ())
        if isinstance(each.default, FieldInfo) or any(
            isinstance(extra, FieldInfo) for extra in extras
        ):
            yield name


def _is_async(function: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function)


async def _called(
    function: Callable[..., Any], given: dict[str, Any], threads: bool
) -> Any:
    """What ``function`` gives, all of it: what it uses is closed after this."""
    if inspect.iscoroutinefunction(function):
        made = await function(**given)
    elif _is_async(function) or not threads:
        made = function(**given)
    else:
        made = await call_sync_fn_in_threadpool(_all_of, function, given)
    if inspect.isawaitable(made):  # a wrapper that isn't async, around one that is
        made = await made
    if inspect.isasyncgen(made):
        return [each async for each in made]
    return list(made) if inspect.isgenerator(made) else made


def _all_of(function: Callable[..., Any], given: dict[str, Any]) -> Any:
    made = function(**given)
    return list(made) if inspect.isgenerator(made) else made
