#!/usr/bin/env bash
# Prove the docs + MCP core from a fresh clone: install, Postgres, index, search,
# contract tests. No Graphify/Graphicle/LLM required.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -x "$ROOT/bin/kn" ]]; then
  "$ROOT/scripts/install.sh"
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required for the Postgres/pgvector service" >&2
  exit 1
fi

echo "== postgres =="
docker compose -f "$ROOT/compose/postgres.yml" up -d
for _ in $(seq 1 30); do
  if docker exec groundwork-postgres pg_isready -U groundwork >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
docker exec groundwork-postgres pg_isready -U groundwork

echo "== docs index (FTS, no embeddings) =="
"$ROOT/bin/kn" docs index --root sample-kb --no-embed

echo "== docs search =="
HITS="$("$ROOT/bin/kn" docs search "retry policy" --json 2>/dev/null \
  | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('hits', [])))")"
if [[ "$HITS" -lt 1 ]]; then
  echo "selftest failed: no hits for 'retry policy'" >&2
  exit 1
fi
echo "hits: $HITS"

echo "== contract tests =="
python3 -m unittest discover -s tests -v

echo
echo "selftest passed: docs + MCP core is reproducible from this clone."
