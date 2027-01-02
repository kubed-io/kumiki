"""``Assembling``: an app while something can still be put in it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI


@dataclass(frozen=True)
class Assembling:
    """What the hooks ``http:assembling`` are handed. The FastAPI app has every
    endpoint, and doesn't serve yet. What they put in it is served: a route, a
    middleware, or a handler for an error.

        @hook("http:assembling")
        def pages(http: Assembling):
            http.app.mount("/pages", StaticFiles(directory="pages"))

    ``statuses`` has the status that each kind of error is answered with. A class that
    isn't in it has that of the nearest class above it.
    """

    app: FastAPI
    statuses: dict[type[Exception], int]
