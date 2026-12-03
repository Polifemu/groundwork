#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"

echo "== Groundwork / kn installer =="
echo "repo: $ROOT"
echo

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python not found: $PYTHON" >&2
  exit 1
fi

"$PYTHON" -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install -U pip >/dev/null
"$ROOT/.venv/bin/python" -m pip install "mcp>=2.3"

WITH_CODE_GRAPH="${WITH_CODE_GRAPH:-1}"
if [[ "$WITH_CODE_GRAPH" == "1" ]]; then
  echo "installing Graphify (code graph)..."
  "$ROOT/.venv/bin/python" -m pip install "graphifyy>=0.9"
else
  echo "skipping Graphify (WITH_CODE_GRAPH=0)"
fi

if [[ ! -f "$ROOT/docs.json" ]]; then
  cp "$ROOT/docs.json.example" "$ROOT/docs.json"
  sed -i "s|\"./examples/|\"$ROOT/examples/|g" "$ROOT/docs.json"
  echo "created $ROOT/docs.json (edit the roots before indexing)"
fi

mkdir -p "$ROOT/bin" "$HOME/.kn"
cat > "$ROOT/bin/kn" <<EOF
#!/usr/bin/env bash
exec "$ROOT/.venv/bin/python" "$ROOT/kn" "\$@"
EOF
chmod +x "$ROOT/bin/kn"

if [[ ! -f "$HOME/.kn/kn.env" ]]; then
  cp "$ROOT/config/kn.env.example" "$HOME/.kn/kn.env"
  echo "created $HOME/.kn/kn.env (edit paths if needed)"
fi

echo
echo "installed:"
echo "  CLI      $ROOT/bin/kn"
echo "  MCP      $ROOT/kn_mcp.py"
echo "  config   $HOME/.kn/kn.env"
echo "  docs     $ROOT/docs.json"
echo
echo "next:"
echo "  1. docker compose -f $ROOT/compose/postgres.yml up -d"
echo "  2. $ROOT/bin/kn docs index --root sample-kb"
echo "  3. $ROOT/bin/kn install opencode   # or: $ROOT/bin/kn install --dry-run"
echo "  4. $ROOT/bin/kn doctor"
