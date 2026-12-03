# Reproducibility

**Short answer:** yes for the **docs + MCP + code graph + facts + memory fallback**
stack, with Python and Docker. Run `./scripts/bootstrap.sh`. The full reviewed
memory needs Graphicle (optional); the Code GraphRAG extras and a gateway Docker
image are not packaged yet; vector search needs an embedding endpoint (FTS works
without it).

## Fresh-clone test (3 December 2026)

From a clean `git clone` in `/tmp/opencode/groundwork-fresh2`:

| Step | Result |
|---|---|
| `scripts/bootstrap.sh` | venv + `mcp` + **Graphify** installed |
| Postgres/pgvector | container started, `pg_isready` ok |
| `scripts/seed_facts.sql` | `mem0` table + 3 facts, idempotent |
| `docs_index.py index --root sample-kb --no-embed` | **3 files / 3 chunks** |
| `docs search "retry policy"` | **hit** with a `path` citation |
| code graph | sample graph built (14 nodes / 17 edges); served on `:8095` |
| contract tests | **5/5** |
| `kn facts "retry"` | fact returned with trust + timestamp |
| memory fallback (`KN_GRAPHICLE=/nonexistent`) | `memory/decisions/retry.md:1` |

The same code-graph path was verified on a non-default port (`KN_CODE_PORT=8097`):
`kn status` reported `connected: true`, 14 nodes / 17 edges.

## What works where

| Layer | Fresh machine | How |
|---|---|---|
| MCP gateway | **yes** | `scripts/install.sh` / `bootstrap.sh` |
| Documents | **yes** | Docker + Postgres/pgvector, `docs_index.py` |
| Vector search | **yes** | set `docs.json` embedding URL (Ollama or OpenAI-compatible) |
| Code graph | **yes** | Graphify installed by bootstrap; sample graph built and served |
| Code graph for your repos | **yes** | `graphify update .`, then serve that graph |
| Memory (fallback) | **yes** | `memory/*.md`, `path:line` citations |
| Memory (reviewed) | optional | Graphicle, not in this repo |
| Facts | **yes** | `scripts/seed_facts.sql`; swap in your own table |
| OCR | optional | `./scripts/ocr.sh` (Tesseract ita+eng image) |
| Code GraphRAG extras | optional | `KN_SEMANTIC_QUERY`, `KN_LIBRARY_*`; private scripts/data |

## Prerequisites

```bash
python3 --version        # 3.11+
docker --version         # Postgres/pgvector
pdftotext -v             # optional, for PDFs
pdfinfo -v
```

Embeddings are optional for FTS. For vector search, set `docs.json`
`embedding.url` to Ollama (`http://127.0.0.1:11434/v1`, model
`nomic-embed-text`) or any OpenAI-compatible endpoint.

## One command

```bash
git clone https://github.com/Polifemu/groundwork && cd groundwork
./scripts/bootstrap.sh
```

`bootstrap.sh` is idempotent. Skip Graphify with `WITH_CODE_GRAPH=0`.

Manual equivalent:

```bash
./scripts/install.sh
docker compose -f compose/postgres.yml up -d
docker exec -i groundwork-postgres psql -U groundwork -d groundwork < scripts/seed_facts.sql
./bin/kn docs index --root sample-kb --no-embed
./scripts/code-graph.sh
./scripts/selftest.sh
./scripts/ocr.sh          # optional
```

## Known gaps

1. **Graphicle is not in the repo.** The file fallback covers
   `recall_project` / `list_projects` / `read_project_source`; `pack` still needs
   the full memory upstream.
2. **Code GraphRAG extras are private.** `code_search`, `code_callers`,
   `library_search`, `library_concept` appear only when `KN_SEMANTIC_QUERY` and
   `KN_LIBRARY_*` point to existing scripts.
3. **No gateway Docker image.** Postgres and OCR are containerized; the gateway
   and indexer run on the host.
4. **No `kn selftest` subcommand yet.** `scripts/selftest.sh` covers the docs
   profile with Docker.
5. **Vector search is not on by default.** FTS works immediately; embeddings need
   an endpoint and a re-index.
6. **The bootstrap builds only the sample graph.** Your repos need
   `graphify update <path>`.

## Next to close the gap

- [ ] `kn selftest` CLI.
- [ ] Docker image for the gateway + indexer.
- [ ] CI job `docs-smoke` with a pgvector service.
- [ ] `graphify update` helper for a user's repos (`kn onboard` already exists).
- [ ] `compose/code.yml` for a fully containerized code-graph service.

The rule: **a layer is reproducible only when a fresh clone can prove it with one
command.** Until then, this file says so.
