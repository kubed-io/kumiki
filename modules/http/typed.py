"""How a list is typed by a person."""

from __future__ import annotations

import json


def listed(text: str) -> list[str]:
    """``a,b``, or the same as JSON."""
    if text.lstrip().startswith("["):
        try:
            return json.loads(text)
        except ValueError:
            raise ValueError("it isn't valid JSON") from None
    its = [each.strip() for each in text.split(",") if each.strip()]
    if not its:  # two texts that are missing, with a comma
        raise ValueError("there is nothing between the commas")
    return its
