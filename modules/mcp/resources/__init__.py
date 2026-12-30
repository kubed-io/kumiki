"""Resource libraries: what one is declared with, and an entry's address."""

from __future__ import annotations

from .resources import (  # noqa: F401  (re-exported)
    RESERVED_SCHEMES,
    Caller,
    Entry,
    Library,
    LibraryError,
    Node,
    NotFound,
    Shape,
    collection,
    describe,
    duration,
    item,
    libraries_group,
    resource_link,
    special,
)

__all__ = [
    "RESERVED_SCHEMES",
    "Caller",
    "Entry",
    "Library",
    "LibraryError",
    "NotFound",
    "collection",
    "duration",
    "item",
    "libraries_group",
    "resource_link",
    "special",
]
