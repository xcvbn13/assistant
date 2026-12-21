#!/usr/bin/env bash
# Jalankan MCP server (container sudah pakai system python, tanpa venv).
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" && exec python3 -m assistant.mcp.server "$@"
