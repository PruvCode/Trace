"""Automatic user-channel memory injection for OpenCode.

The ``experimental.chat.system.transform`` path delivers prior memory as a
system message, which the model demonstrably ignores in clean trials.
This module owns the alternate path: a clearly labeled synthetic
*user-channel* message injected via
``experimental.chat.messages.transform`` (OpenCode 1.x) or
``ctx.session.hook("context", ...)`` (OpenCode 2.x).

Phase 11 remediation (D-P11-16/18):
- Supports both OpenCode 1.x (``session``) and 2.x (``session_v2``) schemas
  when resolving the active session.
- Delivers the compact derived Engineering Brief (Level 1) on fresh task-aware
  sessions whenever structured constraints, rejected attempts, or verified
  findings apply, falling back to ``session_context`` only when no structured
  brief items match (preserving raw conversational continuity).
- Cooperates with native session continuation (RES-01): when continuing an
  existing uncompacted session that already holds prior completed turns and
  no newer cross-session memory exists, suppresses redundant automatic context.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from memory import session_context as session_context_mod
from memory import store as store_mod
from memory import synthetic as synthetic_mod

FRESH_WINDOW_MS = 300_000


def normalize_dir(project_dir: str | Path) -> str:
    """Normalize a project directory the way OpenCode stores it."""
    return str(Path(project_dir).resolve()).replace("\\", "/")


def _query_session_rows(conn: sqlite3.Connection, project_dir: str | Path) -> list[tuple]:
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('session_v2', 'session')"
        ).fetchall()
    }
    norm = normalize_dir(project_dir)
    raw = str(Path(project_dir)).replace("\\", "/")
    candidates = list(dict.fromkeys([norm, raw]))
    placeholders = ",".join("?" for _ in candidates)

    if "session_v2" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(session_v2)").fetchall()}
        tu_expr = "COALESCE(time_updated, time_created, 0)" if "time_updated" in cols else "COALESCE(time_created, 0)"
        tc_expr = "COALESCE(time_created, 0)" if "time_created" in cols else "0"
        rows = conn.execute(
            f"SELECT id, {tc_expr}, {tu_expr} FROM session_v2 "
            f"WHERE directory IN ({placeholders}) ORDER BY {tc_expr} DESC, rowid DESC LIMIT 2",
            candidates,
        ).fetchall()
        if rows:
            return rows
    if "session" in tables:
        rows = conn.execute(
            f"SELECT id, time_created, time_updated FROM session "
            f"WHERE directory IN ({placeholders}) ORDER BY time_created DESC, rowid DESC LIMIT 2",
            candidates,
        ).fetchall()
        if rows:
            return rows
    return []


def _session_was_compacted(opencode_db_path: str | Path | None, session_id: str | None) -> bool:
    if not opencode_db_path or not session_id:
        return False
    try:
        db_path = Path(opencode_db_path)
        if not db_path.exists():
            return False
        with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
            has_v2 = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_v2'"
            ).fetchone()
            if not has_v2:
                return False
            cols = {r[1] for r in conn.execute("PRAGMA table_info(session_v2)").fetchall()}
            if "time_compacting" not in cols:
                return False
            row = conn.execute(
                "SELECT COALESCE(time_compacting, 0) FROM session_v2 WHERE id = ?",
                (session_id,),
            ).fetchone()
            return bool(row and int(row[0] or 0) > 0)
    except Exception:
        return False


def has_redundant_continuation(
    trace_db_path: Path,
    session_id: str | None,
    *,
    explicit_continuation: bool = False,
    opencode_db_path: str | Path | None = None,
) -> bool:
    """True when ``session_id`` is a verified uncompacted continuation with no
    newer cross-session memory outside ``session_id`` (RES-01)."""
    if not session_id or not trace_db_path.exists():
        return False
    if _session_was_compacted(opencode_db_path, session_id):
        return False
    try:
        with closing(store_mod.connect(trace_db_path)) as conn:
            prior_assistant = conn.execute(
                "SELECT MAX(id), MAX(timestamp) FROM transcript_messages "
                "WHERE session_id = ? AND role = 'assistant'",
                (session_id,),
            ).fetchone()
            has_prior_turn = bool(prior_assistant and prior_assistant[0] is not None)
            if not explicit_continuation and not has_prior_turn:
                return False
            last_id = int(prior_assistant[0] or 0)
            last_ts = prior_assistant[1] or ""
            # If another session recorded conversation after this session's last
            # completed turn, cross-session handoff context exists -> do not suppress.
            other_msg = conn.execute(
                "SELECT 1 FROM transcript_messages "
                "WHERE session_id <> ? AND role IN ('user', 'assistant') AND id > ? LIMIT 1",
                (session_id, last_id),
            ).fetchone()
            if other_msg is not None:
                return False
            if last_ts:
                newer_event = conn.execute(
                    "SELECT 1 FROM events WHERE timestamp > ? AND source <> 'capture' LIMIT 1",
                    (last_ts,),
                ).fetchone()
                if newer_event is not None:
                    return False
            else:
                any_event = conn.execute(
                    "SELECT 1 FROM events WHERE source <> 'capture' LIMIT 1"
                ).fetchone()
                if any_event is not None:
                    return False
            return True
    except Exception:
        return False


def resolve_current_session(
    opencode_db_path: str | Path,
    project_dir: str | Path,
) -> dict[str, Any]:
    """Map project directory to the currently active OpenCode session.

    Returns ``{"ok", "session_id", "reason"}``. ``ok`` is True only when
    the directory's newest session row is fresh and unambiguous. Never
    raises for database problems -- those fail open with ``ok=False``.
    """
    try:
        db_path = Path(opencode_db_path)
        if not db_path.exists():
            return {"ok": False, "session_id": None, "reason": "no-database"}
        with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
            # Verify either session or session_v2 exists so invalid DBs fail open with lookup-error.
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('session', 'session_v2')"
            ).fetchone()
            if not has_table:
                return {"ok": False, "session_id": None, "reason": "lookup-error"}
            rows = _query_session_rows(conn, project_dir)
    except Exception:
        return {"ok": False, "session_id": None, "reason": "lookup-error"}
    if not rows:
        return {"ok": False, "session_id": None, "reason": "no-session"}
    now_ms = int(time.time() * 1000)
    newest_id, newest_tc, _newest_tu = rows[0][0], rows[0][1] or 0, rows[0][2] or 0
    if not newest_id or (now_ms - newest_tc) > FRESH_WINDOW_MS:
        return {"ok": False, "session_id": None, "reason": "stale-or-unknown"}
    if len(rows) > 1:
        second_tu = rows[1][2] or 0
        if second_tu >= newest_tc:
            return {"ok": False, "session_id": None, "reason": "concurrent"}
    return {"ok": True, "session_id": newest_id, "reason": "ok"}


_SMALL_TALK = frozenset(
    "hello hi hey hiya good morning afternoon evening thanks thank thx cheers ok okay k great nice cool perfect awesome "
    "excellent fine sure yes yep yeah no nope lgtm looks look sounds bye go ahead please "
    "a all for is it so that that's the there this to me very much you your work job".split())


def small_talk(query: str) -> bool:
    """A greeting or an acknowledgement names no topic, so no decision can apply to it."""
    return set(re.findall(r"[\w']+", query.casefold())) <= _SMALL_TALK


def try_engineering_brief_block(
    db: Path,
    project_root: Path | None,
    *,
    query: str | None,
    exclude_session_id: str | None = None,
    use_bound_task: bool = True,
    budget_tokens: int = 256,
) -> tuple[str, list[str]]:
    """Build a framed Level-1 engineering brief when structured constraints,
    rejections, or verified fresh state match ``query``. Returns ('', []) when
    no structured brief items apply so callers can fall back or bypass."""
    if not query or not query.strip() or small_talk(query) or os.environ.get("TRACE_BRIEF_FIRST") == "0":
        return "", []
    if not db.exists():
        return "", []
    try:
        from memory import context_engine as engine_mod
        from memory import engineering_brief as brief_mod
        from memory import task_library

        cfg = engine_mod.ContextDeliveryConfig.from_env(project_root)
        with closing(store_mod.connect(db)) as conn:
            task_id = (
                task_library.bound_task_id(conn, exclude_session_id)
                if (use_bound_task and exclude_session_id)
                else None
            )
            if cfg.mode == "adaptive" and cfg.renderer != "r0":
                outcome = engine_mod.deliver_context(
                    conn,
                    project_root,
                    query=query,
                    exclude_session_id=exclude_session_id,
                    task_id=task_id,
                    config=cfg,
                )
                if outcome.framed_block:
                    return outcome.framed_block, outcome.included_labels
                return "", []
            brief = brief_mod.build_brief(
                conn,
                project_root,
                query=query,
                budget_tokens=budget_tokens,
                task_id=task_id,
                exclude_session_id=exclude_session_id,
            )
        if brief.included:
            return synthetic_mod.render_brief_block(brief.text), list(brief.included)
    except Exception as exc:  # noqa: BLE001 - a request must still go through without its memory
        print(f"TRACE could not add the engineering brief ({type(exc).__name__})", file=sys.stderr)
        return "", []
    return "", []


def get_message_start_context(
    trace_db_path: str | Path,
    *,
    opencode_db_path: str | Path,
    project_dir: str | Path,
    session_id: str | None = None,
    query: str | None = None,
    use_bound_task: bool = True,
    continuation: bool = False,
    max_items: int = session_context_mod.MAX_ITEMS,
    max_chars: int = session_context_mod.MAX_CHARS,
) -> dict[str, Any]:
    """Assemble the user-channel memory block. Never raises for DB problems."""
    started = time.perf_counter()
    stats: dict[str, Any] = {
        "resolved": False,
        "reason": None,
        "currentSession": None,
        "message_items": 0,
        "finding_items": 0,
        "latency_ms": 0,
    }
    if session_id:
        resolution = {"ok": True, "session_id": session_id, "reason": "hook"}
    else:
        resolution = resolve_current_session(opencode_db_path, project_dir)
    stats["reason"] = resolution["reason"]
    if not resolution["ok"]:
        return {"items": [], "text": "", "truncated": False, "stats": stats}
    from trace_memory.project import TraceUserError

    project = Path(project_dir).resolve()
    db = Path(trace_db_path).absolute()
    try:
        store_mod.require_local_storage(project if db.is_relative_to(project) else db.parent.resolve(), db)
    except (OSError, TraceUserError):
        stats["reason"] = "memory-unavailable"
        return {"items": [], "text": "", "truncated": False, "stats": stats}
    current_sid = resolution["session_id"]
    stats["resolved"] = True
    stats["currentSession"] = current_sid

    # RES-01 + Section 07 Economic Activation Policy: single production gate
    # governing BYPASS vs MEMORY vs deeper fallback in host automatic hooks.
    from memory import context_manager, query_intelligence, worktrees

    try:
        shared = worktrees.recall_db(project, db, current_sid) if db.is_file() else None
    except (OSError, sqlite3.Error):
        shared = None
    is_redundant_cont = has_redundant_continuation(
        shared or db, current_sid, explicit_continuation=continuation, opencode_db_path=opencode_db_path
    )
    eng = query_intelligence.analyze(query or "")
    if is_redundant_cont:
        pathway, _act_reasons = context_manager.assess_activation(
            eng, has_relevant_memory=False, continuation_verified=True, explicit=False
        )
        stats["activation_pathway"] = pathway
        if pathway == "BYPASS":
            stats["reason"] = "native-continuation"
            stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return {"items": [], "text": "", "truncated": False, "stats": stats}

    # Level-1 derived Engineering Brief / Phase 12 Adaptive Engine on task-aware fresh sessions.
    if query:
        pre_pathway, _ = context_manager.assess_activation(
            eng, has_relevant_memory=False, continuation_verified=False, explicit=False
        )
        if pre_pathway == "BYPASS":
            stats["activation_pathway"] = "BYPASS"
            stats["reason"] = "bypass"
            stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return {"items": [], "text": "", "truncated": False, "stats": stats}
        from memory import context_engine as engine_mod

        cfg = engine_mod.ContextDeliveryConfig.from_env(project)
        brief_block, included = try_engineering_brief_block(
            db,
            project,
            query=query,
            exclude_session_id=current_sid,
            use_bound_task=use_bound_task,
        )
        pathway, _act_reasons = context_manager.assess_activation(
            eng,
            has_relevant_memory=bool(brief_block),
            continuation_verified=False,
            explicit=False,
        )
        stats["activation_pathway"] = pathway
        if brief_block:
            items = [{"kind": "brief", "role": label, "text": brief_block} for label in included]
            stats["finding_items"] = len(included)
            stats["mode"] = "adaptive_engine" if (cfg.mode == "adaptive" and cfg.renderer != "r0") else "engineering_brief"
            stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return {
                "items": items,
                "text": brief_block,
                "truncated": False,
                "stats": stats,
            }
        if cfg.mode == "adaptive" and cfg.renderer != "r0":
            stats["mode"] = "adaptive_engine"
            stats["reason"] = "no-applicable-memory"
            stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return {"items": [], "text": "", "truncated": False, "stats": stats}

    result = worktrees.start_context(
        db,
        shared,
        exclude_session_id=current_sid,
        max_items=max_items,
        max_chars=max_chars,
        query=query,
        use_bound_task=use_bound_task,
        project_root=project,
        notes_first=True,
    )
    stats["message_items"] = sum(1 for i in result["items"] if i.get("kind") == "message")
    stats["finding_items"] = sum(1 for i in result["items"] if i.get("kind") == "finding")
    stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    notes = result.get("notes")
    text = (
        synthetic_mod.render_rules_block(notes)
        if notes
        else synthetic_mod.render_user_block(result["items"])
    )
    return {
        "items": result["items"],
        "text": text,
        "truncated": result["truncated"],
        "stats": stats,
    }


def read_query(stream) -> str | None:
    try:
        return stream.buffer.read(8000).decode("utf-8", errors="replace").replace("\0", " ")[:2000]
    except (AttributeError, OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI: print the user-channel block (or nothing). Always fail-open."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Assemble TRACE user-channel memory")
    parser.add_argument("--db", required=True, help="TRACE memory.db path")
    parser.add_argument("--opencode-db", required=True, help="OpenCode opencode.db path")
    parser.add_argument("--project-dir", required=True, help="Project directory to resolve")
    parser.add_argument("--session-id", default=None, help="Current session id (from the hook)")
    query_input = parser.add_mutually_exclusive_group()
    query_input.add_argument("--query", help=argparse.SUPPRESS)
    query_input.add_argument("--query-stdin", action="store_true", help="Read the task prompt from UTF-8 stdin")
    parser.add_argument(
        "--ensure-capture", action="store_true",
        help="catch up and (re)start the capture service before assembling",
    )
    parser.add_argument(
        "--continuation", action="store_true",
        help="indicate the live host session already holds prior completed assistant turns",
    )
    args = parser.parse_args(argv)
    query = read_query(sys.stdin) if args.query_stdin else args.query
    capture: dict = {}
    if args.ensure_capture:
        try:
            from memory import opencode_service as service_mod

            capture = service_mod.get_service(
                Path(args.project_dir), opencode_db_path=Path(args.opencode_db)
            ).ensure_running()
        except Exception as exc:  # noqa: BLE001 - memory must never break OpenCode
            capture = {"status": "error", "message": f"{type(exc).__name__}"}
    problems = io.StringIO()  # The plugin reads stderr as one JSON record.
    try:
        task_aware = os.environ.get("TRACE_TASK_AWARE") != "0"
        with contextlib.redirect_stderr(problems):
            result = get_message_start_context(
                args.db,
                opencode_db_path=args.opencode_db,
                project_dir=args.project_dir,
                session_id=args.session_id,
                query=query if task_aware else None,
                use_bound_task=task_aware,
                continuation=args.continuation,
            )
    except Exception:
        return 0
    stats = dict(result.get("stats", {}))
    if problems.getvalue():
        stats["problems"] = problems.getvalue()[:400].splitlines()
    stats["items"] = len(result.get("items", []))
    stats["chars"] = len(result.get("text", "")) if result.get("text") else 0
    if capture:
        stats["capture"] = capture.get("status")
    sys.stderr.write(json.dumps(stats, sort_keys=True) + "\n")
    text = result["text"] or ""
    if query:
        from memory import dialogue

        if dialogue.names_trace(query):
            try:
                status = dialogue.availability(Path(args.db), used=bool(text))
                text = f"{text}\n\n{status}".strip()
            except (OSError, sqlite3.Error):
                pass  # Memory still arrives without its status.
    if args.session_id and not args.continuation and Path(args.db).is_file():
        from memory import decisions, dialogue

        try:
            decisions.new_opencode_chat(Path(args.db), Path(args.project_dir).resolve(), args.session_id)
            text = f"{text}\n\n{dialogue.notices(Path(args.db), args.session_id, once=False)}".strip()
        except (OSError, ValueError, sqlite3.Error):
            pass  # Memory still arrives without the introduction.
    if text:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
