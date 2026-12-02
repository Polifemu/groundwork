#!/usr/bin/env bash
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ok()   { printf "  %-22s %s\n" "$1" "$2"; }
step() { printf "\n== %s ==\n" "$1"; }

step "runtime"
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  ok "venv" "$("$ROOT/.venv/bin/python" -V 2>&1)"
  if "$ROOT/.venv/bin/python" -c "import mcp" >/dev/null 2>&1; then
    ok "mcp" "installed"
  else
    ok "mcp" "MISSING (run scripts/install.sh)"
  fi
else
  ok "venv" "MISSING (run scripts/install.sh)"
fi
ok "CLI" "$([[ -x "$ROOT/bin/kn" ]] && echo yes || echo 'bin/kn missing')"

step "config"
ok "docs.json" "$([[ -f "$ROOT/docs.json" ]] && echo yes || echo 'missing (copy docs.json.example)')"
ok "kn.env" "$([[ -f "$HOME/.kn/kn.env" ]] && echo yes || echo 'missing (config/kn.env.example)')"

step "postgres / pgvector"
if command -v docker >/dev/null 2>&1; then
  ok "docker" "$(docker --version 2>/dev/null | cut -d, -f1)"
  if docker ps --format '{{.Names}}' | grep -qx groundwork-postgres; then
    ok "container" "groundwork-postgres running"
    if docker exec groundwork-postgres pg_isready -U groundwork >/dev/null 2>&1; then
      ok "pg_isready" "ok"
    else
      ok "pg_isready" "not ready"
    fi
  else
    ok "container" "not running (docker compose -f compose/postgres.yml up -d)"
  fi
else
  ok "docker" "not found (optional, needed for docs/facts)"
fi

step "embeddings"
if curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  ok "ollama" "reachable on :11434"
else
  ok "ollama" "not reachable (needed for docs indexing)"
fi

step "external layers (optional)"
for bin in graphicle graphify cg opencode codex; do
  if command -v "$bin" >/dev/null 2>&1; then ok "$bin" "$(command -v "$bin")"; else ok "$bin" "not found"; fi
done

step "gateway"
if [[ -x "$ROOT/bin/kn" ]]; then
  "$ROOT/bin/kn" status 2>&1 | head -20
else
  echo "  bin/kn not installed"
fi
