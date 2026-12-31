"""What a thing is asked for by, and how it is made."""

from __future__ import annotations

import math
import typing
from dataclasses import dataclass
from typing import Any

SINGLETON, SESSION, TRANSIENT = "singleton", "session", "transient"


@dataclass(frozen=True)
class Recipe:
    factory: Any
    lifetime: str
    by: Any = None
    ttl: float = math.inf


def name_of(key: Any) -> str:
    if typing.get_origin(key) is not None:  # a subscripted key names its argument too
        return repr(key)
    return getattr(key, "__qualname__", None) or repr(key)
