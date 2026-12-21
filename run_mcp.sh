#!/usr/bin/env bash
# Jalankan MCP server dengan interpreter proyek.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$DIR/.venv/bin/python"
[[ -x "$PY" ]] || PY="python3"
cd "$DIR" && exec "$PY" -m assistant.mcp.server "$@"
