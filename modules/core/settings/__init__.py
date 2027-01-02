"""Settings: what an app can be told from outside, each a thing with a value.

The core describes one, and gives it the default in the code. ``definition.py`` has
``setting``, which makes one, ``fields.py`` what a class of them has, ``declared.py``
what the container calls for one, and ``there.py`` which there are. Whoever reads them
from somewhere is a ``ConfigService``, as the module of ``kubed-config`` brings one.
"""

from __future__ import annotations

from ..interfaces.setting import Setting
from . import there  # noqa: F401 - how the container knows of them

__all__ = ["Setting"]
