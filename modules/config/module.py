"""``ConfigModule``: has the settings of an app read from code, the command line, env
vars and the config file."""

from __future__ import annotations

from kubed.core import KubedModule

from .settings import service  # noqa: F401 - the ``ConfigService``, and its commands


class ConfigModule(KubedModule):
    """Brings ``KubedConfig`` as the app's ``ConfigService``. An app loads it with every
    module that is installed, and one that loads none by itself names it, before
    anything asks for a setting: ``app.load("config")``."""
