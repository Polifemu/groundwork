# Reproducibility

**Short answer:** the docs + MCP core is reproducible by anyone with Python and
Docker. The full stack is reproducible with **Graphify** (public) and the
**file-based memory fallback**; the full reviewed-memory layer needs Graphicle,
which is optional and not part of this repo. OCR and the code-graph extras are
optional and not packaged yet.

## Fresh-clone test (2 December 2026)

Tested from a clean clone in `/tmp/opencode/groundwork-fresh`:

| Step | Result |
|---|---|
| `scripts/install.sh` | venv created, `mcp 2.3.0` installed, `docs.json` + `~/.kn/kn.env` generated |
| `python -m unittest discover -s tests` | **5/5** contract tests |
| `docs_index.py index --root sample-kb --no-embed` | **3 files / 3 chunks** in `groundwork-postgres` |
| `docs_index.py search "retry policy" --json` | **hit** with `path` citation |
| `./bin/kn --help` | ok |
| `./bin/kn status` | code graph and memory connected **on this machine**; on a bare machine they report disconnected |
| `recall_project` with `KN_GRAPHICLE=/nonexistent` | fallback returns `memory/decisions/retry.md:1` |

This proves the docs + MCP path and the memory fallback. It does **not** prove a
bare machine has Graphify, Graphicle, OCR or the facts table.

## What works where

| Layer | Fresh machine | Requires | Notes |
|---|---|---|---|
| MCP gateway | **yes** | Python 3.11+, `mcp>=2.3` | `scripts/install.sh` |
| Documents | **yes** | Docker + Postgres/pgvector | FTS works without embeddings |
| Vector search | **yes** | an embedding endpoint | Ollama `nomic-embed-text` or any OpenAI-compatible server |
| PDF extraction | **yes** | `pdftotext` / `pdfinfo` (poppler) | Markdown sample needs nothing |
| Code graph | **yes** | [Graphify](https://github.com/Graphify-Labs/graphify) + a graph | `graphify update .` or `graphify serve` |
| Memory (fallback) | **yes** | `memory/*.md` | deterministic, `path:line` citations |
| Memory (reviewed) | optional | Graphicle | not in this repo; check its license |
| Facts | optional | a `mem0`-compatible JSONB table | seed it or skip the tool |
| OCR | optional | a Tesseract container (`KN_OCR_CONTAINER`) | scanned PDFs stay queued |
| Code GraphRAG extras | optional | `KN_SEMANTIC_QUERY`, `KN_LIBRARY_*` | private scripts/data, not included |

## Prerequisites

```bash
# Python 3.11+
python3 --version

# Docker (Postgres/pgvector)
docker --version

# PDFs (optional, for real documents)
pdftotext -v
pdfinfo -v

# Embeddings (optional, for vector search)
curl -s http://127.0.0.1:11434/api/tags   # Ollama
# or any OpenAI-compatible endpoint: set docs.json embedding.url

# Code graph (optional, public)
# https://github.com/Graphify-Labs/graphify
```

## Quick proof (docs profile)

```bash
git clone https://github.com/Polifemu/groundwork && cd groundwork
./scripts/selftest.sh
```

The script installs the venv, starts Postgres, indexes the sample KB with FTS,
checks the search hit and runs the contract tests. It does not need Graphify,
Graphicle or an LLM.

## Known gaps

1. **Graphify is not installed by the script.** The code-graph layer needs a
   separate `graphify update .` or `graphify serve`. A one-command profile is the
   next step.
2. **Graphicle is not in the repo.** The file fallback covers
   `recall_project` / `list_projects` / `read_project_source`; `pack` still needs
   the full memory upstream.
3. **Facts table is not seeded.** `kn_facts` expects a `mem0`-compatible table;
   a fresh Postgres returns "no facts store".
4. **OCR container is external.** `docs_index.py` calls
   `docker exec $KN_OCR_CONTAINER tesseract`; without it, scanned PDFs stay in
   the queue.
5. **No `kn selftest` CLI yet.** `scripts/selftest.sh` covers the docs profile with Docker; a `kn selftest` subcommand with a Postgres-free fixture is next.
6. **No Docker image for the whole stack.** Postgres is containerized; the
   gateway and indexer run on the host.

## Next to close the gap

- [ ] `kn selftest`: fixture repo + fixture KB + Postgres service, one command.
- [ ] `compose/code.yml`: Graphify + Postgres, one command.
- [ ] `compose/ocr.yml` and `KN_OCR_CONTAINER` default.
- [ ] `scripts/seed_facts.sql` for a minimal facts store.
- [ ] CI job `docs-smoke` with a pgvector service.
- [ ] Docker image for the gateway + indexer.

The rule: **a layer is reproducible only when a fresh clone can prove it with one
command.** Until then, this file says so.
