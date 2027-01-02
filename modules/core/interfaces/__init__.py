"""The interfaces: the contracts that every app and module is written against."""

from __future__ import annotations

from .config import ConfigService
from .parser import Parser
from .reference import Reference
from .setting import Setting
from .worker import Worker

__all__ = ["ConfigService", "Parser", "Reference", "Setting", "Worker"]
