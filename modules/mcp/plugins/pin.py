"""The view a request is served, and the pin that holds it to one build throughout."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, TypeVar, cast

import anyio
from fastmcp.server.middleware import Middleware
from mcp_types import INTERNAL_ERROR

from mcp.shared.exceptions import MCPError

from .base import log
from .builds import _Build, _Key
from .files import _Served
from .manifest import Plugin

if TYPE_CHECKING:
    from .plugins import Plugins

_T = TypeVar("_T")


@dataclass(frozen=True)
class _State:
    """What is served: its generation, and the plugins of the set, in order.

    Replaced whole by ``Plugins.serve`` and never changed in place.
    """

    generation: int
    current: tuple[_Served, ...]


@dataclass(frozen=True)
class View:
    """What a request is served (PLUG-53): ``admits(plugin)`` says whether a plugin is
    in it, and ``key``, any hashable value, names it.

    ``admits`` runs only when a build is made (PLUG-55), and a build is reused for
    every request with its key, so the key must decide what it admits.
    """

    key: Hashable
    admits: Callable[[Plugin], bool]


def _every(plugin: Plugin) -> bool:
    return True


# The view of a server that sets none: one key, every plugin.
_EVERY = View(None, _every)


@dataclass(frozen=True)
class _Pin:
    """What one request reads: the state, view and key it was pinned with, and the
    build."""

    state: _State
    view: View
    key: _Key
    build: _Build


@dataclass
class _Slot:
    """One request's pin, made by its first reader and shared with the rest."""

    done: anyio.Event | None = None
    pin: _Pin | None = None
    error: Exception | None = None


# Each server's slot for the request running, opened by _PinScope.
_PINS: ContextVar[dict[Plugins, _Slot] | None] = ContextVar(
    "kubed_mcp_pins", default=None
)


class _PinScope(Middleware):
    """Opens a request's pin slot for one server's plugins, and fails the request
    when pinning failed.

    A request made inside another, a tool's ``ctx.read_resource`` say, finds the slot
    open and shares it. FastMCP logs and swallows what a provider raises, so an error
    stored in the slot is raised again here, after the request is handled, in place of
    whatever the request made of its absence (an unknown skill, say).

    It is raised as an ``MCPError``, so both protocol eras answer alike (the legacy
    one would send code 0 and the error's text for anything else): an ``MCPError`` the
    pin raised goes through whole, and any other failure is ``-32603`` "Internal
    server error", the original logged once, at error, with its traceback.
    """

    def __init__(self, plugins: Plugins) -> None:
        self._plugins = plugins

    async def on_request(self, context: Any, call_next: Any) -> Any:
        return await _pinned_around(self._plugins, lambda: call_next(context))

    @staticmethod
    def _fail(error: Exception, owner: bool) -> NoReturn:
        """Fail the request for its pin's ``error``: raised as it is if an ``MCPError``,
        else as an internal error, the original logged here and nowhere else (the SDK
        logs only what it is not handed an ``MCPError`` for). Only the scope that opened
        the slot logs: one nested in it shares the slot and just raises."""
        if isinstance(error, MCPError):
            raise error
        if owner:
            log.error(
                "plugin pin failed: %s: %s", type(error).__name__, error, exc_info=error
            )
        raise MCPError(code=INTERNAL_ERROR, message="Internal server error") from error


async def _pinned_around(plugins: Plugins, call: Callable[[], Awaitable[_T]]) -> _T:
    """``call()`` inside the pin slot of ``plugins``: the open one, else one opened
    for it. It fails for the pin's error as ``_PinScope`` says, logged by the opener."""
    pins = _PINS.get() or {}
    slot = pins.get(plugins)
    token = None
    if slot is None:
        slot = _Slot()
        token = _PINS.set({**pins, plugins: slot})
    try:
        result = await call()
    except Exception:
        if slot.error is None:
            raise
        result = None  # the pin's failure is what the request fails with
    finally:
        if token is not None:
            _PINS.reset(token)
    if slot.error is not None:
        _PinScope._fail(slot.error, token is not None)
    return cast(_T, result)
