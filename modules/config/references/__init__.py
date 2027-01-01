"""References: ``env://`` and ``file://`` values, and the secrets that read them."""

from __future__ import annotations

from .held import Reference, reference_of
from .resolver import Resolver

__all__ = ["Reference", "Resolver", "reference_of"]
