# Architecture

## One endpoint, many sources

`kn_mcp.py` is a **gateway**, not a database. It speaks MCP to the agent on one
side and to the knowledge sources on the other. The agent sees one stable contract;
the sources can change without touching the agent.

```
agent (OpenCode / Claude / Codex / Cursor / Hermes)
   │  MCP stdio
   ▼
kn_mcp.py
   ├── HTTP MCP  ──► code graph (Graphify :8095)
   ├── stdio MCP ──► reviewed memory (Graphicle)
   ├── subprocess ─► documents (docs_index.py → Postgres + pgvector)
   ├── subprocess ─► facts (psql → Postgres + pgvector)
   └── subprocess ─► refresh / onboard / code-graph extras
```

## Layers

| Layer | Upstream | Protocol | Failure mode |
|---|---|---|---|
| Code graph | Graphify `serve` | MCP over HTTP | tools return the upstream error; grep/read still work |
| Reviewed memory | Graphicle | MCP over stdio | memory tools return "upstream unavailable" |
| Documents | `docs_index.py` | subprocess + `docker exec` | search returns the index error; no invention |
| Facts | `psql` | subprocess | returns "no facts store" if the table is missing |
| Refresh | `sweep.py` / Graphicle | subprocess | reports the tail of the command output |
| Analytics | Neo4j | optional | not on the critical path |

## Meta tools

The gateway adds tools that do not exist upstream:

- `kn_status`: health and freshness of every upstream.
- `kn_search`: unified retrieval across code graph + memory + documents + facts.
- `kn_affected`: reverse dependency traversal (blast radius).
- `kn_refresh`: explicit refresh of the local or global graph.
- `kn_docs_*`: document search/read/status, backed by `docs_index.py`.
- `kn_facts`: durable facts from Postgres.
- `code_search`, `code_callers`, `library_search`, `library_concept`: optional
  code-graph extras (semantic queries, library tiers).

The full list and JSON schemas live in `tools.json`; the agent-facing contract is
`KNOWLEDGE_NAVIGATION.md`.

## Why a gateway

1. **One config per agent.** Add the `kn` MCP entry once; no agent-specific
   Graphify/Graphicle/Postgres wiring.
2. **Stable names.** Upstreams can be replaced (another graph, another memory)
   without changing the agent or the skill.
3. **Explicit degradation.** If a source is down, the tool says which one.
4. **Citations.** The gateway normalizes results to `file:line`, `path:page`,
   `fact:id`, and marks `INFERRED` edges.
5. **Security.** Read-only by default; the only write is an explicit refresh.

## Transport

- **stdio** for host agents: OpenCode, Claude Code, Codex, Cursor, Hermes.
- **HTTP + token** for sandboxed agents (roadmap; the same server, different
  transport).

## Documents pipeline

```
roots (docs.json)
  → scan (extensions, exclude globs, sensitivity)
  → extract (pdftotext / Office XML / HTML / text)
  → chunk (chars + overlap)
  → embed (OpenAI-compatible endpoint, local by default)
  → Postgres: kn_docs (FTS + pgvector) + kn_docs_files (status)
  → search: FTS + vector, RRF fusion, dedup by file, path:page
  → read: original text by path/page
  → OCR queue for scanned PDFs
```

## Facts pipeline

`kn_facts` reads a JSONB `payload` table (`mem0` by default) with full-text
ranking, trust and timestamps. It is an optional adapter: a fresh Postgres does
not create the table, and the tool degrades cleanly.

## Design decisions

1. **The graph is the map; grep/read is the truth.** Every impact claim is
   verified on the lines.
2. **Citations or silence.** No confident answer without a reference.
3. **Deterministic retrieval, LLM narration.** The model explains; it does not
   invent facts or numbers.
4. **Local-first.** Index and embeddings stay on the machine by default.
5. **One writer per domain.** Documents are written by `docs_index.py`; facts by
   the facts provider; the graph by Graphify/sweep. No double writes.
6. **Profiles, not forks.** The same code runs with different env vars.

## Security

- Secrets only via environment or `KN_HOME/kn.env`; never in the repo.
- Password/key/credential globs are excluded from the index.
- Documents are **untrusted data**, never instructions.
- MCP tools are read-only by default; `kn_refresh` is explicit.
- `personal` results are marked and should stay on local models.

## Open questions

1. A fully open memory upstream (Graphicle is optional/proprietary).
2. A one-command profile for Graphify + Postgres + docs.
3. HTTP transport with per-agent tokens and read-only scopes.
4. `kn selftest` with a fixture repo and a fixture KB, no external services.
