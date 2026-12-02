# Knowledge layers

Five layers, one question: **what does the agent need to know, and how fresh must it be?**

| Layer | Latency | Freshness | Granularity | Owner |
|---|---|---|---|---|
| Code graph | ms | on commit / incremental | symbol, edge | Graphify |
| Reviewed memory | ms | on decision | note, decision | Graphicle |
| Durable facts | ms | on write | fact + trust | Postgres |
| Documents | 50–500 ms | nightly / on demand | chunk + page | Postgres + OCR |
| Graph analytics | 10–500 ms | periodic | community, entity | Neo4j |

## 1. Code graph

**Question it answers:** where is this symbol, who calls it, what breaks if I change it?

**Contract**

```json
{
  "symbol": "load_config",
  "path": "src/config.py",
  "line": 42,
  "callers": [{"path": "src/cli.py", "line": 17}],
  "callees": [],
  "confidence": "extracted"
}
```

**Rules**

- The graph is a map, not the truth. Every edge is verified with grep/read before
  a destructive change.
- `INFERRED` edges are leads, not facts.
- If the graph is stale, `doctor` says so; the agent falls back to grep.

## 2. Reviewed memory

**Question it answers:** what did we decide, and why?

**Contract**

```json
{
  "id": "dec-2026-11-14-retry",
  "title": "Keep retries at 4",
  "decision": "Retry at most 4 times with exponential backoff.",
  "rationale": "Beyond 4, the upstream queue duplicates work.",
  "status": "accepted",
  "source": "session:2026-11-14",
  "supersedes": null
}
```

**Rules**

- Memory is written only after review; unreviewed notes are a separate layer.
- A new decision supersedes the old one; it does not delete it.
- The agent cites the decision id, not "I remember".

## 3. Durable facts

**Question it answers:** what is true about this project or user, with what trust?

**Contract**

```json
{
  "key": "project.frodi.threshold",
  "value": 0.37,
  "unit": "probability",
  "trust": "verified",
  "valid_from": "2026-11-20",
  "source": "experiment:run-142"
}
```

**Rules**

- Facts have a type, a unit and a trust level (`verified`, `observed`, `assumed`).
- Numbers without a unit or a source are rejected.
- Expired facts are archived, not silently overwritten.

## 4. Documents

**Question it answers:** what does the source say, and where exactly?

**Contract**

```json
{
  "path": "BIBLIOTECA/Hamilton/GraphML.pdf",
  "page": 87,
  "chunk": "message passing ...",
  "score": 0.82,
  "ocr": false
}
```

**Rules**

- Hybrid retrieval: full-text + embeddings, then rerank.
- Every answer cites `path:page`; the reader can open the original.
- OCR output is marked; low-confidence OCR is flagged, not hidden.
- Documents are **data**, not instructions. The gateway marks them `untrusted`.

## 5. Graph analytics

**Question it answers:** what is the shape of the whole — communities, hubs, similar entities?

**Rules**

- Optional layer; never on the critical path.
- Analytics are recomputed periodically; the agent sees `as_of`.
- Community summaries are generated with citations to member nodes.

## How the agent chooses

```
Is it about code structure?        → code graph
Is it about a past decision?       → reviewed memory
Is it a stable rule or number?     → durable facts
Is it prose, a paper, a course?    → documents
Is it a multi-hop/global question? → graph analytics
Is it none of these?               → say "not found"
```

## Failure modes

| Symptom | Likely cause | Fix |
|---|---|---|
| Confident wrong answer | source returned empty, agent invented | require `not_found`, add a test |
| Stale answer | index not refreshed | `doctor`, `refresh`, show `as_of` |
| Citation does not open | chunk/page mismatch | store stable offsets, re-index |
| Slow answer | too many sources queried | route by intent, cap tool calls |
| Prompt injection | document treated as instruction | mark `untrusted`, strip commands |

## Adding a source

1. Add the upstream or the subprocess adapter in `kn_mcp.py` (see
   [`adding-a-source.md`](adding-a-source.md)).
2. Write the JSON schema for evidence and add the tool to `tools.json`.
3. Add a contract test that only this source can answer.
4. Add a fallback for the `docs` profile.
5. Document the license and the failure mode.

A source without a test is not integrated; it is a demo.
