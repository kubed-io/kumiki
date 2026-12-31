"""``Plugin``: what an app loads, and which modules are whose.

A decorator records what it is put on for the whole process, and knows no app. A
container takes from that only what was loaded into it, and a plugin stands for its own
modules (RULE-90).
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from .symbols import name_of

if TYPE_CHECKING:
    from ..container import Container

# Append-only, as CLASSIFIERS is.
PLUGINS: list[type[Plugin]] = []

# The plugin that is being loaded: what a container is given meanwhile is the plugin's.
BRINGING: ContextVar[type[Plugin] | None] = ContextVar("BRINGING", default=None)


class Plugin:
    """Something that an app loads. What its modules register counts from then on, and
    nothing is built for it.

    It has the module that it is in, and with others there the package around it. One
    that is in the package itself, or in its ``plugin`` module, has the package alone.
    Each app that loads it makes one, which is in the container. So its methods can be
    hooks, and those with ``@provide`` make things for that app.
    """

    __kubed_plugin__ = True

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name, member in vars(cls).items():
            if hasattr(getattr(member, "__func__", None), "how"):
                raise TypeError(
                    f"{name} of {name_of(cls)} needs @provide above "
                    f"@{type(member).__name__}, and not below it"
                )
        PLUGINS.append(cls)

    def __init__(self, container: Container) -> None:
        self.container = container

    def on_load(self) -> None:
        """Called once it is loaded. What it registers with ``self.container`` here is
        the plugin's, and an app's own goes before it."""


def plugins_of(module: str, app: str | None = None) -> list[type[Plugin]]:
    """The plugins that ``module`` belongs to: those in it, or else those in the nearest
    package around it that has any. The package of the ``app`` is no plugin's."""
    if _HOMES[0] is not PLUGINS or _HOMES[1] != len(PLUGINS):
        homes: dict[str, list[type[Plugin]]] = {}
        for each in PLUGINS:
            homes.setdefault(each.__module__, []).append(each)
        _HOMES[:] = PLUGINS, len(PLUGINS), homes
    homes = _HOMES[2]
    if module in homes:
        return homes[module]
    package = module
    while package and package != app:
        inside = (
            [] if _is_shared(package) else [h for h in homes if _package(h) == package]
        )
        first = [home for home in inside if home in (package, f"{package}.plugin")]
        if inside:
            return [each for home in first or inside for each in homes[home]]
        package = package.rpartition(".")[0]
    return []


def _inside(package: str, homes: Iterable[str]) -> list[str]:
    return [home for home in homes if _package(home) == package]


# The list as it was read, its length then, and by module which.
_HOMES: list[Any] = [None, 0, {}]


def _is_shared(package: str) -> bool:
    """Whether it is a namespace, as ``kubed`` is, which many distributions are in."""
    module = sys.modules.get(package)
    return hasattr(module, "__path__") and getattr(module, "__file__", None) is None


def _package(module: str) -> str:
    is_one = hasattr(sys.modules.get(module), "__path__")
    return module if is_one else module.rpartition(".")[0]
