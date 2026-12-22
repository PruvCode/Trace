"""Shared capture and recall for hosts that deliver text in lifecycle events."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from memory import redact, store, synthetic, transcript

MAX_MESSAGE_CHARS = 8_000
MAX_CONTEXT_CHARS = 3_000


def capture(db: Path, host: str, session: str, role: str, content: str, turn: str | None) -> bool:
    if not content.strip() or synthetic.is_synthetic_memory_text(content):
        return False
    clean = redact.redact_text(content)
    # Shortcut: replay is content-deduplicated when the host supplies no stable turn ID.
    identity = json.dumps([session, role, turn or clean], ensure_ascii=True)
    source_id = f"{host}:hook:{hashlib.sha256(identity.encode()).hexdigest()}"
    for attempt in range(3):
        try:
            with closing(store.connect(db)) as conn, conn:
                conn.execute("PRAGMA busy_timeout = 1100")
                store.ensure_capture_schema(conn)
                conn.execute("BEGIN IMMEDIATE")
                transcript.record_message(
                    conn, autocommit=False, session_id=session, role="system", content="Session started",
                    metadata={"agent": host}, source_id=f"session:{session}",
                )
                transcript.record_message(
                    conn, autocommit=False, session_id=session, role=role,
                    content=clean[:MAX_MESSAGE_CHARS], metadata={"agent": host, "source": "native_hook"},
                    source_id=source_id,
                )
            return True
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("capture retry must save or raise")


def recall(db: Path, session: str, query: str) -> str:
    if not query.strip():
        return ""
    from memory import message_context, worktrees

    clean_query = redact.redact_text(query)[:2_000]
    project_root = db.parent.parent if db.parent.name == ".agent-memory" else None
    shared = worktrees.recall_db(project_root, db, session)
    if session and message_context.has_redundant_continuation(shared or db, session):
        return ""
    brief_block, _included = message_context.try_engineering_brief_block(
        db,
        project_root,
        query=clean_query,
        exclude_session_id=session or None,
    )
    result = worktrees.start_context(
        db, shared, exclude_session_id=session, query=clean_query,
        max_items=4, max_chars=MAX_CONTEXT_CHARS, project_root=project_root, notes_first=True,
    )
    history = result.get("notes") or synthetic.render_user_block(result["items"])
    if not brief_block:
        return history
    # The brief carries recorded decisions; add the matching conversation when it fits.
    combined = f"{brief_block}\n{history}"
    return combined if result["stats"].get("relevant_items") and len(combined) <= MAX_CONTEXT_CHARS else brief_block
