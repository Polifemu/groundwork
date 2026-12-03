#!/usr/bin/env bash
# One-command bootstrap: install, Postgres, facts, sample KB, sample code graph.
# Safe to re-run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== 1/5 install =="
"$ROOT/scripts/install.sh"

echo "== 2/5 postgres/pgvector =="
docker compose -f "$ROOT/compose/postgres.yml" up -d
for _ in $(seq 1 30); do
  if docker exec groundwork-postgres pg_isready -U groundwork >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec groundwork-postgres pg_isready -U groundwork

echo "== 3/5 seed facts =="
docker exec -i groundwork-postgres psql -U groundwork -d groundwork -v ON_ERROR_STOP=1 \
  < "$ROOT/scripts/seed_facts.sql"

echo "== 4/5 index sample KB (FTS, no embeddings) =="
"$ROOT/bin/kn" docs index --root sample-kb --no-embed

echo "== 5/5 sample code graph =="
PORT="${KN_CODE_PORT:-8095}"
if [[ "${WITH_CODE_GRAPH:-1}" == "1" ]]; then
  if (echo > "/dev/tcp/127.0.0.1/$PORT") >/dev/null 2>&1; then
    echo "code graph already listening on :$PORT"
  else
    "$ROOT/scripts/code-graph.sh" > "$ROOT/.codegraph.log" 2>&1 &
    echo $! > "$ROOT/.codegraph.pid"
    sleep 2
    echo "code graph started (pid $(cat "$ROOT/.codegraph.pid")), log: .codegraph.log"
  fi
else
  echo "skipped (WITH_CODE_GRAPH=0)"
fi

echo "== verify =="
"$ROOT/scripts/selftest.sh"
"$ROOT/bin/kn" facts "retry" 2>/dev/null | head -5 || true

echo
echo "ready. Next:"
echo "  ./bin/kn install --dry-run"
echo "  ./bin/kn install opencode    # or: claude, codex, hermes, agents"
echo "  ./bin/kn status"
echo
echo "code graph:  ./scripts/code-graph.sh   (foreground; stop with Ctrl-C)"
echo "OCR:         ./scripts/ocr.sh          (optional)"
