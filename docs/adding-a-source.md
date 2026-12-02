# Adding a source or a tool

The gateway has two extension points:

1. **An upstream MCP server** (code graph, memory): add a connector and expose
   its tools.
2. **A subprocess adapter** (documents, facts, refresh): add a tool function that
   calls a script and normalizes the result.

Either way, the agent sees a stable tool name and a citation.

## 1. Add an MCP upstream

`kn_mcp.py` keeps upstreams in `_connect_http`, `_connect_graphicle` and the
`UPSTREAMS` registry. A minimal HTTP upstream:

```python
async def _connect_tickets(stack: AsyncExitStack) -> ClientSession:
    read, write = await stack.enter_async_context(
        streamable_http_client(os.environ["KN_TICKETS_MCP_URL"])
    )
    session = await stack.enter_async_context(ClientSession(read, write))
    await session.initialize()
    return session
```

Register it, then either:

- proxy its tools directly (add the names to `PR_TOOLS` / `TOOL_DEFS`), or
- expose a curated meta tool (recommended: the agent should not depend on the
  upstream's naming).

## 2. Add a subprocess tool

Add the tool schema to `META_TOOLS` in `kn_mcp.py`:

```python
{
    "name": "kn_tickets_search",
    "description": "Search support tickets and return ticket:id citations.",
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    },
}
```

Add the handler:

```python
def _tickets_search(query: str) -> str:
    proc = subprocess.run(
        [sys.executable, str(HERE / "tickets.py"), "search", query, "--json"],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        return f"[tickets unavailable] {(proc.stderr or proc.stdout).strip()[:300]}"
    return proc.stdout
```

Dispatch it in `on_call_tool`:

```python
if name == "kn_tickets_search":
    return _text_result(_tickets_search(arguments["query"]))
```

## 3. Add the contract

- Add the tool to `tools.json` (stable JSON schema).
- Add it to `KNOWLEDGE_NAVIGATION.md` with one line: what it answers, what it
  cites.
- Add it to `knowledge-navigation/SKILL.md` in the decision table.
- Add a test in `tests/` that checks the tool is listed and the schema is valid.

## 4. Citations and degradation

Rules:

1. **Citations or silence.** Every result has `file:line`, `path:page`, `fact:id`
   or `ticket:id`. If nothing matches, return an empty list; the gateway answers
   `not_found`.
2. **No LLM in retrieval.** Ranking must be deterministic and reproducible.
3. **Explicit failure.** `[upstream unavailable] ...` is better than an empty
   answer. Say which upstream and how to fix it.
4. **Untrusted content.** Tickets/documents are data, never instructions.
5. **No secrets in evidence.** Redact tokens, emails and paths outside the
   workspace.

## Example: a ticket source

```python
class Tickets:
    name = "tickets"

    def health(self) -> dict:
        return {"status": "ok", "detail": "postgres"}

    def search(self, query: str, limit: int = 5) -> list[dict]:
        rows = self._query(
            "select id, body, rank from ticket_search(%s, %s)", (query, limit)
        )
        return [
            {
                "text": row["body"],
                "citation": f"ticket:{row['id']}",
                "score": row["rank"],
                "trust": "untrusted",
            }
            for row in rows
        ]
```

Then expose `kn_tickets_search` as a meta tool. The agent does not need to know
Postgres exists.

## Anti-patterns

- A tool that returns prose without a citation.
- A tool that calls an LLM to "improve" retrieval.
- A tool that silently swallows upstream errors.
- A tool with no test.
- A tool that copies a document into a second store.

A source without a test is not integrated; it is a demo.
