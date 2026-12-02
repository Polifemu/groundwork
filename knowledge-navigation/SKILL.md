---
name: knowledge-navigation
description: Navigate code AND personal knowledge through the single MCP endpoint `knowledge-navigation` (kn-mcp) — global/local code graphs, reviewed memory and sources, facts, and the full document library (math, study, courses, personal files, archive). Use when exploring an unfamiliar codebase, tracing who calls/uses what, assessing blast radius before a change, looking up decisions/conventions, finding a theorem/definition/paper in the library, or reading a personal document with citations. Trigger words and intents: blast radius, chi chiama, chi usa, cosa si rompe, impatto di una modifica, dipendenze, callers, dependents, cross-repo, safe refactoring, navigate codebase, dove viene usato, cosa abbiamo deciso, memoria, contesto, biblioteca, libreria, libro, paper, teorema, definizione, appunti, dispensa, documento personale, CV.
---

# Knowledge navigation (un solo endpoint, grafo + grep)

Ogni codebase ha un grafo locale (`.graphicle/graph.json` o `graphify-out/graph.json`),
c'è un grafo globale cross-repo (`~/.kn/global-graph.json` o
`~/.graphify/global-graph.json`) e c'è la memoria revisionata del workspace
(Graphicle, con sorgenti citabili). Tutto è raggiungibile da **un solo endpoint
MCP**: `knowledge-navigation` (gateway `kn-mcp`).

Il grafo è la mappa: veloce per orientarsi, vedere struttura e blast radius.
grep/read/glob sono la verità: righe esatte, match reali, riferimenti dinamici.
**Usali insieme, mai il grafo al posto di grep.**

- Grafo prima per la struttura: cosa esiste, chi chiama chi, cono d'impatto.
- grep/read subito dopo, per confermare sulle righe e cogliere ciò che l'AST perde.
- Mai affermare esistenza o impatto basandosi solo sul grafo: cita righe verificate.

## Tabella decisionale

| Domanda | Tool |
|---|---|
| "Da dove inizio in questa repo?" | `kn_status`, poi `query_graph` |
| "Cosa fa X?" | `get_node` / `kn explain "X"`, poi leggi file:riga |
| "Chi chiama / chi usa X?" | `kn_affected "X" --depth 2` (blast radius) |
| "Come si collegano A e B?" | `shortest_path` / `kn path A B` (poi grep agli estremi) |
| "Cosa abbiamo deciso su Y?" | `recall_project(question)` (evidenze citate) + `kn_facts(question)` (fatti durevoli) |
| "Dove sta la definizione/il teorema/il paper su X?" | `kn_docs_search(query)` (biblioteca/studio, `path:pagina`) |
| "Leggimi quel documento/PDF" | `kn_docs_read(path, page)` (funziona anche senza filesystem) |
| "Cosa c'è nei miei documenti personali?" | `kn_docs_search(query, collections=["personale"])` — dati sensibili |
| "Mostrami il sorgente citato" | `read_project_source(path)` |
| "Mi serve un pacchetto di contesto" | `pack(question, budget)` |
| "È tutto aggiornato?" | `kn_status`; poi `kn_refresh` |
| Match esatti, stringhe, config, riferimenti dinamici | grep/glob (il grafo può perderli) |

## Blast radius prima di modificare (obbligatorio)

1. Localizza il simbolo: `get_node(label)` o `kn explain "<simbolo>"`.
2. Dipendenze inverse: `kn_affected(symbol, depth=2)` — solo chiamate:
   `relation="calls"`. Per l'impatto cross-repo passa `repo` o usa il globale.
3. Leggi **ogni** hit (`file:linea`) con read/grep prima di modificare: il grafo dà
   la lista, il sorgente dà la verità.
4. grep per ciò che l'AST non vede: import costruiti a stringa, reflection, chiavi
   di config, shell/CI, template, consumatori esterni.
5. Modifica. Poi aggiorna il grafo: `kn_refresh(scope="local")` (o `kn refresh`).
   Per la freschezza cross-repo: `kn refresh --global` (sweep con preflight).

## Tool MCP (endpoint unico `knowledge-navigation`)

Grafo codice: `query_graph`, `get_node`, `get_neighbors`, `get_community`,
`god_nodes`, `graph_stats`, `shortest_path`, `kn_affected`.

Memoria e conoscenza: `recall_project`, `read_project_source`, `list_projects`, `pack`, `kn_facts` (fatti pgvector con trust e data).

Documenti: `kn_docs_search` (biblioteca, studio, personale, archivio: ibrido
full-text + semantico, citazioni `path:pagina`), `kn_docs_read` (testo originale,
con marker di pagina), `kn_docs_status` (copertura, coda OCR, HNSW).

Meta: `kn_status` (salute/freschezza), `kn_search` (grafo+memoria+fatti in
parallelo), `kn_refresh` (locale/globale).

## CLI equivalente

```bash
kn status
kn search "domanda"                 # grafo + memoria
kn recall "domanda"                 # evidenze citate
kn facts "domanda"                  # fatti durevoli da pgvector
kn docs search "domanda"           # biblioteca + studio + personale
kn docs read /percorso/doc.pdf      # testo indicizzato (pagina per pagina)
kn docs status                      # copertura e coda OCR
kn query "domanda"                  # BFS locale (o globale)
kn explain "RateLimiter"
kn affected "extract()" --depth 2
kn path "UserService" "DatabasePool"
kn god-nodes --top 10
kn refresh [--global]
kn doctor [--full]
```

`kn` e `cg` selezionano il grafo: il più vicino antenato con `.graphicle/graph.json`
o `graphify-out/graph.json` (vince il più recente), altrimenti il globale.
`cg` resta disponibile come alias storico; il riferimento è `kn`.

## Caveat

- Edge `EXTRACTED` (nel sorgente) vs `INFERRED` (dedotto) vs `AMBIGUOUS`: tratta
  `INFERRED` come pista da verificare.
- File con errori di sintassi estraggono parzialmente; i linguaggi dinamici e il
  dispatch a stringa sotto-riportano. Per questo grep resta nel giro.
- Nel grafo globale i nodi sono `repo::simbolo`; nel locale sono id semplici.
  Preferisci il locale dentro la repo, il globale per il cross-repo.
- Il grafo si aggiorna con lo sweep giornaliero (04:17) e su richiesta con
  `kn refresh`; Neo4j viene riconciliato dopo ogni push.
- Se `kn_status` dice che un upstream è giù: `kn doctor`, poi riavvia la sessione.
- I risultati `sensitivity="personal"` sono privati: non passarli a modelli cloud
  senza necessità; per quei dati preferisci Hermes/vLLM/Ollama in locale.
- I PDF scansionati senza text layer non compaiono nella ricerca: sono nella
  coda OCR (`kn docs status`); l'OCR è locale e va lanciato a parte.
