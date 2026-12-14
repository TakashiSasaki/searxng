#!/bin/sh
set -eu
searxng_mcp_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export SEARXNG_URL="${SEARXNG_URL:-http://127.0.0.1:8081}"
exec "$searxng_mcp_dir/.venv/bin/python" "$searxng_mcp_dir/server.py" "$@"
