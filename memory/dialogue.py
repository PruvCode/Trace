"""Shared capture and recall for hosts that deliver text in lifecycle events."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from memory import choices, message_context, redact, store, synthetic, transcript

MAX_MESSAGE_CHARS = 8_000
MAX_CONTEXT_CHARS = 3_000
_NAMED = re.compile(r"\btrace[\s_-]*(?:memory|recall)\b", re.I)
_STATUS = f"{synthetic.SYNTHETIC_LABEL} - STATUS]"
MAX_TURN_LOG_BYTES = 64 * 1024 * 1024
_ANTIGRAVITY_LOGS = ("transcript_full.jsonl", "transcript.jsonl")
# How each host's log records that it replaced older messages with a summary.
_COMPACTED = re.compile(rb'"compact_boundary"|"type":\s*"CHECKPOINT"')
_INTRODUCED = "introduction"
_BRIEF_LINE = re.compile(r"^- (?:\[((?:STALE|FRESHNESS UNKNOWN) - )?[^\]\n]*?(?:#(\d+))?\]:? )?(.*)$", re.M)
# What a chat was last told about one memory. SAID means the chat made the decision itself.
_SAID, _PLAIN, _STALE, _UNKNOWN = 0, 1, 2, 3


def _source_id(host: str, session: str, role: str, turn: str) -> str:
    identity = json.dumps([session, role, turn], ensure_ascii=True)
    return f"{host}:hook:{hashlib.sha256(identity.encode()).hexdigest()}"


def _antigravity_log(session: str, payload: dict) -> Path | None:
    """This chat's own log. Prefer the full one, because the other shortens long messages."""
    raw = payload.get("transcriptPath")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        return None
    path = Path(raw)
    folder = (session.removeprefix("antigravity:"), ".system_generated", "logs")
    if path.name not in _ANTIGRAVITY_LOGS or path.parent.parts[-3:] != folder:
        return None
    return next((log for name in _ANTIGRAVITY_LOGS if (log := path.with_name(name)).is_file()), None)


def antigravity_turn(session: str, payload: dict) -> tuple[str | None, str, str | None]:
    """The last message's identity, then the finished reply to it and that reply's identity.

    Antigravity's hooks carry neither message IDs nor replies. Only its chat log has them.
    """
    turn, reply, reply_id = None, "", None
    log = _antigravity_log(session, payload)
    try:
        handle = log.open("rb") if log else None
    except OSError:
        handle = None
    if handle is None:
        return turn, reply, reply_id
    with handle:
        handle.seek(max(0, log.stat().st_size - MAX_TURN_LOG_BYTES))
        for line in handle:
            if b'"USER_INPUT"' not in line and b'"PLANNER_RESPONSE"' not in line:
                continue
            try:
                row = json.loads(line)
                kind, step = row["type"], f"{row['step_index']}:{row['created_at']}"
            except (ValueError, KeyError, TypeError, RecursionError):
                continue  # A line cut short, or one that only quotes the marker.
            if kind == "USER_INPUT":
                turn, reply, reply_id = step, "", None
            elif kind == "PLANNER_RESPONSE":
                # Text sent along with a tool call is progress, not the finished reply.
                text = row.get("content")
                done = row.get("status") == "DONE" and not row.get("tool_calls") and isinstance(text, str)
                reply, reply_id = (text, step) if done else ("", None)
    return turn, reply, reply_id


def is_saved(db: Path, host: str, session: str, role: str, content: str, turn: str | None) -> bool:
    source_id = _source_id(host, session, role, turn or redact.redact_text(content))
    with closing(store.connect(db)) as conn:
        store.ensure_capture_schema(conn)
        return conn.execute("SELECT 1 FROM transcript_messages WHERE source_id = ?", (source_id,)).fetchone() is not None


def _session_log(host: str, session: str, payload: dict) -> Path | None:
    if host == "antigravity":
        return _antigravity_log(session, payload)
    raw = payload.get("transcript_path")
    if host != "claude" or not isinstance(raw, str) or not Path(raw).is_absolute():
        return None
    path = Path(raw)
    return path if path.name == f"{session.removeprefix('claude:')}.jsonl" and path.is_file() else None


def open_turn(db: Path, host: str, session: str, turn: str | None, payload: dict) -> None:
    """Note where the host's log stands, so the end of the turn reads only what the turn added."""
    log = _session_log(host, session, payload)
    if turn is None or log is None:
        return
    with closing(store.connect(db)) as conn, conn:
        store.ensure_capture_schema(conn)
        previous = store.get_all_monitor_cursors(conn, session).values()
        if previous and _compacted(log, max(previous)):
            conn.execute("DELETE FROM monitor_cursors WHERE project_name = ?", (_delivered_scope(session),))
        conn.execute("DELETE FROM monitor_cursors WHERE project_name = ?", (session,))
        store.set_monitor_cursors(conn, session, {turn: log.stat().st_size})


def _compacted(log: Path, start: int) -> bool:
    """True when the host shortened this chat since ``start``, so earlier memory may be gone from it."""
    try:
        with log.open("rb") as handle:
            handle.seek(max(start, log.stat().st_size - MAX_TURN_LOG_BYTES))
            return any(_COMPACTED.search(line) for line in handle)
    except OSError:
        return False


def capture_mid_turn(db: Path, host: str, session: str, turn: str | None, payload: dict) -> bool:
    """Save what the user sent, or answered in a question window, while Claude Code was working.

    No prompt hook fires for those; only the host's own log has them. A turn that
    began while capture was paused was never opened, so nothing in it is read.
    """
    log = _session_log(host, session, payload) if host == "claude" else None
    if turn is None or log is None:
        return False
    with closing(store.connect(db)) as conn:
        store.ensure_capture_schema(conn)
        start = store.get_all_monitor_cursors(conn, session).get(turn)
        opened = conn.execute("SELECT 1 FROM transcript_messages WHERE source_id = ?",
                              (_source_id(host, session, "user", turn),)).fetchone()
    if start is None:
        return False
    saved = False
    try:
        handle = log.open("rb")
    except OSError:
        return False  # The reply is still saved when the log cannot be read.
    with handle:
        handle.seek(max(start, log.stat().st_size - MAX_TURN_LOG_BYTES))
        for line in handle:
            if b'"queued_command"' not in line and b'"answers"' not in line:
                continue
            answers = None
            try:
                row = json.loads(line)
                if "toolUseResult" in row:
                    answers = [] if row.get("isSidechain") else choices.from_question_tool(row["toolUseResult"])
                    row["attachment"] = {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": "human"},
                                         "prompt": "\n".join(answer.text for answer in answers)}
                    answers = [{**answer.as_record(), "settles": choices.settles_design(answer)} for answer in answers]
                item = row["attachment"]
                if (item["type"] != "queued_command" or item["commandMode"] != "prompt"
                        or item["origin"]["kind"] != "human" or row.get("isSidechain")):
                    continue
                text, key, sent = item["prompt"], row["uuid"], row["timestamp"]
                if isinstance(text, list):
                    text = "\n".join(part["text"] for part in text if part.get("type") == "text")
                sent = datetime.fromisoformat(sent).astimezone(timezone.utc).isoformat(timespec="seconds")
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue  # A line cut short, or one that only quotes the marker.
            if isinstance(text, str) and isinstance(key, str):
                saved |= capture(db, host, session, "user", text, key, sent=sent, mid_turn=opened is not None, answers=answers)
    return saved


def capture(db: Path, host: str, session: str, role: str, content: str, turn: str | None,
            *, sent: str | None = None, mid_turn: bool = False, answers: list[dict] | None = None) -> bool:
    if not content.strip() or synthetic.is_synthetic_memory_text(content):
        return False
    clean = redact.redact_text(content)
    # Shortcut: replay is content-deduplicated when the host supplies no stable turn ID.
    source_id = _source_id(host, session, role, turn or clean)
    metadata = {"agent": host, "source": "native_hook", **({"mid_turn": True} if mid_turn else {}),
                **({"answers": redact.redact_value(answers)} if answers else {})}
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
                    content=clean[:MAX_MESSAGE_CHARS], metadata=metadata,
                    source_id=source_id, timestamp=sent,
                )
            return True
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("capture retry must save or raise")


def _assemble(db: Path, session: str, query: str) -> tuple[str, dict]:
    """The engineering brief and matching history for a request. Either can be empty."""
    from memory import worktrees

    clean_query = redact.redact_text(query)[:2_000]
    project_root = db.parent.parent if db.parent.name == ".agent-memory" else None
    shared = worktrees.recall_db(project_root, db, session)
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
    # The brief may already quote a matching message, or the decision that is nearly all it says.
    quoted = [text for _warning, _number, text in _BRIEF_LINE.findall(brief_block)]

    def is_new(text: str) -> bool:
        text = " ".join(text.split())
        said = [line for line in quoted if line and line in text]
        for line in said:
            text = text.replace(line, " ")
        return text not in brief_block and (not said or len(transcript.informative_words(text)) > 3)

    result = {**result, "items": [item for item in result["items"] if is_new(str(item["text"]))]}
    if (not brief_block and not result.get("notes") and not result["stats"].get("relevant_items")
            and session and message_context.has_redundant_continuation(shared or db, session)):
        result = {**result, "items": []}  # Recent but unrelated messages only help a chat that is starting.
    return brief_block, result


def _render(brief_block: str, result: dict) -> str:
    history = result.get("notes") or synthetic.render_user_block(result["items"])
    if not brief_block:
        return history
    # The brief carries recorded decisions; add the matching conversation when it fits.
    combined = f"{brief_block}\n{history}"
    return combined if (history and result["stats"].get("relevant_items")
                        and len(combined) <= MAX_CONTEXT_CHARS) else brief_block


def recall(db: Path, session: str, query: str) -> str:
    return "" if message_context.small_talk(query) else _render(*_assemble(db, session, query))


def names_trace(text: str) -> bool:
    """Whether a request asks about this product, not about tracing in general."""
    return bool(_NAMED.search(text))


def availability(db: Path | None, session: str = "", *, reason: str = "", used: bool = False) -> str:
    """Facts for an agent that would otherwise say TRACE is not in use, or that it is when it is not."""
    if reason:
        return f"{_STATUS} TRACE Memory is installed on this computer but not running for this session: {reason}"
    count, last = 0, None
    if db is not None and db.is_file():
        with closing(store.connect(db)) as conn:
            store.ensure_capture_schema(conn)
            count, last = conn.execute(
                "SELECT count(*), max(timestamp) FROM transcript_messages WHERE role IN ('user','assistant')").fetchone()
            keys = store.get_all_monitor_cursors(conn, _delivered_scope(session)) if session else {}
            used = used or any(sent and key != _INTRODUCED and not key.startswith("review:") for key, sent in keys.items())
    saved = f"{count} messages are saved, the latest at {last}." if count else "No messages are saved yet."
    given = "has already added saved context to this chat" if used else "has not needed to add saved context to this chat yet"
    return (f"{_STATUS} TRACE Memory is active for this project. In the background it saves requests and replies "
            f"on this computer and adds relevant saved context to requests. {saved} It {given}. "
            "If asked whether TRACE is in use, answer from these facts.")


# A hook reaches the agent even when the host has not approved the MCP server that would introduce TRACE.
INTRODUCTION = (
    f"{synthetic.SYNTHETIC_LABEL} - INTRODUCTION] TRACE Memory runs in this project. It saves this chat on this computer and "
    "adds matching context from earlier chats and other agents to requests, in blocks marked TRACE. If you have its tools "
    "(server trace-memory), use them without being asked: search TRACE before working out again why something was done, and "
    "save a decision with record_event (type decision) once it is settled, by the user or by you while working. Say what was "
    "decided and why in full, never just \"option 2\". TRACE attaches the message and the changed files, and tells you when the user should review.")


def notices(db: Path, session: str, prompt: str = "", *, introduce: bool = True, once: bool = True) -> str:
    """What the agent should know besides memory: that TRACE is here, and whether a review is due.

    Each is said once per chat. OpenCode does not keep what was added, so it needs both every time (once=False).
    """
    from memory import decisions

    told = _delivered_scope(session)
    with closing(store.connect(db)) as conn:
        store.ensure_capture_schema(conn)
        review = decisions.review_key(conn, session)
        due = {_INTRODUCED: INTRODUCTION if introduce else "", review: decisions.request(conn, session) if review else ""}
        seen = store.get_all_monitor_cursors(conn, told) if once else {}
        fresh = {key: text for key, text in due.items() if text and key not in seen}
        if once and fresh:
            store.set_monitor_cursors(conn, told, dict.fromkeys(fresh, 1))
        unclear = decisions.unclear_answer(conn, session, prompt)
    return "\n\n".join(filter(None, [*fresh.values(), unclear]))


def _delivered_scope(session: str) -> str:
    return f"delivered:{session}"


def _key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def already_in_chat(conn: sqlite3.Connection, session: str, saved: dict[int, str]) -> None:
    """Do not send decisions back to the chat they were just made in."""
    store.set_monitor_cursors(conn, _delivered_scope(session),
                              {_key(f"{number}|{' '.join(text.split())}"): _SAID for number, text in saved.items()})


def deliver(db: Path, session: str, query: str) -> str:
    """``recall`` for a live chat, without what this chat already received."""
    if message_context.small_talk(query):
        return ""
    brief_block, result = _assemble(db, session, query)

    def item_key(item: dict) -> str:
        return _key(f"{item.get('event_id')}|{item['text']}")

    def item_told(item: dict) -> int:
        return {"stale": _STALE, "unknown": _UNKNOWN}.get(item.get("checked"), _PLAIN)

    def brief_told() -> dict[str, int]:  # The same fact has the same key in the brief and in the history.
        told = {_key(f"{number or None}|{text}"): _STALE if warning.startswith("STALE") else _UNKNOWN if warning else _PLAIN
                for warning, number, text in _BRIEF_LINE.findall(brief_block)}
        # A block without list lines is one memory: compare it with the last one that was sent.
        return told or {"brief": int(_key(brief_block)[:12], 16)}

    with closing(store.connect(db)) as conn:
        store.ensure_capture_schema(conn)
        seen = store.get_all_monitor_cursors(conn, _delivered_scope(session))

    def known(key: str, told: int) -> bool:
        """The chat has this memory, and what it was told about its freshness is still true."""
        return seen.get(key) in (told, _SAID)

    sent = brief_told() if brief_block else {}
    if all(known(key, told) for key, told in sent.items()):
        brief_block, sent = "", {}
    if result.get("notes"):
        if _key(result["notes"]) in seen:
            result = {**result, "notes": "", "items": []}
    else:
        result = {**result, "items": [
            item for item in result["items"] if item_key(item) not in sent and not known(item_key(item), item_told(item))]}
    block = _render(brief_block, result)
    if not block:
        return ""
    if block != brief_block:
        sent |= {_key(result["notes"]): _PLAIN} if result.get("notes") else {
            item_key(item): item_told(item) for item in result["items"]}
    try:
        with closing(store.connect(db)) as conn:
            store.set_monitor_cursors(conn, _delivered_scope(session), sent)
    except sqlite3.Error:
        pass  # At worst the next request repeats this memory.
    return block
