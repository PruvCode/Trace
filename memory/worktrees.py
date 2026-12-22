"""Opt-in sharing of conversations between one repository's Git worktrees.

Every worktree keeps its own database, because its code differs. When sharing is
on, conversations are also copied to the main checkout. All worktrees recall from
there, and the copy outlives a worktree that is removed.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from memory import session_context, store, task_library, transcript
from memory.opencode_files import INTEGRATION_DISABLED, atomic_write_text, require_local_paths

MARKER = "shared-worktrees"
_BOUND = ("SELECT m.session_id FROM task_sessions ts JOIN transcript_messages m ON m.id = ts.transcript_id")


def main_checkout(project: Path) -> Path | None:
    """The same project in the repository's main checkout, or None outside a linked worktree."""
    project = project.resolve()
    root = next((path for path in (project, *project.parents) if os.path.lexists(path / ".git")), None)
    if root is None or not (root / ".git").is_file():
        return None
    try:
        common = Path(os.fsdecode(task_library.local_git(
            root, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip(b"\r\n"))).resolve()
        if common.name != ".git":
            return None
        # A .git file can name any repository, so the main checkout must list this worktree itself.
        listed = task_library.local_git(common.parent, "worktree", "list", "--porcelain", "-z").split(b"\0")
        known = {Path(os.fsdecode(line[9:])).resolve() for line in listed if line.startswith(b"worktree ")}
    except (ValueError, OSError, RuntimeError):
        return None
    main = common.parent
    return main / project.relative_to(root) if root in known and root != main else None


def _marker(project: Path) -> Path:
    path = project / ".agent-memory" / MARKER
    require_local_paths(project, path)
    return path


def shared_db(project: Path) -> Path | None:
    """The main checkout's database when that checkout shares its memory with this worktree."""
    from trace_memory.project import TraceUserError, require_local_db

    main = main_checkout(project)
    try:
        if main is None or not _marker(main).is_file():
            return None
        db = require_local_db(main)
        return db if db.is_file() else None
    except (OSError, ValueError, TraceUserError):
        return None


def set_sharing(project: Path, enabled: bool | None) -> dict:
    """Turn sharing on or off for a repository, from any of its worktrees. None only reports."""
    from trace_memory import project as projects

    main = main_checkout(project) or project.resolve()
    if enabled:
        if not (main / ".git").is_dir() and task_library.git_scope(main) is None:
            raise projects.TraceUserError(f"not a Git repository: {main}", "only Git worktrees can share memory.",
                                          "Run this command inside a Git repository.")
        if os.path.lexists(main / ".agent-memory" / "initial-scope"):
            raise projects.TraceUserError(
                "automatic setup cannot share memory", "it keeps every branch's memory separate.",
                "Use project setup in the main checkout to share memory between worktrees.")
        projects.require_db(main)
        atomic_write_text(_marker(main), "on\n")
    elif enabled is False:
        _marker(main).unlink(missing_ok=True)
    return {"main": str(main), "sharing": _marker(main).is_file()}


def _paused(main: Path, host: str) -> bool:
    from memory.opencode_service import SERVICE_DIR_NAME

    name = INTEGRATION_DISABLED if host == "opencode" else f"native-{host}.paused"
    return os.path.lexists(main / SERVICE_DIR_NAME / name)


def _remove(target: sqlite3.Connection, source_ids: list[str]) -> None:
    """Delete shared copies, except messages the main checkout cites as evidence."""
    for source_id in source_ids:
        row = target.execute(
            "SELECT id FROM transcript_messages m WHERE source_id=? AND json_extract(metadata,'$.worktree') IS NOT NULL"
            " AND NOT EXISTS (SELECT 1 FROM event_evidence e WHERE e.transcript_id=m.id)", (source_id,)).fetchone()
        if row:
            target.execute("DELETE FROM transcript_messages WHERE id=?", (row[0],))
            target.execute("DELETE FROM transcript_messages_fts WHERE rowid=?", (row[0],))


def share(project: Path, db: Path, host: str, session: str | None = None) -> Path | None:
    """Copy conversations the main checkout does not have yet. Return its database when sharing is on.

    A session assigned to a task stays private to its worktree, so earlier copies of it are removed.
    """
    from trace_memory.native import capture_lock

    target_db = shared_db(project)
    if target_db is None or not db.is_file():
        return None
    scope = task_library.git_scope(project)
    name = scope.root.name if scope else project.name
    main = target_db.parent.parent
    if _paused(main, host):
        return None
    with capture_lock(main), closing(store.connect(db)) as source:
        if not target_db.is_file():
            return None  # The main checkout was reset while this waited.
        store.ensure_capture_schema(source)
        with closing(store.connect(target_db)) as target, target:
            store.ensure_capture_schema(target)
            target.execute("BEGIN IMMEDIATE")
            only, params = (" AND session_id=?", (session,)) if session else ("", ())
            _remove(target, [row[0] for row in source.execute(
                f"SELECT source_id FROM transcript_messages WHERE source_id<>'' AND session_id IN ({_BOUND}){only}",
                params)])
            pending = source.execute(
                "SELECT id,source_id FROM transcript_messages WHERE source_id<>'' AND role IN ('user','assistant','system')"
                f" AND session_id NOT IN ({_BOUND}){only} ORDER BY id", params).fetchall()
            for row_id, source_id in pending:
                if target.execute("SELECT 1 FROM transcript_messages WHERE source_id=?", (source_id,)).fetchone():
                    continue
                row = source.execute("SELECT * FROM transcript_messages WHERE id=?", (row_id,)).fetchone()
                transcript.record_message(
                    target, autocommit=False, session_id=row["session_id"], role=row["role"], content=row["content"],
                    timestamp=row["timestamp"], source_id=source_id,
                    metadata={**json.loads(row["metadata"] or "{}"), "worktree": name})
    return target_db


def forget(project: Path, db: Path) -> None:
    """Remove this worktree's copies from the main checkout, as part of deleting its memory."""
    from trace_memory.native import capture_lock

    target_db = shared_db(project)
    if target_db is None or not db.is_file():
        return
    with capture_lock(target_db.parent.parent), closing(store.connect(db)) as source, \
            closing(store.connect(target_db)) as target, target:
        store.ensure_capture_schema(source)
        store.ensure_capture_schema(target)
        target.execute("BEGIN IMMEDIATE")
        _remove(target, [row[0] for row in source.execute(
            "SELECT source_id FROM transcript_messages WHERE source_id<>''")])


def recall_db(project: Path | None, db: Path, session: str | None) -> Path | None:
    """The shared database this session may read. A session assigned to a task reads only its own worktree."""
    shared = shared_db(project) if project is not None else None
    if shared is None:
        return None
    with closing(store.connect(db)) as conn:
        return None if task_library.bound_task_id(conn, session) else shared


def start_context(db: Path, shared: Path | None, *, project_root: Path | None, **options) -> dict:
    """Session context from shared memory when it matches the request, else from this worktree."""
    def read(source, root):
        return session_context.get_session_start_context(source, project_root=root, **options)

    if shared is None:
        return read(db, project_root)
    found = read(shared, shared.parent.parent)
    if found.get("notes") or found["stats"].get("relevant_items"):
        return found
    local = read(db, project_root)
    return local if local["items"] or local.get("notes") else found
