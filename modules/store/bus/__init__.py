"""A bus of "this changed" messages on the store's engine.

A ``Bus`` publishes JSON messages on topics and hands them to whoever is listening at
that moment, on burner-redis (``memory``) or Redis pub/sub (``redis``). Nothing is
kept: a message sent while nobody listens is gone, and a listener that starts later
never hears it. ``memory`` reaches only this process; ``redis`` reaches every process
on the same Redis and prefix, and takes one connection per listener (the pool holds
100 by default). It imports no engine at module level: the engine's ``check()`` runs
when a ``Bus`` is built, and needs ``kubed-mcp[store]``.
"""

from __future__ import annotations

from .bus import Bus

__all__ = ["Bus"]
