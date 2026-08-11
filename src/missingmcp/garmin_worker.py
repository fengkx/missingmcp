"""Start the pinned garmin_mcp worker with MissingMCP token compatibility."""
from __future__ import annotations

from .garmin_token_compat import install


def main() -> None:
    install()
    from garmin_mcp import main as garmin_mcp_main

    garmin_mcp_main()
