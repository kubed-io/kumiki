"""Boxes of messages held for one named reader until it acknowledges them.

An ``Inbox`` sends JSON messages to named boxes and gives each to one reader, on
burner-redis (``memory``) or Redis (``redis``). A box is a stream with one consumer
group. ``peek`` lists a box without taking from it, and ``pending`` lists what a
reader holds. A message stays until it is acknowledged, deleted, pushed out by
``max_len``, or past the ``max_age`` it was sent with.
It imports no engine at module level: the engine's ``check()`` runs when an ``Inbox`` is
built, and needs ``kubed-mcp[store]``.
"""

from __future__ import annotations

from .inbox import Inbox

__all__ = ["Inbox"]
