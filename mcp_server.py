#!/usr/bin/env python3
"""Entrypoint wrapper for MCP stdio server."""

from assistant.mcp.server import handle_request, main

__all__ = ["handle_request", "main"]

if __name__ == "__main__":
    main()
