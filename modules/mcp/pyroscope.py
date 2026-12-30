"""Source links are ``kubed.telemetry``'s: ``python -m kubed.mcp.pyroscope`` runs them,
and ``openapi`` reads a distribution's repository from here."""

from __future__ import annotations

from kubed.telemetry.source_links.source_links import (  # noqa: F401  (openapi's)
    _github,
    _Unmappable,
    main,
)

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
