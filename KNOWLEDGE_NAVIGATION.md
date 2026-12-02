# Knowledge navigation — riferimento unico

> Groundwork espone **un solo punto di ingresso** per la navigazione di codice e
> conoscenza: il server MCP `knowledge-navigation` (`kn-mcp`) e la CLI `kn`.
> Nessun agente — presente o futuro — va collegato direttamente a Graphify,
> Graphicle, Neo4j o pgvector: si aggiunge la voce MCP `kn` e si legge questo file.

## Cosa serve

| Dominio | Cosa contiene | Come si interroga |
|---|---|---|
| **Code graph** | Grafo globale cross-repo + grafo locale per repo: simboli, call, dipendenze, community | `query_graph`, `get_node`, `get_neighbors`, `get_community`, `god_nodes`, `graph_stats`, `shortest_path`, `kn_affected`, `code_search`, `code_callers` |
| **Knowledge / memoria** | Memoria revisionata e sorgenti citabili del workspace + fatti durevoli in pgvector; fallback file-based su `memory/` se Graphicle non è installato | `recall_project`, `read_project_source`, `list_projects`, `pack`, `kn_facts` |
| **Documenti** | I tuoi documenti: PDF, note, corsi, codice; testo estratto + embedding locali, citazioni `path:pagina` | `kn_docs_search`, `kn_docs_read`, `kn_docs_status` |
| **Biblioteca Tier 1/2** | Documenti canonici + concetti e relazioni dai libri Tier 2; citazioni `path` e `path:pagina` | `library_search`, `library_concept` |
| **Meta** | Stato e freschezza di tutti gli store; ricerca unificata (grafo + memoria + fatti); refresh | `kn_status`, `kn_search`, `kn_facts`, `kn_refresh` |

Il grafo del codice è la **mappa** (orientamento, dipendenze, blast radius);
grep/read/glob sono la **verità di terra** (righe esatte, riferimenti dinamici).
Mai il grafo al posto di grep: prima il grafo, poi la verifica sulle righe.

## Codice e biblioteca (MCP)

I quattro tool restituiscono JSON con citazioni verificabili:

- `code_search(query, k=10, mode="hybrid")` — stesso router di `kn code`:
  simboli esatti, callers/callees, domande semantiche, community report.
  Ogni risultato ha `path`, `line_start`, `line_end`.
- `code_callers(symbol, k=10)` — funzioni che chiamano `symbol` (archi `calls`
  entranti), con `path:line`.
- `library_search(query, k=8, mode="text"|"path")` — Tier 1: documenti simili,
  con `path`, `label`, `domain`, `score`.
- `library_concept(query, k=5, mode="text"|"entity")` — Tier 2: entità,
  descrizioni e relazioni con provenienza `path:page`.

Esempio: `code_callers(symbol="load_config")` restituisce i caller con
`docs_index.py:589-645`; `library_concept(query="lemma di Yoneda")` restituisce
`Yoneda embedding` con le relazioni citate da Riehl.

## Regole operative

1. **Prima di modificare codice condiviso**: `kn_affected(symbol, depth=2)` e leggi
   ogni `file:linea` restituito con read/grep. Per l'impatto cross-repo passa
   `repo` o usa il grafo globale.
2. **Per orientarti**: `query_graph(question)`; per un simbolo `get_node(label)`;
   per la struttura `get_neighbors`, `get_community`, `god_nodes`.
3. **Per decisioni, convenzioni, documenti**: `recall_project(question)` (evidenze
   citate `file:linea`), `read_project_source(path)` per il sorgente originale,
   `pack(question, budget)` per un pacchetto di contesto limitato. Per regole e
   fatti operativi durevoli: `kn_facts(query)` (pgvector, read-only, con trust e
   data). Per la conoscenza documentale (libri, appunti, corsi, documenti
   personali): `kn_docs_search(query)` con citazioni `path:pagina` e
   `kn_docs_read(path, page)` per il testo originale. I risultati con
   `sensitivity="personal"` sono privati: preferisci un modello locale
   (Hermes/vLLM/Ollama) e non inviarli a provider cloud senza necessità.
4. **Dopo modifiche al codice**: `kn_refresh(scope="local")` aggiorna il grafo del
   repo (veloce, senza LLM). Per la freschezza cross-repo: `kn_refresh(scope="global")`
   (esegue lo sweep con preflight) oppure attendi lo sweep giornaliero delle 04:17.
5. **Gli edge hanno confidenza**: `EXTRACTED` è nel sorgente, `INFERRED` è dedotto.
   Tratta `INFERRED` come pista da verificare, non come fatto.
6. **Se un tool manca o fallisce**: `kn doctor`, poi riavvia la sessione dell'agente.

## Comandi (umani e script)

```bash
kn status                 # grafo + memoria + freschezza
kn doctor [--full]        # store, servizi, cablaggio di ogni agente
kn agents                 # matrice agente x capacita'
kn search "domanda"       # grafo codice + memoria insieme
kn recall "domanda"       # evidenze citate dalla memoria
kn facts "domanda"        # fatti durevoli da pgvector
kn docs search "domanda"  # documenti indicizzati (path:pagina)
kn docs read <path>       # testo originale indicizzato
kn docs status            # copertura, coda OCR, indice HNSW
kn query "domanda"        # BFS sul grafo locale (o globale)
kn explain "Simbolo"
kn affected "Simbolo" --depth 2
kn path A B
kn god-nodes --top 10
kn refresh [--global]     # locale, oppure locale+globale+Neo4j
kn onboard /percorso/repo # nuovo codebase in tutti i layer
```

Equivalenti MCP: gli stessi nomi senza prefisso `kn` sono esposti dal server
`knowledge-navigation`; `kn affected` corrisponde a `kn_affected` (non esiste
nell'upstream grafo, è implementato dal gateway).

## Installare un agente nuovo (presente o futuro)

Serve solo un client MCP con transport stdio:

```json
{
  "mcp": {
    "kn": {
      "type": "local",
      "command": ["/absolute/path/to/groundwork/.venv/bin/python",
                  "/absolute/path/to/groundwork/kn_mcp.py"],
      "enabled": true,
      "timeout": 120000
    }
  }
}
```

Poi includi questo file nelle istruzioni dell'agente e collega la skill:

```bash
kn install <agente>       # opencode | claude | codex | hermes | gemini | harness2 | agents
kn install                # tutti quelli rilevati
kn doctor                 # verifica
```

L'installer è idempotente e fa un backup `.bak.<timestamp>` di ogni file toccato.
Per agenti non supportati: `kn install` stampa il blocco JSON da copiare.

## Architettura (perche' un gateway)

```
agenti ──MCP stdio──► kn-mcp ──HTTP──► codegraph (:8095, grafo globale)
                      │      ├──stdio──► graphicle mcp (memoria + sorgenti)
                      │      ├──► Postgres kn_docs (documenti + pgvector/FTS)
                      │      └──► Postgres mem0 (fatti Hermes)
                      └── CLI/subprocess ──► cg / graphicle graph / sweep.py
```

- Gli store restano separati (grafo JSON, Graphicole, Neo4j, pgvector): il gateway
  unifica l'**accesso**, non i dati.
- Aggiungere uno store (es. Neo4j) = aggiornare `kn_mcp.py`; **zero modifiche agli
  agenti**.
- Se un upstream è giù, il gateway degrada: gli altri tool continuano a funzionare
  e `kn_status` riporta l'errore.

## Limiti noti

- Il grafo globale è servito da `codegraph-mcp` (systemd utente); se è spento,
  `kn status` lo dice e i tool del grafo falliscono con un errore chiaro.
- Il memory store Graphicole ha un limite di **8 progetti** per workspace; gli
  altri codebase sono coperti dal grafo codice (locale+globale) ma non dalla
  memoria revisionata.
- Neo4j (analytics, Graph RAG, sessioni) non è ancora esposto come tool MCP: è
  raggiungibile via `docker exec`/Cypher e dalla memoria Hermes. Roadmap.
- Il refresh globale passa da `sweep.py` e dal suo preflight: se c'è un training
  attivo si ferma (exit 2) per non saturare la macchina.
- L'indice documenti copre i formati testuali (PDF con testo, MD, DOCX, PPTX,
  XLSX, ODT, EPUB, HTML, note, codice). I PDF scansionati senza testo vanno in
  coda OCR (`kn docs status`); l'OCR è locale via container `deeptutor` e va
  lanciato a parte.
- I dati personali restano su questa macchina (Postgres + Ollama). Se un agente
  usa un modello cloud, i testi recuperati viaggiano verso il provider: filtra
  `collections=["studio"]` o usa Hermes/locale per i dati personali.
- Audio, video e immagini non sono trascritti: l'indice copre i formati testuali
  (PDF con testo, Office, EPUB, HTML, note, codice).

## Riferimenti

- Architettura target: `ARCHITECTURE.md`
- Handoff 14/11/2026 e piano: `SESSION_HANDOFF_2026-11-14.md`
- Riferimento operativo e valutazione: `README.md`, `EVALUATION.md`
- Skill agenti: `knowledge-navigation/SKILL.md`
- Grafi e regola aurea: `~/Code/ai-workspace/codegraph/README.md`
- Salute dello stack: `stack-health`
