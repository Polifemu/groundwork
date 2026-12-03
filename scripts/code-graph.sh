#!/usr/bin/env bash
# Build the sample code graph and serve it over MCP on 127.0.0.1:8095.
# Requires graphifyy (installed by scripts/install.sh unless WITH_CODE_GRAPH=0).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GRAPHIFY="${KN_GRAPHIFY:-$ROOT/.venv/bin/graphify}"

if [[ ! -x "$GRAPHIFY" ]]; then
  echo "graphify not found; installing graphifyy in $ROOT/.venv" >&2
  "$ROOT/.venv/bin/python" -m pip install "graphifyy>=0.9"
  GRAPHIFY="$ROOT/.venv/bin/graphify"
fi

echo "== build sample graph =="
"$GRAPHIFY" update "$ROOT/examples/sample-repo" --no-cluster

GRAPH="$ROOT/examples/sample-repo/graphify-out/graph.json"
PORT="${KN_CODE_PORT:-8095}"
if (echo > "/dev/tcp/127.0.0.1/$PORT") >/dev/null 2>&1; then
  echo "code graph MCP already listening on 127.0.0.1:$PORT"
  exit 0
fi

echo "== serve code graph on http://127.0.0.1:$PORT/mcp =="
exec "$ROOT/.venv/bin/python" -m graphify.serve "$GRAPH" \
  --transport http --host 127.0.0.1 --port "$PORT"
