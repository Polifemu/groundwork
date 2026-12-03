#!/usr/bin/env python3
"""kn-mcp — un solo endpoint MCP per la navigazione della conoscenza.

Espone, con un unico contratto stabile, due upstream che restano separati:

  * code graph   -> http://127.0.0.1:8095/mcp   (graphify serve, grafo globale,
                                                  265k nodi / 727k archi, 40 repo)
  * knowledge    -> `graphicle mcp --workspace --tools memory`
                                                  (memoria revisionata + sorgenti
                                                  citabili dei progetti Graphicole)

Tool esposti (nomi stabili, documentati in KNOWLEDGE_NAVIGATION.md):
  kn_status, kn_search, kn_affected, kn_refresh,
  code_search, code_callers, library_search, library_concept,
  query_graph, get_node, get_neighbors, get_community, god_nodes,
  graph_stats, shortest_path,
  recall_project, read_project_source, list_projects, pack

Perche' un gateway: ogni agente (OpenCode, Claude Code, Codex, Hermes, futuri)
configura UNA sola voce MCP e riceve lo stesso insieme di tool. Cambiare gli
upstream (aggiungere Neo4j, pgvector, un nuovo store) non richiede di toccare
gli agenti: si aggiorna solo questo file.

Interprete: il venv di graphify, che ha il pacchetto `mcp` (>=2.3).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Awaitable, Callable

from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

HOME = Path.home()
HERE = Path(__file__).resolve().parent
TOOLS_JSON = HERE / "tools.json"

KN_HOME = Path(os.environ.get("KN_HOME", str(HOME / ".kn"))).expanduser()


def _load_env() -> None:
    """Load KN_HOME/kn.env without overriding existing environment variables."""
    env_file = Path(os.environ.get("KN_ENV", str(KN_HOME / "kn.env"))).expanduser()
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()


def _path(env_name: str, *candidates: str, default: str) -> Path:
    """Env var first, then the first existing candidate, then the default."""
    value = os.environ.get(env_name)
    if value:
        return Path(value).expanduser()
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if path.exists():
            return path
    return Path(default).expanduser()


GRAPH_URL = os.environ.get("KN_CODE_MCP_URL", "http://127.0.0.1:8095/mcp")
GRAPHICLE = _path(
    "KN_GRAPHICLE",
    str(HOME / ".local/bin/graphicle"),
    default=str(HOME / ".local/bin/graphicle"),
)
GRAPHIFY = _path(
    "KN_GRAPHIFY",
    str(HERE / ".venv/bin/graphify"),
    str(HOME / "Code/ai-projects/graphify/.venv/bin/graphify"),
    str(HOME / ".local/bin/graphify"),
    default=str(HERE / ".venv/bin/graphify"),
)
SWEEP = _path(
    "KN_SWEEP",
    str(HOME / "Code/ai-workspace/codegraph/sweep.py"),
    default=str(KN_HOME / "bin/sweep.py"),
)
DOCS_INDEX = HERE / "docs_index.py"
SEMANTIC_QUERY = _path(
    "KN_SEMANTIC_QUERY",
    str(HOME / "Code/ai-workspace/codegraph/semantic/query.py"),
    default=str(KN_HOME / "bin/semantic_query.py"),
)
LIBRARY_QUERY = _path(
    "KN_LIBRARY_QUERY",
    str(HOME / "Code/ai-workspace/codegraph/library/library_query.py"),
    default=str(KN_HOME / "bin/library_query.py"),
)
LIBRARY_CONCEPT = _path(
    "KN_LIBRARY_CONCEPT",
    str(HOME / "Code/ai-workspace/codegraph/library/library_concept.py"),
    default=str(KN_HOME / "bin/library_concept.py"),
)
STATE_FILE = _path(
    "KN_STATE_FILE",
    str(HOME / "Code/ai-workspace/codegraph/state.json"),
    default=str(KN_HOME / "state.json"),
)
MANIFEST = _path(
    "KN_MANIFEST",
    str(HOME / ".graphify/global-manifest.json"),
    default=str(KN_HOME / "global-manifest.json"),
)
GLOBAL_GRAPH = _path(
    "KN_GLOBAL_GRAPH",
    str(HOME / ".graphify/global-graph.json"),
    default=str(KN_HOME / "global-graph.json"),
)

PG_CONTAINER = os.environ.get("KN_PG_CONTAINER", "groundwork-postgres")
PG_USER = os.environ.get("KN_PG_USER", "groundwork")
PG_DB = os.environ.get("KN_PG_DB", "groundwork")
FACTS_TABLE = os.environ.get("KN_FACTS_TABLE", "mem0")

MEMORY_DIR = Path(os.environ.get("KN_MEMORY_DIR", str(HERE / "memory"))).expanduser()

CONNECT_TIMEOUT = float(os.environ.get("KN_CONNECT_TIMEOUT", "15"))
CALL_TIMEOUT = float(os.environ.get("KN_CALL_TIMEOUT", "120"))
LONG_TIMEOUT = float(os.environ.get("KN_LONG_TIMEOUT", "600"))

INSTRUCTIONS = """\
Knowledge navigation (single endpoint). Use the code graph to orient and to \
measure blast radius, then grep/read to verify exact lines and dynamic \
references: the graph is a map, never the truth.

- Before editing shared code: call kn_affected(symbol, depth=2) and read every \
file:line it returns. For cross-repo impact pass repo or use the global graph.
- To find where to start: query_graph(question); to inspect a symbol: get_node; \
to see structure: get_neighbors / get_community / god_nodes.
- For decisions, conventions and documents: recall_project(question) (cited \
file:line); read_project_source(path) reads the original source. pack(question, \
budget) builds a bounded context package.
- kn_status reports the health and freshness of every store. If the code graph \
is stale after edits: kn_refresh(scope="local"); for cross-repo freshness: \
kn_refresh(scope="global") or wait for the 04:17 sweep.
- Documents and personal knowledge: kn_docs_search(query, collections) searches \
the local library (math, study, courses) and personal folders with path:page \
citations; kn_docs_read(path, page) returns the original text. Results marked \
sensitivity="personal" are private: prefer a local model (Hermes/vLLM/Ollama) \
and do not send them to cloud providers without a reason.
- Code and library retrieval: code_search(query), code_callers(symbol), \
library_search(query), library_concept(query) return JSON with path:line or \
path:page citations. Use them before grepping when you need the best candidates.
- Edges are EXTRACTED or INFERRED: treat INFERRED as a lead to verify with grep.
"""

PR_TOOLS = {"list_prs", "get_pr_impact", "triage_prs"}

OPTIONAL_TOOLS = {
    "code_search": SEMANTIC_QUERY,
    "code_callers": SEMANTIC_QUERY,
    "library_search": LIBRARY_QUERY,
    "library_concept": LIBRARY_CONCEPT,
}

META_TOOLS = [
    {
        "name": "kn_status",
        "description": (
            "Health and freshness of the single knowledge-navigation endpoint: "
            "code-graph upstream (connected + stats), memory upstream (projects), "
            "global graph size/mtime, last sweep, local graph for the current "
            "directory. Call this first when tools fail or results look stale."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "kn_search",
        "description": (
            "Unified retrieval across the code graph, reviewed memory, the "
            "document library (math/study/personal) and durable facts. Uses the "
            "local repo graph when inside a project (otherwise the global), "
            "recall_project, kn_docs and pgvector in parallel, returning "
            "labelled sections with citations. Use for open questions "
            "('how does X work here', 'what did we decide about Y', 'where is "
            "the theorem/paper about Z')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language question or identifiers"},
                "max_tokens": {"type": "integer", "default": 3000, "description": "Budget per section"},
                "repo": {"type": "string", "description": "Optional Graphicole project (id or name) for the memory section"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kn_affected",
        "description": (
            "Blast radius: reverse traversal of the dependency graph to find what "
            "is impacted by a symbol. Before refactors/renames/deletions. "
            "Auto-selects the nearest local graph, otherwise the global graph; "
            "pass repo to force a project's graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Symbol/node label, e.g. 'extract()' or 'RateLimiter'"},
                "depth": {"type": "integer", "default": 2, "description": "Reverse traversal depth"},
                "relation": {"type": "string", "description": "Filter by edge relation, e.g. 'calls'"},
                "repo": {"type": "string", "description": "Absolute path of a project whose local graph to use"},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kn_facts",
        "description": (
            "Search the durable facts stored in pgvector by the Hermes memory "
            "provider (the operational memory: rules, pipelines, decisions). "
            "Read-only, ranked by full-text relevance and trust score, with "
            "timestamps. Use it together with recall_project: facts are short "
            "assertions, recall_project gives cited sources."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language query"},
                "limit": {"type": "integer", "default": 8, "description": "Max facts to return"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kn_docs_search",
        "description": (
            "Search the local document corpus: the math/study library, Master "
            "AIAF and courses (collection 'studio'), personal documents "
            "('personale') and the archive ('archivio'). Hybrid full-text + "
            "semantic (pgvector, local embeddings), deduplicated by file, with "
            "path and page citations. Personal hits are marked sensitivity="
            "'personal': do not send them to cloud models without need."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language question or keywords"},
                "limit": {"type": "integer", "default": 8, "description": "Max distinct documents"},
                "collections": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["studio", "personale", "archivio", "scaricati"]},
                    "description": "Restrict to collections (default: all enabled)",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kn_docs_read",
        "description": (
            "Read the indexed text of a document returned by kn_docs_search, "
            "with page markers. Use it instead of opening the PDF when the "
            "agent has no access to the host filesystem (e.g. Hermes in Docker)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute path returned by kn_docs_search"},
                "page": {"type": "integer", "description": "Optional single page"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kn_docs_status",
        "description": (
            "Coverage of the document index: files discovered, indexed chunks, "
            "embedded chunks, per-collection counts, backed-up/scanned PDFs "
            "waiting for OCR, HNSW index status. Call it when document search "
            "returns nothing or looks stale."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "kn_refresh",
        "description": (
            "Refresh the graph after code changes. scope='local' updates only the "
            "current repo graph (fast, no LLM); scope='global' rebuilds local + "
            "global + Neo4j through sweep.py (slower). Do not call it on a machine "
            "busy with training: sweep.py runs a preflight and refuses."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["local", "global"], "default": "local"},
                "path": {"type": "string", "description": "Project folder (default: current directory)"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "code_search",
        "description": (
            "Search the code graph (14 curated repos, 47k nodes) with the same "
            "router as `kn code`: exact symbols, callers/callees, semantic "
            "questions and community reports. Returns JSON results with `path`, "
            "`line_start`, `line_end` citations."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language question or symbol"},
                "k": {"type": "integer", "default": 10},
                "mode": {"type": "string", "enum": ["hybrid", "vector", "fts", "global"], "default": "hybrid"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "code_callers",
        "description": (
            "Find the functions that call a symbol (incoming `calls` edges) with "
            "path:line citations. Equivalent to `kn code 'quali funzioni chiamano X?'`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Function/class name, e.g. load_config"},
                "k": {"type": "integer", "default": 10},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "library_search",
        "description": (
            "Search the Tier 1 document library (989 canonical docs, HNSW "
            "centroids). Returns documents with `path`, `label`, domain and score. "
            "Use mode='path' to resolve a path/title fragment."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free text or path/title fragment"},
                "k": {"type": "integer", "default": 8},
                "mode": {"type": "string", "enum": ["text", "path"], "default": "text"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "library_concept",
        "description": (
            "Query the Tier 2 concept graph (3,687 entities, 5,099 relations from "
            "6 books). Returns entities, descriptions and relations with "
            "`path:page` provenance. Use mode='entity' for an exact name lookup."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Concept or question"},
                "k": {"type": "integer", "default": 5},
                "mode": {"type": "string", "enum": ["text", "entity"], "default": "text"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _text_result(text: str, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        is_error=is_error,
    )


def _result_text(result: types.CallToolResult) -> str:
    parts: list[str] = []
    for item in result.content or []:
        if isinstance(item, types.TextContent):
            parts.append(item.text)
        else:
            parts.append(f"[{type(item).__name__}]")
    return "\n".join(parts)


def _find_local_graph(start: Path) -> Path | None:
    """Same rule as the `cg` wrapper: nearest ancestor with a local graph."""
    best: Path | None = None
    best_mtime = 0.0
    d = start.resolve()
    while True:
        for candidate in (d / ".graphicle" / "graph.json", d / "graphify-out" / "graph.json"):
            if candidate.is_file():
                m = candidate.stat().st_mtime
                if best is None or m > best_mtime:
                    best, best_mtime = candidate, m
        if best is not None:
            return best
        if d == d.parent:
            return None
        d = d.parent


def _memory_files() -> list[Path]:
    if not MEMORY_DIR.is_dir():
        return []
    return sorted(path for path in MEMORY_DIR.rglob("*.md") if path.is_file())


def _memory_tokens(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9àèéìòù]+", text.lower()) if len(word) > 2}


def _file_memory_search(query: str, limit: int = 5) -> str:
    """Deterministic fallback when Graphicle is not installed."""
    query_tokens = _memory_tokens(query)
    hits: list[tuple[int, Path, str]] = []
    for path in _memory_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        score = len(query_tokens & _memory_tokens(text))
        if score:
            hits.append((score, path, text))
    hits.sort(key=lambda item: -item[0])
    if not hits:
        return "not_found (file memory: no matching note)"
    out = ["File-based memory (fallback) — cite path:line:"]
    for _score, path, text in hits[: max(1, limit)]:
        lines = text.splitlines()
        line_no = 1
        for index, line in enumerate(lines, start=1):
            if query_tokens & _memory_tokens(line):
                line_no = index
                break
        snippet = " ".join(lines[max(0, line_no - 2): line_no + 2]).strip()
        out.append(f"- {path.relative_to(MEMORY_DIR)}:{line_no} — {snippet[:300]}")
    return "\n".join(out)


def _file_memory_list() -> str:
    projects = [
        {"name": path.stem, "path": str(path.relative_to(MEMORY_DIR))}
        for path in _memory_files()
    ]
    return json.dumps({"projects": projects, "source": "file-fallback"}, ensure_ascii=False, indent=2)


def _file_memory_read(ref: str, max_chars: int = 12000) -> str:
    candidate = (MEMORY_DIR / ref).expanduser().resolve()
    root = MEMORY_DIR.resolve()
    if root not in candidate.parents and candidate != root:
        return f"ref outside the memory directory: {ref}"
    if not candidate.is_file():
        return f"not found: {ref}"
    text = candidate.read_text(encoding="utf-8", errors="replace")
    return f"--- {ref} ---\n{text[:max_chars]}"


class Upstream:
    """An MCP upstream that reconnects after transport failures.

    The code-graph service is restarted by sweep.py when the global graph
    changes, so a long-lived agent session must survive that.
    """

    def __init__(self, name: str, connector: Callable[[AsyncExitStack], Awaitable[ClientSession]]):
        self.name = name
        self._connector = connector
        self._stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None
        self.last_error: str | None = None
        self._lock = asyncio.Lock()

    async def connect(self, force: bool = False) -> bool:
        async with self._lock:
            if self.session is not None and not force:
                return True
            await self.close()
            stack = AsyncExitStack()
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    self.session = await self._connector(stack)
                self._stack = stack
                self.last_error = None
                return True
            except Exception as exc:  # noqa: BLE001 - report, never crash the server
                self.last_error = f"{type(exc).__name__}: {exc}"
                try:
                    await stack.aclose()
                except Exception:  # noqa: BLE001
                    pass
                self.session = None
                return False

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:  # noqa: BLE001
                pass
        self._stack = None
        self.session = None

    async def call(self, tool: str, arguments: dict[str, Any], timeout: float = CALL_TIMEOUT) -> types.CallToolResult:
        for attempt in (0, 1):
            if self.session is None and not await self.connect():
                raise RuntimeError(
                    f"upstream '{self.name}' non raggiungibile: {self.last_error}. "
                    f"Diagnostica: `kn doctor` (code graph: systemctl --user status codegraph-mcp)."
                )
            try:
                assert self.session is not None
                return await asyncio.wait_for(self.session.call_tool(tool, arguments), timeout=timeout)
            except asyncio.TimeoutError:
                raise RuntimeError(f"upstream '{self.name}': timeout di {timeout:.0f}s su {tool}") from None
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                await self.connect(force=True)
                if attempt == 1:
                    raise RuntimeError(
                        f"upstream '{self.name}' ha fallito su {tool}: {self.last_error}"
                    ) from None
        raise RuntimeError("unreachable")


async def _connect_http(stack: AsyncExitStack) -> ClientSession:
    read, write = await stack.enter_async_context(streamable_http_client(GRAPH_URL))
    session = await stack.enter_async_context(ClientSession(read, write))
    await session.initialize()
    return session


async def _connect_graphicle(stack: AsyncExitStack) -> ClientSession:
    params = StdioServerParameters(
        command=str(GRAPHICLE),
        args=["mcp", "--workspace", "--tools", "memory"],
    )
    read, write = await stack.enter_async_context(stdio_client(params))
    session = await stack.enter_async_context(ClientSession(read, write))
    await session.initialize()
    return session


GRAPH = Upstream("code-graph", _connect_http)
MEMORY = Upstream("graphicle-memory", _connect_graphicle)


def _load_tool_defs() -> dict[str, dict[str, Any]]:
    data = json.loads(TOOLS_JSON.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for group, label in (("graph", "[code graph] "), ("memory", "[knowledge/memory] ")):
        for tool in data.get(group, []):
            if tool["name"] in PR_TOOLS:
                continue
            out[tool["name"]] = {
                "name": tool["name"],
                "description": label + (tool.get("description") or ""),
                "input_schema": tool.get("input_schema") or {"type": "object", "properties": {}},
                "group": group,
            }
    return out


TOOL_DEFS = _load_tool_defs()


async def _kn_status() -> str:
    now = time.time()
    local = _find_local_graph(Path.cwd())
    info: dict[str, Any] = {
        "endpoint": "kn-mcp v1",
        "cwd": str(Path.cwd()),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "code_graph": {
            "upstream": GRAPH_URL,
            "connected": GRAPH.session is not None,
            "last_error": GRAPH.last_error,
        },
        "memory": {
            "upstream": f"{GRAPHICLE} mcp --workspace --tools memory",
            "connected": MEMORY.session is not None,
            "last_error": MEMORY.last_error,
            "fallback": None if GRAPHICLE.is_file() else "file",
            "file_notes": len(_memory_files()) if not GRAPHICLE.is_file() else None,
            "pgvector_facts": _pg_count(),
        },
        "global_graph": {
            "path": str(GLOBAL_GRAPH),
            "exists": GLOBAL_GRAPH.is_file(),
            "size_mb": round(GLOBAL_GRAPH.stat().st_size / 1e6, 1) if GLOBAL_GRAPH.is_file() else None,
            "mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(GLOBAL_GRAPH.stat().st_mtime))
            if GLOBAL_GRAPH.is_file()
            else None,
            "age_hours": round((now - GLOBAL_GRAPH.stat().st_mtime) / 3600, 1) if GLOBAL_GRAPH.is_file() else None,
        },
        "local_graph": str(local) if local else None,
        "repos": None,
        "last_sweep": None,
        "documents": _docs_summary(),
    }
    if MANIFEST.is_file():
        try:
            repos = json.loads(MANIFEST.read_text()).get("repos") or {}
            info["repos"] = len(repos)
        except Exception:  # noqa: BLE001
            pass
    if STATE_FILE.is_file():
        info["last_sweep"] = time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(STATE_FILE.stat().st_mtime)
        )
    if not await GRAPH.connect():
        info["code_graph"]["connected"] = False
    else:
        info["code_graph"]["connected"] = True
        try:
            stats = await GRAPH.call("graph_stats", {}, timeout=20)
            info["code_graph"]["stats"] = _result_text(stats).strip()
        except Exception as exc:  # noqa: BLE001
            info["code_graph"]["stats_error"] = str(exc)
    if not await MEMORY.connect():
        info["memory"]["connected"] = False
    else:
        info["memory"]["connected"] = True
        try:
            projects = await MEMORY.call("list_projects", {}, timeout=20)
            payload = json.loads(_result_text(projects))
            names = [p.get("name") for p in payload.get("projects", [])]
            info["memory"]["projects"] = names
            info["memory"]["project_count"] = len(names)
        except Exception as exc:  # noqa: BLE001
            info["memory"]["projects_error"] = str(exc)
    return json.dumps(info, ensure_ascii=False, indent=2)


async def _kn_search(query: str, max_tokens: int = 3000, repo: str | None = None) -> str:
    async def code() -> str:
        local = _find_local_graph(Path.cwd())
        if local is not None:
            def _local_query() -> str:
                proc = subprocess.run(
                    [str(GRAPHIFY), "query", query, "--graph", str(local), "--budget", str(max_tokens)],
                    capture_output=True, text=True, timeout=CALL_TIMEOUT,
                )
                return (proc.stdout or proc.stderr or "").strip()
            try:
                return f"(local graph: {local})\n" + await asyncio.to_thread(_local_query)
            except Exception as exc:  # noqa: BLE001
                return f"[local graph failed] {exc}"
        try:
            result = await GRAPH.call(
                "query_graph", {"question": query, "depth": 3, "token_budget": max_tokens}
            )
            return _result_text(result)
        except Exception as exc:  # noqa: BLE001
            return f"[code graph unavailable] {exc}"

    async def memory() -> str:
        args: dict[str, Any] = {"question": query, "max_tokens": max_tokens}
        if repo:
            args["repo"] = repo
        try:
            result = await MEMORY.call("recall_project", args)
            return _result_text(result)
        except Exception as exc:  # noqa: BLE001
            return f"[memory unavailable] {exc}"

    async def docs() -> str:
        try:
            payload = await asyncio.to_thread(
                _docs_json, ["search", query, "--limit", "5"], 120
            )
            lines = []
            for hit in payload.get("hits", []):
                page = f" p.{hit['page']}" if hit.get("page") else ""
                lines.append(
                    f"- [{hit['collection']}/{hit['sensitivity']}]{page} {hit['path']}\n"
                    f"  {hit['snippet'][:400]}"
                )
            if payload.get("warning"):
                lines.append("\n" + payload["warning"])
            return "\n".join(lines) or "nessun documento pertinente"
        except Exception as exc:  # noqa: BLE001
            return f"[document index unavailable] {exc}"

    code_text, mem_text, docs_text = await asyncio.gather(code(), memory(), docs())
    facts_text = await asyncio.to_thread(_pg_facts, query, 6)
    return (
        f"## Code graph\n\n{code_text}\n\n"
        f"## Memory & documents (reviewed)\n\n{mem_text}\n\n"
        f"## Documents (library + personal)\n\n{docs_text}\n\n"
        f"## Facts (pgvector)\n\n{facts_text}"
    )


def _kn_affected(symbol: str, depth: int = 2, relation: str | None = None, repo: str | None = None) -> str:
    if repo:
        graph = _find_local_graph(Path(repo))
        if graph is None:
            return f"nessun grafo locale sotto {repo} (.graphicle/graph.json o graphify-out/graph.json)"
    else:
        graph = _find_local_graph(Path.cwd()) or GLOBAL_GRAPH
    if not graph.is_file():
        return f"grafo non trovato: {graph}"
    cmd = [str(GRAPHIFY), "affected", symbol, "--graph", str(graph), "--depth", str(depth)]
    if relation:
        cmd += ["--relation", relation]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=CALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"timeout ({CALL_TIMEOUT:.0f}s) su {graph}"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode not in (0, 3):
        return f"affected ha fallito (exit {proc.returncode})\n{err or out}"
    head = f"graph: {graph}\n"
    return head + (out or err or "nessun risultato")


def _docs_json(args: list[str], timeout: int = 180) -> dict:
    proc = subprocess.run(
        [sys.executable, str(DOCS_INDEX), *args, "--json"],
        capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:400])
    return json.loads(proc.stdout)


def _script_json(script: Path, args: list[str], timeout: int = 180) -> Any:
    """Run a codegraph CLI script that supports --json and parse its output."""
    proc = subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:800])
    return json.loads(proc.stdout)


def _docs_summary() -> dict:
    try:
        data = _docs_json(["status"], timeout=60)
        totals = data.get("chunks") or {}
        rows = data.get("collections") or []
        return {
            "discovered_files": data.get("discovered_files"),
            "chunks": totals.get("chunks"),
            "embedded": totals.get("embedded"),
            "db_size": totals.get("size"),
            "hnsw_index": data.get("hnsw_index"),
            "collections": rows,
            "needs_ocr": sum(int(r.get("no_text") or 0) for r in rows),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _pg_count() -> int | None:
    try:
        proc = subprocess.run(
            ["docker", "exec", PG_CONTAINER, "psql", "-U", PG_USER, "-d", PG_DB,
             "-tAc", f"SELECT count(*) FROM {FACTS_TABLE}"],
            capture_output=True, text=True, timeout=10,
        )
        value = (proc.stdout or "").strip()
        return int(value) if proc.returncode == 0 and value.isdigit() else None
    except Exception:  # noqa: BLE001
        return None


def _pg_facts(query: str, limit: int = 8) -> str:
    q = query.replace("'", "''")
    sql = (
        "WITH q AS (SELECT websearch_to_tsquery('simple', '" + q + "') AS tsq) "
        "SELECT payload->>'data' AS fact, "
        "(payload->>'trust_score')::float8 AS trust, "
        "payload->>'updated_at' AS updated_at, "
        "payload->>'agent_id' AS agent_id, "
        "coalesce(payload->>'attributed_to','') AS attributed_to, "
        "ts_rank(to_tsvector('simple', coalesce(payload->>'text_lemmatized', payload->>'data')), q.tsq) AS rank "
        f"FROM {FACTS_TABLE}, q "
        "WHERE to_tsvector('simple', coalesce(payload->>'text_lemmatized', payload->>'data')) @@ q.tsq "
        "ORDER BY rank DESC, trust DESC NULLS LAST, updated_at DESC NULLS LAST "
        f"LIMIT {max(1, min(int(limit), 50))};"
    )
    try:
        proc = subprocess.run(
            ["docker", "exec", PG_CONTAINER, "psql", "-U", PG_USER, "-d", PG_DB,
             "-tAF", "\t", "-c", sql],
            capture_output=True, text=True, timeout=20,
        )
    except Exception as exc:  # noqa: BLE001
        return f"[pgvector unavailable] {type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        return f"[pgvector query failed] {(proc.stderr or proc.stdout).strip()[:300]}"
    rows = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if not rows:
        return f"no relevant facts (table {FACTS_TABLE})"
    out = ["Facts from pgvector — read-only, ranked by relevance + trust:"]
    for line in rows:
        parts = line.split("\t")
        fact = parts[0] if parts else line
        trust = parts[1] if len(parts) > 1 else "?"
        updated = parts[2] if len(parts) > 2 else "?"
        agent = parts[3] if len(parts) > 3 else "?"
        out.append(f"- [{updated}] trust={trust} agent={agent}: {fact}")
    return "\n".join(out)


def _tag_for_path(target: Path) -> str:
    """Keep the tag already used in the global manifest (do not duplicate repos)."""
    if not MANIFEST.is_file():
        return target.name
    try:
        repos = json.loads(MANIFEST.read_text(encoding="utf-8")).get("repos") or {}
    except Exception:  # noqa: BLE001
        return target.name
    for tag, payload in repos.items():
        source = (payload or {}).get("source_path") if isinstance(payload, dict) else payload
        if not source:
            continue
        source_path = Path(source)
        for parent in (source_path.parent.parent, source_path.parent):
            if parent.resolve() == target:
                return tag
    return target.name


def _kn_refresh(scope: str = "local", path: str | None = None) -> str:
    target = Path(path).expanduser().resolve() if path else Path.cwd().resolve()
    if not target.is_dir():
        return f"directory inesistente: {target}"
    if scope == "local":
        cmd = [str(GRAPHIFY), "update", str(target)]
        timeout = LONG_TIMEOUT
    else:
        # sweep.py is stdlib-only: run it with a plain python3 when available.
        plain = "/usr/bin/python3"
        cmd = [plain if Path(plain).is_file() else "python3", str(SWEEP), "--path", str(target), "--tag", _tag_for_path(target)]
        timeout = LONG_TIMEOUT
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"timeout ({timeout:.0f}s): {target}"
    tail = "\n".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()[-25:])
    status = "ok" if proc.returncode == 0 else f"exit {proc.returncode}"
    return f"{status} · {scope} · {target}\n{tail}"


async def on_list_tools(ctx, params):  # noqa: ARG001
    tools = [
        types.Tool(**meta)
        for meta in META_TOOLS
        if meta["name"] not in OPTIONAL_TOOLS or OPTIONAL_TOOLS[meta["name"]].is_file()
    ]
    for definition in TOOL_DEFS.values():
        tools.append(
            types.Tool(
                name=definition["name"],
                description=definition["description"],
                input_schema=definition["input_schema"],
            )
        )
    return types.ListToolsResult(tools=tools)


async def on_call_tool(ctx, params):  # noqa: ARG001
    name = params.name
    arguments = dict(params.arguments or {})
    optional_script = OPTIONAL_TOOLS.get(name)
    if optional_script is not None and not optional_script.is_file():
        return _text_result(
            f"[{name} not configured] set the matching KN_* variable to an existing "
            f"script (expected {optional_script})",
            True,
        )
    if name in {"recall_project", "read_project_source", "list_projects"}:
        if GRAPHICLE.is_file():
            try:
                return await MEMORY.call(name, arguments)
            except Exception:  # noqa: BLE001 - fall back to the file memory
                pass
        if name == "list_projects":
            return _text_result(_file_memory_list())
        if name == "read_project_source":
            ref = str(arguments.get("path") or arguments.get("source_id") or "")
            return _text_result(_file_memory_read(ref))
        return _text_result(_file_memory_search(str(arguments.get("question") or "")))
    try:
        if name == "kn_status":
            return _text_result(await _kn_status())
        if name == "kn_search":
            query = arguments.get("query")
            if not query:
                return _text_result("kn_search: 'query' obbligatorio", True)
            return _text_result(
                await _kn_search(
                    query,
                    int(arguments.get("max_tokens", 3000)),
                    arguments.get("repo"),
                )
            )
        if name == "kn_affected":
            symbol = arguments.get("symbol")
            if not symbol:
                return _text_result("kn_affected: 'symbol' obbligatorio", True)
            text = await asyncio.to_thread(
                _kn_affected,
                symbol,
                int(arguments.get("depth", 2)),
                arguments.get("relation"),
                arguments.get("repo"),
            )
            return _text_result(text, text.startswith(("grafo non trovato", "timeout", "affected ha fallito")))
        if name == "kn_docs_status":
            data = await asyncio.to_thread(_docs_json, ["status"], 60)
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "kn_docs_search":
            query = arguments.get("query")
            if not query:
                return _text_result("kn_docs_search: 'query' obbligatorio", True)
            cmd = ["search", query, "--limit", str(int(arguments.get("limit", 8)))]
            collections = arguments.get("collections") or []
            if collections:
                cmd += ["--collection", ",".join(collections)]
            data = await asyncio.to_thread(_docs_json, cmd, 120)
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "kn_docs_read":
            path = arguments.get("path")
            if not path:
                return _text_result("kn_docs_read: 'path' obbligatorio", True)
            cmd = ["read", path, "--max-chars", str(int(arguments.get("max_chars", 12000)))]
            if arguments.get("page") is not None:
                cmd += ["--page", str(int(arguments["page"]))]
            data = await asyncio.to_thread(_docs_json, cmd, 60)
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "kn_facts":
            query = arguments.get("query")
            if not query:
                return _text_result("kn_facts: 'query' obbligatorio", True)
            text = await asyncio.to_thread(_pg_facts, query, int(arguments.get("limit", 8)))
            return _text_result(text, text.startswith("[pgvector"))
        if name == "kn_refresh":
            text = await asyncio.to_thread(
                _kn_refresh,
                arguments.get("scope", "local"),
                arguments.get("path"),
            )
            return _text_result(text, not text.startswith("ok"))
        if name == "code_search":
            query = arguments.get("query")
            if not query:
                return _text_result("code_search: 'query' obbligatorio", True)
            data = await asyncio.to_thread(
                _script_json, SEMANTIC_QUERY,
                [query, "--mode", str(arguments.get("mode", "hybrid")),
                 "--k", str(int(arguments.get("k", 10))), "--json"],
                300,
            )
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "code_callers":
            symbol = arguments.get("symbol")
            if not symbol:
                return _text_result("code_callers: 'symbol' obbligatorio", True)
            question = f"Quali funzioni chiamano `{symbol}`?"
            data = await asyncio.to_thread(
                _script_json, SEMANTIC_QUERY,
                [question, "--mode", "hybrid",
                 "--k", str(int(arguments.get("k", 10))), "--json"],
                300,
            )
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "library_search":
            query = arguments.get("query")
            if not query:
                return _text_result("library_search: 'query' obbligatorio", True)
            flag = "--path" if arguments.get("mode") == "path" else "--text"
            data = await asyncio.to_thread(
                _script_json, LIBRARY_QUERY,
                [flag, query, "--k", str(int(arguments.get("k", 8))), "--json"],
                180,
            )
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        if name == "library_concept":
            query = arguments.get("query")
            if not query:
                return _text_result("library_concept: 'query' obbligatorio", True)
            flag = "--entity" if arguments.get("mode") == "entity" else "--text"
            data = await asyncio.to_thread(
                _script_json, LIBRARY_CONCEPT,
                [flag, query, "--k", str(int(arguments.get("k", 5))), "--json"],
                180,
            )
            return _text_result(json.dumps(data, ensure_ascii=False, indent=2))
        definition = TOOL_DEFS.get(name)
        if definition is None:
            return _text_result(f"tool sconosciuto: {name}", True)
        upstream = GRAPH if definition["group"] == "graph" else MEMORY
        timeout = LONG_TIMEOUT if name == "pack" else CALL_TIMEOUT
        return await upstream.call(name, arguments, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return _text_result(f"{name}: {type(exc).__name__}: {exc}", True)


async def amain() -> None:
    await asyncio.gather(GRAPH.connect(), MEMORY.connect())
    server = Server(
        "knowledge-navigation",
        version="1.2.0",
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )
    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await GRAPH.close()
        await MEMORY.close()


async def _status_and_close() -> str:
    try:
        return await _kn_status()
    finally:
        await GRAPH.close()
        await MEMORY.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="kn-mcp — single MCP endpoint for knowledge navigation")
    parser.add_argument("--manifest", action="store_true", help="print the tool manifest and exit")
    parser.add_argument("--status", action="store_true", help="print status and exit")
    args = parser.parse_args()
    if args.manifest:
        print(json.dumps({"server": "knowledge-navigation", "version": "1.2.0", "tools": [t["name"] for t in META_TOOLS] + list(TOOL_DEFS)}, indent=2))
        return
    if args.status:
        print(asyncio.run(_status_and_close()), flush=True)
        return
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
