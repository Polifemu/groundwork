#!/usr/bin/env python3
"""kn docs — indicizza TUTTA la conoscenza documentale del PC in pgvector + FTS.

Fonti: `docs.json` (biblioteca, Master AIAF, corsi, studio, personale, archivio).
Testo: PDF (pdftotext), DOCX/PPTX/XLSX/ODT (XML interno), EPUB/HTML, note e codice.
Embedding: backend OpenAI-compatibile (vLLM) o Ollama; default nomic-embed-text 768d.
Storage: Postgres `postgres-graphrag`, db `graphrag`, tabelle `kn_docs` e
`kn_docs_files`. Nessun dato esce dalla macchina.

Comandi:
  status                          conteggi, copertura, file da OCR
  scan [--collection X]           elenca i file scoperti (senza indicizzare)
  index [--collection X] [--root N] [--limit N] [--no-embed] [--force]
  finalize                        ANALYZE + indice HNSW
  search "domanda" [--collection studio,personale] [--limit 8] [--json]
  read PATH [--page N] [--max-chars N] [--json]

Solo stdlib. Postgres è raggiunto con `docker exec ... psql` (peer auth locale).
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("KN_DOCS_CONFIG", str(HERE / "docs.json"))).expanduser()
LOG_PATH = Path(os.environ.get("KN_DOCS_LOG", str(HERE / "docs-index.log"))).expanduser()
LOCK_PATH = HERE / ".docs-index.lock"


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, file=sys.stderr, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def sql_lit(value: str | None) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def psql_script(script: str, timeout: int = 600) -> subprocess.CompletedProcess:
    cfg = load_config()["db"]
    cmd = [
        "docker", "exec", "-i", cfg["container"], "psql",
        "-U", cfg["user"], "-d", cfg["database"],
        "-v", "ON_ERROR_STOP=1",
    ]
    return subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout)


def psql_json(sql: str, variables: dict[str, str] | None = None, timeout: int = 120) -> list | dict | None:
    cfg = load_config()["db"]
    cmd = [
        "docker", "exec", "-i", cfg["container"], "psql",
        "-U", cfg["user"], "-d", cfg["database"],
        "-tA", "-v", "ON_ERROR_STOP=1",
    ]
    for key, value in (variables or {}).items():
        cmd += ["-v", f"{key}={value}"]
    # psql non interpola :'var' quando il comando arriva con -c: lo script va
    # passato su stdin.
    proc = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:500])
    out = (proc.stdout or "").strip()
    if not out:
        return None
    return json.loads(out)


SCHEMA = """
CREATE TABLE IF NOT EXISTS kn_docs (
  id bigserial PRIMARY KEY,
  path text NOT NULL,
  collection text NOT NULL,
  sensitivity text NOT NULL DEFAULT 'study',
  title text,
  page int DEFAULT 0,
  chunk_no int NOT NULL,
  text text NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
  embedding vector({dim}),
  mtime double precision,
  size bigint
);
CREATE INDEX IF NOT EXISTS kn_docs_path_idx ON kn_docs(path);
CREATE INDEX IF NOT EXISTS kn_docs_collection_idx ON kn_docs(collection);
CREATE INDEX IF NOT EXISTS kn_docs_tsv_idx ON kn_docs USING gin(tsv);
CREATE TABLE IF NOT EXISTS kn_docs_files (
  path text PRIMARY KEY,
  collection text NOT NULL,
  sensitivity text NOT NULL,
  root text,
  title text,
  mtime double precision,
  size bigint,
  status text NOT NULL DEFAULT 'pending',
  pages int DEFAULT 0,
  words int DEFAULT 0,
  chunks int DEFAULT 0,
  error text,
  indexed_at timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS kn_docs_files_collection_idx ON kn_docs_files(collection);
CREATE INDEX IF NOT EXISTS kn_docs_files_status_idx ON kn_docs_files(status);
"""


def ensure_schema() -> None:
    # L'estensione vector è già installata; se manca i permessi, la CREATE table
    # fallisce e l'errore dice cosa fare.
    script = "CREATE EXTENSION IF NOT EXISTS vector;\n" + SCHEMA.format(dim=int(load_config()["embedding"]["dim"]))
    proc = psql_script(script, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:800])


# --------------------------------------------------------------------------- #
# Estrazione testo
# --------------------------------------------------------------------------- #

def _clean(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _strip_xml(xml: str) -> str:
    xml = re.sub(r"<script\b[^>]*>.*?</script>", " ", xml, flags=re.S | re.I)
    xml = re.sub(r"<style\b[^>]*>.*?</style>", " ", xml, flags=re.S | re.I)
    xml = re.sub(r"</(w:p|a:p|text:p|w:tr|table:table-row|p|div|br|li|h[1-6])>", "\n", xml, flags=re.I)
    xml = re.sub(r"<[^>]+>", " ", xml)
    return _clean(html.unescape(xml))


def _zip_text(path: Path, pattern: str, label: str) -> tuple[list[tuple[int, str]], str]:
    pages: list[tuple[int, str]] = []
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if re.search(pattern, n, flags=re.I)]
        names.sort()
        for idx, name in enumerate(names, start=1):
            raw = zf.read(name).decode("utf-8", "ignore")
            text = _strip_xml(raw)
            if text:
                pages.append((idx, text))
    return pages, label


def extract(path: Path, cfg: dict) -> dict:
    suffix = path.suffix.lower()
    title = path.stem
    try:
        if suffix == ".pdf":
            proc = subprocess.run(
                ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                capture_output=True, text=True, timeout=180,
            )
            if proc.returncode != 0 and not proc.stdout.strip():
                return {"status": "error", "error": (proc.stderr or "pdftotext failed").strip()[:300], "pages": []}
            raw = proc.stdout or ""
            pages = [(i, _clean(chunk)) for i, chunk in enumerate(raw.split("\f"), start=1) if chunk.strip()]
            words = sum(len(t.split()) for _, t in pages)
            if words < cfg["chunk"]["min_words_doc"]:
                return {"status": "no_text", "error": "PDF senza testo (probabile scansione: serve OCR)", "pages": [], "words": words}
            return {"status": "ok", "pages": pages, "words": words, "title": title}

        if suffix in (".txt", ".md", ".markdown", ".rst", ".tex", ".csv", ".py", ".r", ".sql", ".sh"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            return {"status": "ok", "pages": [(0, _clean(text))], "words": len(text.split()), "title": title}

        if suffix in (".html", ".htm"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            return {"status": "ok", "pages": [(0, _strip_xml(text))], "words": len(text.split()), "title": title}

        if suffix == ".docx":
            with zipfile.ZipFile(path) as zf:
                text = _strip_xml(zf.read("word/document.xml").decode("utf-8", "ignore"))
            return {"status": "ok", "pages": [(0, text)], "words": len(text.split()), "title": title}

        if suffix == ".pptx":
            with zipfile.ZipFile(path) as zf:
                slides = sorted(
                    (n for n in zf.namelist() if re.search(r"ppt/slides/slide\d+\.xml$", n, flags=re.I)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)),
                )
                pages = [(i, _strip_xml(zf.read(n).decode("utf-8", "ignore"))) for i, n in enumerate(slides, start=1)]
            pages = [(i, t) for i, t in pages if t]
            return {"status": "ok", "pages": pages, "words": sum(len(t.split()) for _, t in pages), "title": title}

        if suffix == ".xlsx":
            with zipfile.ZipFile(path) as zf:
                parts = []
                for name in ("xl/sharedStrings.xml",):
                    if name in zf.namelist():
                        parts.append(_strip_xml(zf.read(name).decode("utf-8", "ignore")))
                text = _clean("\n".join(parts))
            return {"status": "ok", "pages": [(0, text)], "words": len(text.split()), "title": title}

        if suffix == ".odt":
            with zipfile.ZipFile(path) as zf:
                text = _strip_xml(zf.read("content.xml").decode("utf-8", "ignore"))
            return {"status": "ok", "pages": [(0, text)], "words": len(text.split()), "title": title}

        if suffix == ".epub":
            pages, _ = _zip_text(path, r"\.(xhtml|html|htm)$", title)
            return {"status": "ok", "pages": pages, "words": sum(len(t.split()) for _, t in pages), "title": title}

        return {"status": "unsupported", "error": f"estensione non gestita: {suffix}", "pages": []}
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "timeout estrazione", "pages": []}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300], "pages": []}


# --------------------------------------------------------------------------- #
# Chunk + embedding
# --------------------------------------------------------------------------- #

def chunks_for(pages: list[tuple[int, str]], cfg: dict) -> list[tuple[int, int, str]]:
    size = int(cfg["chunk"]["chars"])
    overlap = int(cfg["chunk"]["overlap"])
    min_chars = int(cfg["chunk"]["min_chars"])
    max_chunks = int(cfg["limits"]["max_chunks_per_file"])
    out: list[tuple[int, int, str]] = []
    counter = 0
    for page_no, text in pages:
        text = _clean(text)
        if len(text) < 40:
            continue
        start = 0
        while start < len(text) and len(out) < max_chunks:
            end = min(len(text), start + size)
            if end < len(text):
                cut = text.rfind(" ", start + size // 2, end)
                if cut > start:
                    end = cut
            piece = text[start:end].strip()
            if len(piece) >= min_chars:
                out.append((page_no, counter, piece))
                counter += 1
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
        if len(out) >= max_chunks:
            break
    return out


def embed_texts(texts: list[str], cfg: dict) -> list[list[float]] | None:
    emb = cfg["embedding"]
    api = emb.get("api", "ollama")
    if api == "openai":
        payload = {
            "model": emb["model"],
            "input": texts,
        }
        if emb.get("dimensions") is not None:
            payload["dimensions"] = int(emb["dimensions"])
        payload = json.dumps(payload).encode()
        url = emb["url"].rstrip("/") + "/embeddings"
    else:
        payload = json.dumps({
            "model": emb["model"],
            "input": texts,
            "keep_alive": "30m",
        }).encode()
        url = emb["url"].rstrip("/") + "/api/embed"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.load(resp)
            if api == "openai":
                vectors = [item.get("embedding") for item in data.get("data", [])]
            else:
                vectors = data.get("embeddings")
            if vectors and len(vectors) == len(texts) and all(v is not None for v in vectors):
                return vectors
            last = data.get("error") or "risposta embeddings non valida"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(1 + attempt * 2)
    log(f"  ! embedding fallito: {last}")
    return None


def _vec_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


# --------------------------------------------------------------------------- #
# Scoperta file
# --------------------------------------------------------------------------- #

def _excluded(path: Path, patterns: list[str]) -> bool:
    # Case-insensitive: "1 Password PostgreSQL.txt" deve essere escluso anche
    # con la P maiuscola.
    text = str(path).lower()
    name = path.name.lower()
    for pattern in patterns:
        pattern = pattern.lower()
        if fnmatch.fnmatch(text, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


def discover(cfg: dict, collection: str | None = None, root_name: str | None = None) -> list[dict]:
    exts = {e.lower() for e in cfg["extensions"]}
    patterns = cfg["exclude_globs"]
    rules = cfg.get("collection_rules") or {}
    max_bytes = int(cfg["limits"]["max_file_mb"]) * 1024 * 1024
    seen: set[str] = set()
    out: list[dict] = []
    for root in cfg["roots"]:
        if not root.get("enabled", True):
            continue
        if collection and root["collection"] != collection:
            continue
        if root_name and root["name"] != root_name:
            continue
        base = Path(root["path"]).expanduser()
        if not base.is_dir():
            continue
        iterator = base.rglob("*") if root.get("recursive", True) else base.iterdir()
        for path in iterator:
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.suffix.lower() not in exts:
                    continue
                rule = rules.get(root["collection"]) or {}
                if path.suffix.lower() in {e.lower() for e in (rule.get("exclude_extensions") or [])}:
                    continue
                if _excluded(path, patterns):
                    continue
                stat = path.stat()
                if stat.st_size <= 0 or stat.st_size > max_bytes:
                    continue
                key = str(path.resolve())
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "path": key,
                    "collection": root["collection"],
                    "sensitivity": root.get("sensitivity", "study"),
                    "root": root["name"],
                    "mtime": stat.st_mtime,
                    "size": stat.st_size,
                })
            except OSError:
                continue
    out.sort(key=lambda x: x["path"])
    return out


# --------------------------------------------------------------------------- #
# Indice
# --------------------------------------------------------------------------- #

def file_states() -> dict[str, dict]:
    rows = psql_json("SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT path, mtime, size, status, chunks FROM kn_docs_files) t;") or []
    return {row["path"]: row for row in rows}


def upsert_state(f: dict, status: str, title: str, pages: int, words: int, chunks: int, error: str | None) -> None:
    script = f"""
INSERT INTO kn_docs_files(path, collection, sensitivity, root, title, mtime, size, status, pages, words, chunks, error, indexed_at)
VALUES ({sql_lit(f['path'])}, {sql_lit(f['collection'])}, {sql_lit(f['sensitivity'])}, {sql_lit(f['root'])},
        {sql_lit(title)}, {f['mtime']}, {f['size']}, {sql_lit(status)}, {pages}, {words}, {chunks}, {sql_lit(error)}, now())
ON CONFLICT (path) DO UPDATE SET
  collection=EXCLUDED.collection, sensitivity=EXCLUDED.sensitivity, root=EXCLUDED.root,
  title=EXCLUDED.title, mtime=EXCLUDED.mtime, size=EXCLUDED.size, status=EXCLUDED.status,
  pages=EXCLUDED.pages, words=EXCLUDED.words, chunks=EXCLUDED.chunks, error=EXCLUDED.error,
  indexed_at=now();
"""
    proc = psql_script(script, timeout=60)
    if proc.returncode != 0:
        log(f"  ! stato non salvato per {f['path']}: {(proc.stderr or proc.stdout).strip()[:200]}")


def insert_chunks(f: dict, chunks: list[tuple[int, int, str]], vectors: list[list[float]] | None) -> None:
    # INSERT a blocchi con dollar-quoting: nessun problema di CSV, tab, newline
    # o sequenze \. nel testo.
    rows: list[str] = []
    for idx, (page, chunk_no, text) in enumerate(chunks):
        vec = "NULL"
        if vectors is not None:
            vec = sql_lit(_vec_literal(vectors[idx])) + "::vector"
        tag = "$knq$"
        while tag in text:
            tag = "$knq" + hashlib.sha1(tag.encode()).hexdigest()[:6] + "$"
        rows.append(
            "(" + ",".join([
                sql_lit(f["path"]), sql_lit(f["collection"]), sql_lit(f["sensitivity"]),
                sql_lit(Path(f["path"]).stem), str(page), str(chunk_no),
                tag + text + tag, vec, f"{f['mtime']:.3f}", str(f["size"]),
            ]) + ")"
        )
    script = ["BEGIN;", f"DELETE FROM kn_docs WHERE path = {sql_lit(f['path'])};"]
    for i in range(0, len(rows), 200):
        script.append(
            "INSERT INTO kn_docs(path, collection, sensitivity, title, page, chunk_no, text, embedding, mtime, size) VALUES\n"
            + ",\n".join(rows[i:i + 200]) + ";"
        )
    script.append("COMMIT;")
    proc = psql_script("\n".join(script), timeout=600)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:500])


def index_one(f: dict, cfg: dict, no_embed: bool) -> dict:
    path = Path(f["path"])
    result = extract(path, cfg)
    status = result["status"]
    if status != "ok":
        upsert_state(f, status, path.stem, 0, result.get("words", 0), 0, result.get("error"))
        return {"path": f["path"], "status": status, "chunks": 0, "error": result.get("error")}
    chunks = chunks_for(result["pages"], cfg)
    if not chunks:
        upsert_state(f, "no_text", result.get("title") or path.stem, len(result["pages"]), result.get("words", 0), 0, "nessun chunk di testo")
        return {"path": f["path"], "status": "no_text", "chunks": 0}
    vectors = None
    if not no_embed:
        vectors = []
        batch = int(cfg["embedding"]["batch"])
        for i in range(0, len(chunks), batch):
            part = [c[2] for c in chunks[i:i + batch]]
            got = embed_texts(part, cfg)
            if got is None:
                vectors = None
                break
            vectors.extend(got)
    insert_chunks(f, chunks, vectors)
    upsert_state(
        f,
        "indexed" if vectors is not None else "indexed_no_embed",
        result.get("title") or path.stem,
        len(result["pages"]),
        result.get("words", 0),
        len(chunks),
        None if vectors is not None else "embedding non disponibile (riprova con index)",
    )
    return {"path": f["path"], "status": "indexed" if vectors is not None else "indexed_no_embed", "chunks": len(chunks)}


def pdf_page_count(path: Path) -> int | None:
    try:
        proc = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=30)
        for line in (proc.stdout or "").splitlines():
            if line.startswith("Pages:"):
                return int(line.split()[1])
    except Exception:  # noqa: BLE001
        pass
    return None


def _ocr_page(path: Path, page: int, base: str) -> tuple[int, str] | None:
    img = Path(base + ".jpg")
    img.unlink(missing_ok=True)
    try:
        subprocess.run(
            ["pdftoppm", "-f", str(page), "-l", str(page), "-r", "150", "-gray",
             "-jpeg", "-singlefile", str(path), base],
            capture_output=True, timeout=180,
        )
        if not img.exists():
            return None
        with img.open("rb") as fh:
            proc = subprocess.run(
                ["docker", "exec", "-i", os.environ.get("KN_OCR_CONTAINER", "groundwork-ocr"), "tesseract", "stdin", "stdout",
                 "-l", "ita+eng", "--psm", "3"],
                stdin=fh, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=180,
            )
        text = _clean(proc.stdout.decode("utf-8", "ignore"))
        if len(text.split()) >= 3:
            return page, text
    except Exception as exc:  # noqa: BLE001
        log(f"  ! OCR pagina {page} fallita su {path.name}: {type(exc).__name__}: {exc}")
    finally:
        img.unlink(missing_ok=True)
    return None


def ocr_pdf(path: Path, max_pages: int = 0, workers: int = 1) -> tuple[list[tuple[int, str]], int, int]:
    total = pdf_page_count(path) or 0
    limit = total if max_pages <= 0 else min(total, max_pages)
    pages: list[tuple[int, str]] = []
    base = f"/tmp/kn_ocr_{os.getpid()}"
    if workers > 1 and limit > 1:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 8))) as pool:
            futures = [pool.submit(_ocr_page, path, page, f"{base}_{page}") for page in range(1, limit + 1)]
            for future in as_completed(futures):
                got = future.result()
                if got:
                    pages.append(got)
    else:
        for page in range(1, limit + 1):
            got = _ocr_page(path, page, base)
            if got:
                pages.append(got)
    pages.sort(key=lambda item: item[0])
    return pages, total, limit


def cmd_ocr(args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_schema()
    if LOCK_PATH.exists():
        try:
            age = time.time() - LOCK_PATH.stat().st_mtime
        except OSError:
            age = 0
        if age < 24 * 3600:
            print(f"indice/OCR già in corso (lock {LOCK_PATH}, {age/60:.0f} min).")
            return 2
        LOCK_PATH.unlink(missing_ok=True)
    LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
    started = time.time()
    try:
        where = "status IN ('no_text','ocr_partial') AND path ILIKE '%.pdf'"
        variables = {"lim": str(max(1, args.limit))}
        if args.collection:
            where += " AND collection = :'col'"
            variables["col"] = args.collection
        rows = psql_json(f"""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT path, collection, sensitivity, root, mtime, size FROM kn_docs_files
  WHERE {where} ORDER BY size ASC LIMIT :'lim'::int
) t;""", variables) or []
        log(f"ocr: {len(rows)} PDF da processare (max {args.max_pages or 'tutte'} pagine per file)")
        done = 0
        for i, row in enumerate(rows, start=1):
            f = dict(row)
            pages, total, limit = ocr_pdf(Path(f["path"]), args.max_pages, args.workers)
            if not pages:
                upsert_state(f, "no_text", Path(f["path"]).stem, 0, 0, 0, "OCR non ha prodotto testo")
                log(f"  [{i}/{len(rows)}] OCR vuoto: {f['path']}")
                continue
            chunks = chunks_for(pages, cfg)
            vectors = None
            if not args.no_embed:
                vectors = []
                batch = int(cfg["embedding"]["batch"])
                for j in range(0, len(chunks), batch):
                    got = embed_texts([c[2] for c in chunks[j:j + batch]], cfg)
                    if got is None:
                        vectors = None
                        break
                    vectors.extend(got)
            insert_chunks(f, chunks, vectors)
            status = "indexed_ocr" if limit >= total else "ocr_partial"
            note = f"OCR {limit}/{total} pagine" + ("" if limit >= total else " (parziale)")
            upsert_state(f, status, Path(f["path"]).stem, len(pages), sum(len(t.split()) for _, t in pages), len(chunks), note)
            done += 1
            elapsed = max(1, time.time() - started)
            log(f"  [{i}/{len(rows)}] {status} {len(chunks)} chunk · {f['path']} · {elapsed/60:.1f} min")
        log(f"ocr completato: {done} PDF, {(time.time()-started)/60:.1f} min")
        return 0
    finally:
        LOCK_PATH.unlink(missing_ok=True)


def cmd_index(args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_schema()
    if LOCK_PATH.exists():
        try:
            age = time.time() - LOCK_PATH.stat().st_mtime
        except OSError:
            age = 0
        if age < 24 * 3600:
            print(f"indice già in corso (lock {LOCK_PATH}, {age/60:.0f} min). Rimuovi il lock solo se sei sicuro.")
            return 2
        LOCK_PATH.unlink(missing_ok=True)
    LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
    started = time.time()
    try:
        files = discover(cfg, args.collection, args.root)
        states = file_states()
        todo = []
        for f in files:
            prev = states.get(f["path"])
            changed = (
                prev is None
                or args.force
                or prev.get("status") in ("pending", "error", "indexed_no_embed")
                or abs((prev.get("mtime") or 0) - f["mtime"]) > 0.001
                or (prev.get("size") or 0) != f["size"]
            )
            if changed:
                todo.append(f)
        if args.limit:
            todo = todo[: args.limit]
        log(f"index: {len(files)} file scoperti, {len(todo)} da processare "
            f"(collection={args.collection or '*'}, root={args.root or '*'}, "
            f"embed={'no' if args.no_embed else 'si'})")
        done = 0
        total_chunks = 0
        for i, f in enumerate(todo, start=1):
            try:
                res = index_one(f, cfg, args.no_embed)
                total_chunks += res.get("chunks", 0)
                if res["status"] not in ("indexed",):
                    log(f"  [{i}/{len(todo)}] {res['status']:16} {f['path']} {res.get('error') or ''}")
                elif i % 10 == 0 or i == len(todo):
                    elapsed = max(1, time.time() - started)
                    log(f"  [{i}/{len(todo)}] indexed {total_chunks} chunk, {i/elapsed:.2f} file/s")
                done += 1
            except Exception as exc:  # noqa: BLE001
                log(f"  [{i}/{len(todo)}] ERROR {f['path']}: {type(exc).__name__}: {exc}")
                try:
                    upsert_state(f, "error", Path(f["path"]).stem, 0, 0, 0, f"{type(exc).__name__}: {exc}"[:300])
                except Exception:  # noqa: BLE001
                    pass
        elapsed = time.time() - started
        log(f"index completato: {done} file, {total_chunks} chunk, {elapsed/60:.1f} min")
        return 0
    finally:
        LOCK_PATH.unlink(missing_ok=True)


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_schema()
    files = discover(cfg)
    rows = psql_json("""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT collection,
         count(*) FILTER (WHERE status='indexed' OR status='indexed_ocr') AS indexed,
         count(*) FILTER (WHERE status='indexed_no_embed') AS no_embed,
         count(*) FILTER (WHERE status='no_text') AS no_text,
         count(*) FILTER (WHERE status='ocr_partial') AS ocr_partial,
         count(*) FILTER (WHERE status='error') AS error,
         count(*) FILTER (WHERE status='unsupported') AS unsupported,
         count(*) AS files,
         coalesce(sum(chunks),0) AS chunks,
         coalesce(sum(pages),0) AS pages
  FROM kn_docs_files GROUP BY collection ORDER BY collection
) t;""") or []
    totals = psql_json("""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT count(*) AS chunks,
         count(embedding) AS embedded,
         count(DISTINCT path) AS paths,
         pg_size_pretty(pg_total_relation_size('kn_docs')) AS size
  FROM kn_docs
) t;""") or []
    hnsw = psql_json("SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT indexname FROM pg_indexes WHERE tablename='kn_docs' AND indexname='kn_docs_embedding_idx') t;") or []
    payload = {
        "discovered_files": len(files),
        "collections": rows,
        "chunks": totals[0] if totals else {},
        "hnsw_index": bool(hnsw),
        "needs_ocr": [r for r in rows if r.get("no_text")],
        "config": {"roots": [{"name": r["name"], "collection": r["collection"], "enabled": r.get("enabled", True)} for r in cfg["roots"]]},
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"File scoperti: {len(files)}")
        print(f"{'collection':12} {'file':>6} {'indexed':>8} {'no_embed':>9} {'no_text':>8} {'ocrpar':>6} {'error':>6} {'chunk':>8} {'pagine':>9}")
        for r in rows:
            print(f"{r['collection']:12} {r['files']:6} {r['indexed']:8} {r['no_embed']:9} {r['no_text']:8} {r.get('ocr_partial',0):6} {r['error']:6} {r['chunks']:8} {r['pages']:9}")
        if totals:
            t = totals[0]
            print(f"Chunk totali: {t['chunks']} · con embedding: {t['embedded']} · path: {t['paths']} · db: {t['size']}")
        print(f"Indice HNSW: {'sì' if hnsw else 'no (esegui: kn docs finalize)'}")
        no_text = sum(r.get("no_text", 0) for r in rows)
        if no_text:
            print(f"PDF senza testo (coda OCR): {no_text}")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = load_config()
    files = discover(cfg, args.collection, args.root)
    by_collection: dict[str, int] = {}
    for f in files:
        by_collection[f["collection"]] = by_collection.get(f["collection"], 0) + 1
    print(json.dumps({"total": len(files), "by_collection": by_collection, "files": files if args.verbose else []}, ensure_ascii=False, indent=2))
    return 0


def cmd_finalize(args: argparse.Namespace) -> int:
    ensure_schema()
    script = """
-- Il container Postgres ha /dev/shm da 64 MB: niente worker paralleli e
-- maintenance_work_mem contenuto, altrimenti la build HNSW fallisce con
-- "could not resize shared memory segment".
SET max_parallel_maintenance_workers = 0;
SET maintenance_work_mem = '1GB';
CREATE INDEX IF NOT EXISTS kn_docs_embedding_idx ON kn_docs USING hnsw (embedding vector_cosine_ops);
ANALYZE kn_docs;
ANALYZE kn_docs_files;
"""
    proc = psql_script(script, timeout=3600)
    if proc.returncode != 0:
        print((proc.stderr or proc.stdout).strip()[:800])
        return 1
    print("finalize ok: indice HNSW + ANALYZE")
    return 0


# --------------------------------------------------------------------------- #
# Ricerca e lettura
# --------------------------------------------------------------------------- #

def _collections(cfg: dict, requested: list[str] | None) -> list[str]:
    if requested:
        return requested
    return sorted({r["collection"] for r in cfg["roots"] if r.get("enabled", True)})


def search(query: str, collections: list[str] | None = None, limit: int = 8) -> dict:
    cfg = load_config()
    ensure_schema()
    cols = _collections(cfg, collections)
    cols_literal = "{" + ",".join(cols) + "}"
    vectors = embed_texts([query], cfg)
    sem: list[dict] = []
    if vectors:
        sem = psql_json("""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT id, path, collection, sensitivity, title, page, text,
         1 - (embedding <=> :'vec'::vector) AS score
  FROM kn_docs
  WHERE embedding IS NOT NULL AND collection = ANY(:'cols'::text[])
  ORDER BY embedding <=> :'vec'::vector
  LIMIT 30
) t;""", {"vec": _vec_literal(vectors[0]), "cols": cols_literal}) or []
    fts = psql_json("""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT id, path, collection, sensitivity, title, page, text,
         ts_rank(tsv, websearch_to_tsquery('simple', :'q')) AS score
  FROM kn_docs
  WHERE tsv @@ websearch_to_tsquery('simple', :'q')
    AND collection = ANY(:'cols'::text[])
  ORDER BY score DESC
  LIMIT 30
) t;""", {"q": query, "cols": cols_literal}) or []
    merged: dict[int, dict] = {}
    for rank, row in enumerate(sem):
        row["score_sem"] = row.get("score")
        row["rrf"] = 1.0 / (60 + rank + 1)
        merged[row["id"]] = row
    for rank, row in enumerate(fts):
        item = merged.setdefault(row["id"], row)
        item["score_fts"] = row.get("score")
        item["rrf"] = item.get("rrf", 0) + 1.0 / (60 + rank + 1)
    ranked = sorted(merged.values(), key=lambda r: (-r.get("rrf", 0), -(r.get("score_sem") or 0)))
    hits = []
    seen_paths: set[str] = set()
    for row in ranked:
        if row["path"] in seen_paths:
            continue
        seen_paths.add(row["path"])
        if len(hits) >= max(1, min(limit, 50)):
            break
        text = re.sub(r"\s+", " ", row.get("text") or "")
        hits.append({
            "path": row["path"],
            "title": row.get("title"),
            "page": row.get("page"),
            "collection": row["collection"],
            "sensitivity": row.get("sensitivity"),
            "score": round(float(row.get("rrf", 0)), 6),
            "snippet": text[:700] + ("…" if len(text) > 700 else ""),
        })
    return {
        "query": query,
        "collections": cols,
        "indexed_chunks": (psql_json("SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT count(*) AS n FROM kn_docs) t;") or [{}])[0].get("n", 0),
        "hits": hits,
        "warning": "Alcuni risultati sono PERSONALI: non inviarli a modelli cloud se non necessario." if any(h["sensitivity"] == "personal" for h in hits) else None,
    }


def read_doc(path: str, page: int | None = None, max_chars: int = 12000) -> dict:
    ensure_schema()
    where = "path = :'p'"
    variables = {"p": path}
    if page is not None:
        where += " AND page = :'pg'::int"
        variables["pg"] = str(page)
    rows = psql_json(f"""
SELECT COALESCE(json_agg(t), '[]'::json) FROM (
  SELECT page, chunk_no, text FROM kn_docs
  WHERE {where}
  ORDER BY page, chunk_no
) t;""", variables) or []
    if not rows:
        return {"path": path, "error": "nessun chunk per questo path (documento non indicizzato?)"}
    out: list[str] = []
    used = 0
    truncated = False
    last_page = None
    for row in rows:
        if row["page"] != last_page:
            out.append(f"\n--- pagina {row['page']} ---")
            last_page = row["page"]
        piece = row["text"]
        if used + len(piece) > max_chars:
            piece = piece[: max(0, max_chars - used)]
            truncated = True
        out.append(piece)
        used += len(piece)
        if truncated:
            break
    return {
        "path": path,
        "page": page,
        "chunks": len(rows),
        "characters": used,
        "truncated": truncated,
        "text": "\n".join(out).strip(),
    }


def cmd_search(args: argparse.Namespace) -> int:
    collections = [c.strip() for c in args.collections.split(",") if c.strip()] if args.collections else None
    payload = search(" ".join(args.query), collections, args.limit)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"Documenti · query: {payload['query']} · collezioni: {', '.join(payload['collections'])} · chunk indicizzati: {payload['indexed_chunks']}")
        for hit in payload["hits"]:
            page = f" p.{hit['page']}" if hit.get("page") else ""
            print(f"\n[{hit['collection']}/{hit['sensitivity']}]{page} {hit['path']}\n  {hit['snippet']}")
        if payload.get("warning"):
            print("\n⚠️  " + payload["warning"])
        if not payload["hits"]:
            print("Nessun risultato. Se l'indice è vuoto: kn docs index")
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    payload = read_doc(args.path, args.page, args.max_chars)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if payload.get("error"):
            print(payload["error"])
            return 1
        print(payload["text"])
        if payload["truncated"]:
            print(f"\n[... troncato a {payload['characters']} caratteri; usa --max-chars o --page]")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main() -> int:
    parser = argparse.ArgumentParser(prog="docs_index", description="Indice documenti kn")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("scan")
    s.add_argument("--collection")
    s.add_argument("--root")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("index")
    s.add_argument("--collection")
    s.add_argument("--root")
    s.add_argument("--limit", type=int)
    s.add_argument("--no-embed", action="store_true")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_index)

    s = sub.add_parser("ocr")
    s.add_argument("--collection")
    s.add_argument("--limit", type=int, default=5)
    s.add_argument("--max-pages", type=int, default=20)
    s.add_argument("--workers", type=int, default=2)
    s.add_argument("--no-embed", action="store_true")
    s.set_defaults(func=cmd_ocr)

    s = sub.add_parser("finalize")
    s.set_defaults(func=cmd_finalize)

    s = sub.add_parser("search")
    s.add_argument("query", nargs="+")
    s.add_argument("--collection", dest="collections")
    s.add_argument("--limit", type=int, default=8)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("read")
    s.add_argument("path")
    s.add_argument("--page", type=int)
    s.add_argument("--max-chars", type=int, default=12000)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_read)

    args = parser.parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"ERRORE: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
