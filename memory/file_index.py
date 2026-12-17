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


# Bump when the file/span transformation or redaction format changes.
_SPAN_VERSION = f"span-v1-{_SPAN_CHARS}"


def _signature(header):
    return f"file-v1-{_FILE_SAMPLE_CHARS}-" + hashlib.sha256(header.encode()).hexdigest()


def _documents(conn, project, reusable):
    """Yield document inputs and version, with no body for reusable rows."""
    graph_paths = [r[0] for r in conn.execute("SELECT path FROM graph_nodes WHERE kind='file' ORDER BY path")]
    span_budget = MAX_SPAN_DOCUMENTS
    # Round-robin span budget: first chunk of every file before any second
    # chunk, so a path-ordered cap cannot starve later files. Spans are
    # materialized lazily per active file so large repos do not redact/query
    # chunks past span_budget.
    active_files: list[tuple[str, str, list[str], object]] = []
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
        # The source hash is checked against the actual bytes above. Include
        # graph-derived context too, since a dependency can change its labels.
        header = f"{path.replace('_', ' ').replace('/', ' ')}. {' '.join(defs)}. {' '.join(labels)}."
        signature = _signature(header)
        lines = text.splitlines()
        end = min(len(lines), _FILE_SAMPLE_CHARS)
        body = None
        if not reusable or (path, "file", stamp, 1, end, "", signature) not in reusable:
            sample = redact.redact_text(text[: _FILE_SAMPLE_CHARS * 4])[:_FILE_SAMPLE_CHARS]
            body = redact.redact_text(f"{header}\n{sample}")
        yield path, "file", stamp, body, 1, end, "", signature
        if lines:
            active_files.append((path, stamp, lines, iter(range(0, len(lines), _SPAN_STEP))))
    while span_budget > 0 and active_files:
        next_active = []
        for path, stamp, lines, starts_iter in active_files:
            if span_budget <= 0:
                break
            emitted = False
            for start in starts_iter:
                symbol = _enclosing(conn, path, start + 1)
                end = min(start + _SPAN_LINES, len(lines))
                body = None
                if not reusable or (path, "span", stamp, start + 1, end, symbol, _SPAN_VERSION) not in reusable:
                    chunk_text = redact.redact_text("\n".join(lines[start:end]))[:_SPAN_CHARS]
                    if len(chunk_text.strip()) < 20:
                        continue
                    body = redact.redact_text(f"{path} {symbol}.\n{chunk_text}")
                yield path, "span", stamp, body, start + 1, end, symbol, _SPAN_VERSION
                span_budget -= 1
                emitted = True
                next_active.append((path, stamp, lines, starts_iter))
                break
            if not emitted:
                continue
        active_files = next_active


def documents(conn, project):
    """Yield full file and span documents in round-robin order."""
    for row in _documents(conn, project, None):
        yield row[:-1]


def table_ready(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_lookup_fts'").fetchone())


def publish(conn, project) -> dict:
    version = conn.execute("PRAGMA data_version").fetchone()[0]
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name='file_lookup_fts'").fetchone()
    incremental = ddl and "contentless_delete=1" in ddl[0]
    existing = {}
    if incremental and any(r[1] == "signature" for r in conn.execute("PRAGMA table_info(file_lookup_documents)")):
        existing = {tuple(row)[1:]: row[0] for row in conn.execute(
            "SELECT id,path,kind,stamp,line_start,line_end,symbol,signature FROM file_lookup_documents"
        )}
        if len(existing) != conn.execute("SELECT count(*) FROM file_lookup_fts").fetchone()[0]:
            existing.clear()
    docs = list(_documents(conn, project, existing))
    option = ", contentless_delete=1" if sqlite3.sqlite_version_info >= (3, 43, 0) else ""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("PRAGMA data_version").fetchone()[0] != version:
            raise ValueError("Project changed during file indexing. Retry indexing.")
        conn.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS file_lookup_fts
            USING fts5(name, body, content='', tokenize='porter unicode61'{option})
        """)
        if not existing:
            conn.execute("DROP TABLE IF EXISTS file_lookup_documents")
            conn.execute("""
                CREATE TABLE file_lookup_documents(
                    id INTEGER PRIMARY KEY, path TEXT NOT NULL, kind TEXT NOT NULL,
                    stamp TEXT NOT NULL, digest TEXT NOT NULL,
                    line_start INTEGER, line_end INTEGER, symbol TEXT, signature TEXT)
            """)
            conn.execute("INSERT INTO file_lookup_fts(file_lookup_fts) VALUES ('delete-all')")
        rows = []
        fts_rows = []
        index = max(existing.values(), default=0)
        for path, kind, stamp, body, start, end, symbol, signature in docs:
            if body is None:
                existing.pop((path, kind, stamp, start, end, symbol, signature))
                continue
            index += 1
            rows.append((index, path, kind, stamp, hashlib.sha256(body.encode()).hexdigest(),
                         start, end, symbol, signature))
            name = f"{path} {symbol}".strip()
            fts_rows.append((index, name,
                             " ".join(part for word in re.findall(r"\w+", body)
                                      for part in store._identifier_parts(word))))
        if existing:
            deleted = [(old_id,) for old_id in existing.values()]
            conn.executemany("DELETE FROM file_lookup_fts WHERE rowid=?", deleted)
            conn.executemany("DELETE FROM file_lookup_documents WHERE id=?", deleted)
        conn.executemany("INSERT INTO file_lookup_documents VALUES (?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO file_lookup_fts(rowid,name,body) VALUES (?,?,?)", fts_rows)
    files = sum(1 for row in docs if row[1] == "file")
    return {"file_documents": files, "span_documents": len(docs) - files,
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
