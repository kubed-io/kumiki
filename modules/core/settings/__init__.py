"""Settings: what an app can be told from outside, each a thing with a value.

The core describes one, and its ``ConfigService`` reads it. ``definition.py`` has
``setting``, which makes one, ``fields.py`` what a class of them has, ``declared.py``
what the container calls for one, and ``there.py`` which there are. That needs no
pydantic, and nobody who reads them.

Kumiki's own service is the rest, and nothing of the former knows of it: ``service.py``
with ``places.py``, ``by_code.py``, ``reading.py``, ``bound.py``, ``model.py``,
``again.py``, ``files.py`` and ``unknown.py``.
"""

from __future__ import annotations

from ..interfaces.setting import Setting
from . import (
    service,  # noqa: F401 - what reads them
    there,  # noqa: F401 - how the container knows of them
)

__all__ = ["Setting"]
