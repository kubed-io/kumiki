"""The errors a config raises."""

from __future__ import annotations


class ConfigError(ValueError):
    """A config that did not load: the message names each path and its source."""


class _SectionError(TypeError):
    """A section the config refuses when it composes them.

    A ``TypeError`` to a library caller. The CLI prints its one line and exits 2.
    """
