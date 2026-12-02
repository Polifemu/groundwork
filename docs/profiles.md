# Profiles

A profile is a **supported combination of upstreams**. The gateway and the tool
contract are the same; only the sources change.

| Profile | Code graph | Memory | Documents | Facts | Neo4j |
|---|---|---|---|---|---|
| `docs` | — | — | Postgres + pgvector | optional | — |
| `code` | Graphify | — | Postgres + pgvector | optional | — |
| `full` | Graphify | Graphicle | Postgres + pgvector | optional | optional |
| `cloud` | any | any | any | any | optional |

The agent always gets the same MCP endpoint. A missing upstream degrades one tool
group, not the whole gateway.

## `docs`

The smallest useful profile: index your documents and query them with citations.

```bash
docker compose -f compose/postgres.yml up -d
cp docs.json.example docs.json      # edit roots + embedding
./bin/kn docs index
./bin/kn docs search "retry policy"
```

Requires: Docker, an embedding endpoint (Ollama `nomic-embed-text` or any
OpenAI-compatible server).

Works: `kn_docs_search`, `kn_docs_read`, `kn_docs_status`, `kn_status`.
Degrades: code graph and memory tools return an explicit "upstream unavailable".

## `code`

Adds the code graph.

```bash
# install Graphify (public): https://github.com/Graphify-Labs/graphify
graphify serve --graph ~/.kn/global-graph.json   # MCP on :8095
# or point KN_CODE_MCP_URL at an existing graph service
```

Works: `query_graph`, `get_node`, `get_neighbors`, `get_community`, `god_nodes`,
`graph_stats`, `shortest_path`, `kn_affected`, `code_search`, `code_callers`.
The graph is a map: verify every `file:line` with grep/read.

## `full`

Adds reviewed memory and optional Neo4j analytics.

```bash
# Graphicole (optional; install separately)
graphicle mcp --workspace --tools memory

# Neo4j (optional)
docker compose -f compose/full.yml up -d
```

Works: `recall_project`, `read_project_source`, `list_projects`, `pack`,
`kn_facts`, plus the code graph and documents.

Neo4j is not exposed as an MCP tool yet; it is used by the code-graph extras and
by external analytics. The gateway never puts it on the critical path.

## `cloud`

Same gateway, API models. Only the prompt leaves the machine; the index stays
local. Useful for comparing local vs cloud quality on the same eval, and for
laptops without a GPU.

Caveat: `personal` documents should not be sent to cloud models. Filter by
collection or use a local model.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `KN_HOME` | `~/.kn` | state, manifests, `kn.env` |
| `KN_CODE_MCP_URL` | `http://127.0.0.1:8095/mcp` | code-graph MCP |
| `KN_GRAPHICLE` | `~/.local/bin/graphicle` | memory binary |
| `KN_GRAPHIFY` | Graphify venv/binary | code-graph binary |
| `KN_PG_CONTAINER` | `groundwork-postgres` | Postgres container for `docker exec` |
| `KN_PG_USER` | `groundwork` | Postgres user |
| `KN_PG_DB` | `groundwork` | Postgres database |
| `KN_FACTS_TABLE` | `mem0` | facts table (optional) |
| `KN_DOCS_CONFIG` | `<repo>/docs.json` | document indexer config |
| `KN_PYTHON` | `<repo>/.venv/bin/python` | gateway interpreter |
| `KN_ENV` | `$KN_HOME/kn.env` | env file loaded at startup |

The installer writes `~/.kn/kn.env`; edit it once and every agent inherits the
same configuration.

## What is not a profile

- A different agent client: OpenCode, Claude, Codex, Cursor and Hermes all use
  the same gateway.
- A different model: model choice is configuration.
- A different domain: the layers are domain-agnostic; the sample KB is just an
  example.
