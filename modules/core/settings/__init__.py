"""Settings: what an app can be told from outside, each a thing with a value.

``definition.py`` has ``setting``, which makes one, and ``held.py`` the ``Setting`` that
the container gives for it. Nothing here imports pydantic before a value is read.
"""

from __future__ import annotations
