"""``@service``: puts a plain class of an app's own in the container."""

from __future__ import annotations

import inspect
from typing import TypeVar

from . import registry
from .symbols import place_of

C = TypeVar("C")


def service(cls: type[C]) -> type[C]:
    """Registers a class under itself, to be built with what its constructor needs when
    somebody asks for it. So its methods count that have ``@command``, ``@worker`` or a
    library's decorator, such as ``@api.get``:

        @service
        class Flow:
            def __init__(self, db: Db): ...
            @command
            async def migrate(self): ...

    One is shared by all who ask. But one that takes something from the command line, or
    needs a class that does, is built for each call. What has to be opened and closed,
    or stands for another type, is for ``@provide``.
    """
    if not inspect.isclass(cls):
        raise TypeError(
            f"@service is for a class, and not {place_of(cls)}: a function that makes "
            "something has @provide"
        )
    registry._check(cls, "@service")
    registry.CLASSIFIERS.append(Service(cls, None))
    return cls


class Service(registry.Classifier):
    """A class that lives as one that nothing registers does."""
