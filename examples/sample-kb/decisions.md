# Decisions

## Retry policy

Retries are capped at **4 attempts** with **exponential backoff**. Beyond four
attempts the upstream queue duplicates work, so the fifth retry is a bug, not a
safety net.

## Database

The system of record is **Postgres 16** with the **pgvector** extension for
embeddings. Neo4j is optional and used only for graph analytics, never on the
critical path.

## Knowledge gateway

There is **one MCP endpoint** for code, memory, facts and documents. The graph is
the map; grep and read are the truth. Every answer must carry a citation or say
`not_found`.

## Escalation

Invoices older than **30 days** are escalated to the AP manager. The escalation
is a process rule, not a model decision.
