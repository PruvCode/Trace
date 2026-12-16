"""File-level and code-span lexical indexes over the structural inventory.

Definition documents alone miss files without suitable definitions
(configuration, docs, schemas, top-level scripts). This module publishes
deterministic FTS5 documents at file and bounded-span granularity so every
eligible repository file is lexically discoverable. Freshness is the
structural source hash when available, otherwise the hash of the bytes read.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

from memory import redact, source_files, store

MAX_SPAN_DOCUMENTS = 20_000
_SPAN_LINES = 48
_SPAN_STEP = 40
_FILE_SAMPLE_CHARS = 2_500
_SPAN_CHARS = 1_800

_TEST_PATH = re.compile(
    r"(?:^|/)(?:test|tests|__tests__|spec)(?:/|_|$)|[_.-]test\.[a-z]+$|[_.-]spec\.[a-z]+$|_test\.[a-z]+$",
    re.I,
)


def is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search("/" + (path or "").casefold()))


def scope_allows(path: str, scope: str) -> bool:
    if scope == "all":
        return True
    test = is_test_path(path)
    return test if scope == "tests" else not test


def _stamp_and_text(conn, project, path):
    row = conn.execute("SELECT source_hash FROM structural_fragments WHERE file=?", (path,)).fetchone()
    try:
        data = source_files.read_source(project, path)
    except OSError:
        data = None
    if data is None:
        return (row[0] if row else None), None
    stamp = row[0] if row else hashlib.sha256(data).hexdigest()
    if row and hashlib.sha256(data).hexdigest() != row[0]:
        return stamp, None  # stale structural stamp: do not index changed bytes under it
    return stamp, data.decode("utf-8", "replace")


def _enclosing(conn, path, line):
    row = conn.execute(
        "SELECT name FROM graph_nodes WHERE path=? AND line<=? AND end_line>=? AND line IS NOT NULL "
        "ORDER BY line DESC LIMIT 1",
        (path, line, line),
    ).fetchone()
    return row[0] if row else ""


def documents(conn, project):
    """Yield (path, kind, stamp, body, line_start, line_end, symbol)."""
    graph_paths = [r[0] for r in conn.execute("SELECT path FROM graph_nodes WHERE kind='file' ORDER BY path")]
    span_budget = MAX_SPAN_DOCUMENTS
    # Round-robin span budget: first chunk of every file before any second
    # chunk, so a path-ordered cap cannot starve later files.
    span_rounds: list[list[tuple]] = []
    for path in graph_paths:
        stamp, text = _stamp_and_text(conn, project, path)
        if stamp is None or text is None:
            continue
        defs = [r[0] for r in conn.execute(
            "SELECT name FROM graph_nodes WHERE path=? AND line IS NOT NULL ORDER BY line LIMIT 40", (path,)
        )]
        labels = [r[0] for r in conn.execute(
            "SELECT DISTINCT label FROM graph_edges WHERE path=? AND label IS NOT NULL LIMIT 40", (path,)
        )]
        sample = redact.redact_text(text)[:_FILE_SAMPLE_CHARS]
        body = redact.redact_text(
            f"{path.replace('_', ' ').replace('/', ' ')}. {' '.join(defs)}. {' '.join(labels)}.\n{sample}"
        )
        yield path, "file", stamp, body, 1, min(len(text.splitlines()), _FILE_SAMPLE_CHARS), ""
        lines = text.splitlines()
        chunks = []
        for start in range(0, len(lines), _SPAN_STEP):
            chunk_text = redact.redact_text("\n".join(lines[start:start + _SPAN_LINES]))[:_SPAN_CHARS]
            if len(chunk_text.strip()) < 20:
                continue
            symbol = _enclosing(conn, path, start + 1)
            chunks.append((path, "span", stamp,
                           redact.redact_text(f"{path} {symbol}.\n{chunk_text}"),
                           start + 1, min(start + _SPAN_LINES, len(lines)), symbol))
        span_rounds.append(chunks)
    depth = 0
    while span_budget > 0:
        progressed = False
        for chunks in span_rounds:
            if depth < len(chunks) and span_budget > 0:
                yield chunks[depth]
                span_budget -= 1
                progressed = True
        if not progressed:
            break
        depth += 1


def table_ready(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_lookup_fts'").fetchone())


def publish(conn, project) -> dict:
    docs = list(documents(conn, project))
    option = ", contentless_delete=1" if sqlite3.sqlite_version_info >= (3, 43, 0) else ""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS file_lookup_fts
            USING fts5(name, body, content='', tokenize='porter unicode61'{option})
        """)
        conn.execute("DROP TABLE IF EXISTS file_lookup_documents")
        conn.execute("""
            CREATE TABLE file_lookup_documents(
                id INTEGER PRIMARY KEY, path TEXT NOT NULL, kind TEXT NOT NULL,
                stamp TEXT NOT NULL, digest TEXT NOT NULL,
                line_start INTEGER, line_end INTEGER, symbol TEXT)
        """)
        conn.execute("DELETE FROM file_lookup_fts" if "contentless_delete=1" in (
            conn.execute("SELECT sql FROM sqlite_master WHERE name='file_lookup_fts'").fetchone()[0] or "")
            else "INSERT INTO file_lookup_fts(file_lookup_fts) VALUES ('delete-all')")
        rows = []
        fts_rows = []
        for index, (path, kind, stamp, body, start, end, symbol) in enumerate(docs, 1):
            rows.append((index, path, kind, stamp, hashlib.sha256(body.encode()).hexdigest(), start, end, symbol))
            name = f"{path} {symbol}".strip()
            fts_rows.append((index, name,
                             " ".join(part for word in re.findall(r"\w+", body)
                                      for part in store._identifier_parts(word))))
        conn.executemany("INSERT INTO file_lookup_documents VALUES (?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO file_lookup_fts(rowid,name,body) VALUES (?,?,?)", fts_rows)
    files = sum(1 for row in rows if row[2] == "file")
    return {"file_documents": files, "span_documents": len(rows) - files,
            "span_limit": MAX_SPAN_DOCUMENTS}


def search(conn, text: str, scope: str = "code", *, limit: int = 50, priority_terms=()) -> list[dict]:
    """Ranked file/span documents for a free-text query (FTS5 BM25).

    Priority terms (symbols, error identifiers, frame functions) are
    matched first: long failure logs otherwise spend the whole term budget
    on framework noise before reaching the distinctive evidence.
    """
    if not table_ready(conn):
        return []
    prioritized = []
    for term in priority_terms or ():
        prioritized.extend(re.findall(r"[\w]+", str(term)))
    terms = list(dict.fromkeys(prioritized + re.findall(r"[\w]+", text or "")))[:36]
    terms = [t for t in terms if t.casefold() not in ("and", "or", "not")
             and any(ch.isalnum() for ch in t)]  # FTS5 rejects token-less terms
    if not terms:
        return []
    match = " OR ".join(store.fts_query(t) for t in terms if store.fts_query(t))
    if not match:
        return []
    try:
        rows = conn.execute(
            "SELECT d.path, d.kind, d.line_start, d.line_end, d.symbol, d.stamp "
            "FROM file_lookup_fts JOIN file_lookup_documents d ON d.id=file_lookup_fts.rowid "
            "WHERE file_lookup_fts MATCH ? ORDER BY bm25(file_lookup_fts,3,1), d.path, d.line_start LIMIT ?",
            (match, max(limit * 4, limit)),
        ).fetchall()
    except Exception:
        return []
    out = []
    for row in rows:
        if scope_allows(row["path"], scope):
            out.append(dict(row))
            if len(out) >= limit:
                break
    return out


def representative_node(conn, path: str, symbol: str | None = None):
    """Best existing graph node to display/anchor for a file-level hit."""
    row = None
    if symbol:
        row = conn.execute(
            "SELECT * FROM graph_nodes WHERE path=? AND name=? AND line IS NOT NULL ORDER BY line,id LIMIT 1",
            (path, symbol),
        ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM graph_nodes WHERE path=? AND line IS NOT NULL "
            "ORDER BY kind NOT IN ('function','method','class'), line, id LIMIT 1",
            (path,),
        ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM graph_nodes WHERE path=? ORDER BY kind='module' DESC, kind='file' DESC, id LIMIT 1",
            (path,),
        ).fetchone()
    return row


def coverage(conn) -> dict:
    total = conn.execute("SELECT COUNT(*) FROM graph_nodes WHERE kind='file'").fetchone()[0]
    if not table_ready(conn):
        return {"files": total, "file_documents": 0, "span_documents": 0, "complete": False}
    docs = conn.execute(
        "SELECT COUNT(DISTINCT path) FROM file_lookup_documents WHERE kind='file'"
    ).fetchone()[0]
    spans = conn.execute("SELECT COUNT(*) FROM file_lookup_documents WHERE kind='span'").fetchone()[0]
    return {"files": total, "file_documents": docs, "span_documents": spans,
            "complete": docs >= total if total else True}
