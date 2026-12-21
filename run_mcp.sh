#!/usr/bin/env bash
# Jalankan MCP server dengan interpreter proyek.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$DIR/.venv/bin/python"
[[ -x "$PY" ]] || PY="python3"
exec "$PY" "$DIR/mcp_server.py" "$@"
