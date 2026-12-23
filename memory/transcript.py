"""Transcript message model + record/search (Phase 4: transcript memory).

Minimal model: session_id, role, content, timestamp, metadata.
FTS5 for search, bounded results, deterministic ordering.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import NamedTuple

from memory import redact as redact_mod
from memory import store as store_mod
from memory import synthetic

ROLES = frozenset({"user", "assistant", "system", "tool"})
DECISION_WORDS = ("approved", "agreed", "decided", "decision", "must", "never", "requires")

# A message sent while the agent was working belongs to the turn already running.
_STARTS_TURN = "role = 'user' AND json_extract(metadata, '$.mid_turn') IS NULL"

_ACTIVE_EVIDENCE = """NOT EXISTS (
    SELECT 1 FROM event_evidence retired
    WHERE retired.transcript_id = tm.id AND retired.event_id IN (SELECT value FROM json_each(?))
    AND NOT EXISTS (
        SELECT 1 FROM event_evidence active
        WHERE active.transcript_id = tm.id AND active.event_id NOT IN (SELECT value FROM json_each(?))
    )
)"""


@dataclass(frozen=True)
class TranscriptMessage:
    id: int
    session_id: str
    role: str
    content: str
    timestamp: str
    metadata: dict = field(default_factory=dict)
    search_tier: int = field(default=0, repr=False, compare=False)

    def as_record(self) -> dict:
        row = asdict(self)
        del row["search_tier"]
        return row


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_message(
    *,
    session_id: str,
    role: str,
    content: str,
    timestamp: str | None = None,
    metadata: dict | None = None,
    source_id: str | None = None,
) -> dict:
    """Normalize one transcript message or raise ValueError describing the problem."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; expected one of {sorted(ROLES)}")
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a dict or None")
    if source_id is not None and (not isinstance(source_id, str) or not source_id.strip()):
        raise ValueError("source_id must be a non-empty string or None")
    try:
        metadata_text = json.dumps(redact_mod.redact_value(metadata), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"metadata is not JSON-serializable: {exc}") from exc
    return {
        "session_id": session_id.strip(),
        "role": role,
        "content": redact_mod.redact_text(content),
        "timestamp": timestamp or utcnow_iso(),
        "metadata": metadata,
        "metadata_text": metadata_text,
        "source_id": source_id.strip() if source_id else None,
    }


def record_message(conn: sqlite3.Connection, autocommit: bool = True, **fields) -> int:
    """Validate, persist, and index one transcript message; return its id.

    ``source_id`` is the stable identity of the upstream record (an OpenCode
    part/message/session id). When present, recording the same source twice is
    a no-op: the second call returns the existing row's id instead of
    inserting a duplicate. This makes replay after an interrupted capture
    safe even when the monitor's ROWID cursor has rolled back.

    Without a ``source_id`` the call behaves as before and always inserts,
    because nothing can distinguish a genuine repeat from a replay.
    ``autocommit=False`` leaves the transaction open for a caller that batches.
    """
    msg = validate_message(**fields)
    values = (msg["session_id"], msg["role"], msg["content"], msg["timestamp"], msg["metadata_text"])
    columns = "session_id, role, content, timestamp, metadata"
    if msg["source_id"] is None:
        # Plain insert: also works on databases not yet migrated.
        cursor = conn.execute(
            f"INSERT INTO transcript_messages ({columns}) VALUES (?, ?, ?, ?, ?)", values
        )
    else:
        cursor = conn.execute(
            f"INSERT INTO transcript_messages ({columns}, source_id) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(source_id) WHERE source_id IS NOT NULL AND source_id <> '' DO NOTHING",
            (*values, msg["source_id"]),
        )
    if cursor.rowcount == 0:
        # Already recorded from this source. Return the existing id.
        row = conn.execute(
            "SELECT id FROM transcript_messages WHERE source_id = ?", (msg["source_id"],)
        ).fetchone()
        return row[0]
    msg_id = cursor.lastrowid
    store_mod.index_memory_text(
        conn, "transcript_messages_fts", "session_id, role, content",
        (
            msg_id,
            msg["session_id"],
            msg["role"],
            msg["content"],
        ), aliases=store_mod.has_search_aliases(conn, "transcript_messages_fts"),
    )
    if autocommit:
        conn.commit()
    return msg_id


def _row_to_message(row: sqlite3.Row) -> TranscriptMessage:
    return TranscriptMessage(
        id=row["id"],
        session_id=row["session_id"],
        role=row["role"],
        content=row["content"],
        timestamp=row["timestamp"],
        metadata=json.loads(row["metadata"]),
        search_tier=row["search_tier"] if "search_tier" in row.keys() else 0,
    )


def _scope(conn, *, session_id=None, role=None, unassigned_only=False, task_id=None, exclude_session_id=None,
           exclude_superseded=None, conversation_only=False) -> tuple[list[str], list] | None:
    """SQL filters shared by every transcript search; None when the scope cannot match."""
    clauses: list[str] = []
    params: list = []
    if conversation_only:
        clauses.append("tm.role IN ('user', 'assistant')")
    if exclude_superseded and store_mod.has_evidence_schema(conn):
        ids = json.dumps(exclude_superseded)
        clauses.append(_ACTIVE_EVIDENCE)
        params.extend((ids, ids))
    if session_id is not None:
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string or None")
        clauses.append("tm.session_id = ?")
        params.append(session_id.strip())
    if role is not None:
        clauses.append("tm.role = ?")
        params.append(role)
    if task_id is not None:
        if unassigned_only:
            raise ValueError("task_id and unassigned_only are mutually exclusive")
        if not store_mod.has_session_bindings(conn):
            return None
        clauses.append(f"tm.session_id IN ({_BOUND_SESSIONS} AND task_sessions.task_id = ?)")
        params.append(task_id)
    elif unassigned_only and store_mod.has_session_bindings(conn):
        clauses.append(_UNASSIGNED_SESSION)
    if exclude_session_id is not None:
        clauses.append("tm.session_id <> ?")
        params.append(exclude_session_id)
    return clauses, params


def search_messages(
    conn: sqlite3.Connection,
    *,
    session_id: str | None = None,
    role: str | None = None,
    query: str | None = None,
    limit: int = 10,
    unassigned_only: bool = False,
    task_id: str | None = None,
    exclude_session_id: str | None = None,
    decision_only: bool = False,
    exclude_superseded: list[int] | None = None,
    natural: bool = False,
    conversation_only: bool = False,
) -> list[TranscriptMessage]:
    """Narrow bounded retrieval.

    Without a text query results are insertion-ordered. With one, the best
    match comes first and newer messages break ties. Query terms match
    literally; an unusable query raises store.SearchQueryError.
    """
    if role is not None and role not in ROLES:
        raise ValueError(f"unknown role filter {role!r}; expected one of {sorted(ROLES)}")

    scope = _scope(
        conn, session_id=session_id, role=role, unassigned_only=unassigned_only, task_id=task_id,
        exclude_session_id=exclude_session_id, exclude_superseded=exclude_superseded,
        conversation_only=conversation_only,
    )
    if scope is None:
        return []
    clauses, params = scope
    join = ""
    tier, ranking = "0", ()
    order = "tm.id"
    if query is not None and query.strip():
        join = " JOIN transcript_messages_fts ON transcript_messages_fts.rowid = tm.id"
        clauses.append("transcript_messages_fts MATCH ?")
        match, tier, ranking = store_mod.fts_search(
            query, "transcript_messages_fts", natural=natural,
            aliases=store_mod.search_aliases(conn, "transcript_messages_fts", natural=natural),
        )
        if decision_only:
            cues = store_mod.fts_query(" OR ".join(DECISION_WORDS))
            match = f"({match}) AND content : ({cues})"
        params.append(match)
        order = "search_tier, bm25(transcript_messages_fts), tm.id DESC"
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    try:
        rows = conn.execute(
            f"SELECT tm.id, tm.session_id, tm.role, tm.content, tm.timestamp, tm.metadata, {tier} AS search_tier"
            f" FROM transcript_messages tm{join} {where} ORDER BY {order} LIMIT ?",
            (*ranking, *params, store_mod.clamp_limit(limit)),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        raise store_mod.SearchQueryError(f"transcript search failed: {exc}") from exc
    return [_row_to_message(row) for row in rows]


class Turn(NamedTuple):
    """A request and the reply it got."""
    messages: list[TranscriptMessage]
    replaced_by: int | None
    by_meaning: bool = False  # Found by similarity alone, so weaker evidence than shared words.


# Share of the query's informative weight a turn must match. Below it, say nothing.
_MIN_COVERAGE = 0.34
# A turn sharing this much of the query settles it; similar-sounding turns would only add noise.
_CLEAR_COVERAGE = 0.75
_TURN_STOP = store_mod._QUERY_STOP | store_mod._QUESTION_OPENERS | {
    "any", "all", "been", "but", "come", "get", "got", "its", "long", "made", "make", "many", "may", "much",
    "need", "new", "still", "them", "they", "use", "used", "before", "stay", "whether",
    # Function words. Two decisions that share only these are not about the same thing.
    "about", "after", "also", "am", "an", "and", "as", "at", "be", "because", "between", "by", "each", "else", "for",
    "from", "had", "has", "have", "he", "her", "here", "him", "his", "if", "in", "into", "it", "just", "me", "more",
    "most", "my", "no", "not", "now", "of", "off", "on", "only", "onto", "or", "other", "our", "ours", "out", "over",
    "she", "so", "some", "such", "than", "that", "the", "their", "then", "there", "these", "this", "those", "through",
    "to", "too", "under", "until", "up", "us", "very", "via", "was", "we", "were", "while", "with", "within",
    "without", "yes", "yet", "you", "your",
}
# A new policy announces itself; "added X instead of Y" on its own does not retire anything.
_REPLACES = re.compile(r"\b(replac(?:es|ed|ing)|supersed(?:es|ed|ing)|no longer|"
                       r"(?:moved|switched|migrated) (?:\w+ ){0,3}(?:from|off))\b", re.I)


_NOT_REPLACED = re.compile(r"(?:n't|n’t|\bcannot|\bnot|\bnever)\s+(?:\w+\s+){0,2}(?:replac|supersed)", re.I)


def informative_words(text: str) -> list[str]:
    """The words that carry a text's topic, without question words and fillers."""
    return [word for word in re.findall(r"\w+(?:[./-]\w+)*", text.casefold())
            if len(word) > 1 and word not in _TURN_STOP]


def _forms(word: str) -> list[str]:
    if word.isalpha() and len(word) > 3:
        return sorted({word, *store_mod._word_forms(word), *store_mod._verb_forms(word)})
    return [word]


def _turn_terms(text: str) -> dict[str, str]:
    """Map each informative word to an FTS expression covering its regular endings."""
    return {word: " OR ".join(store_mod._fts_literal(form) + ("*" if form.isalpha() and len(form) > 3 else "")
                              for form in _forms(word)) for word in informative_words(text)}


def query_coverage(query: str, text: str) -> float:
    """Share of the query's informative words that the text contains, in any regular form."""
    terms = dict.fromkeys(informative_words(query))
    words = set(informative_words(text))
    found = sum(any(word == form or form.isalpha() and len(form) > 3 and word.startswith(form)
                    for form in _forms(term) for word in words) for term in terms)
    return found / len(terms) if terms else 0.0


def _announced(messages: list[TranscriptMessage]) -> set[str]:
    """What a turn says it replaces: its request and the sentences announcing it, not everything a long reply covers."""
    request = messages[0].content[:300] if messages[0].role == "user" else ""
    sentences = [part for m in messages for part in re.split(r"\n|(?<=[.!?])\s", m.content)
                 if _REPLACES.search(part) and not _NOT_REPLACED.search(part)]
    return set(_turn_terms(" ".join([request, *sentences])).values()) if sentences else set()


def _turn_messages(conn, clauses, params, session, head) -> list[TranscriptMessage]:
    rows = conn.execute(
        f"SELECT tm.* FROM transcript_messages tm WHERE {' AND '.join([*clauses, 'tm.session_id = ?'])}"
        " AND tm.id >= ? AND tm.id < coalesce((SELECT min(id) FROM transcript_messages WHERE session_id = ?"
        f" AND {_STARTS_TURN} AND id > ?), 9223372036854775807) ORDER BY tm.id",
        (*params, session, head, session, head)).fetchall()
    # Rows saved before notices were removed at capture still carry them.
    return [replace(m, content=synthetic.without_host_notices(m.content)) if m.role == "user" else m
            for m in map(_row_to_message, rows) if is_usable(conn, m)]


def _replacements(conn, clauses, params) -> Iterator[list[TranscriptMessage]]:
    """Recent turns that announce a replacement, newest first."""
    rows = conn.execute(
        "SELECT tm.session_id, coalesce((SELECT max(id) FROM transcript_messages WHERE session_id = tm.session_id"
        f" AND {_STARTS_TURN} AND id <= tm.id), tm.id), tm.content FROM transcript_messages tm"
        " JOIN transcript_messages_fts ON transcript_messages_fts.rowid = tm.id"
        f" WHERE {' AND '.join([*clauses, 'transcript_messages_fts MATCH ?'])}"
        " ORDER BY transcript_messages_fts.rowid DESC LIMIT 200",
        (*params, "content : (replac* OR supersed* OR longer OR moved OR switched OR migrated)")).fetchall()
    for session, head, content in rows:
        if _REPLACES.search(content):
            messages = _turn_messages(conn, clauses, params, session, head)
            if messages:
                yield messages


def _similar_turns(conn, query, clauses, params) -> dict[tuple[str, int], float]:
    """Best similarity of each recent turn's request or reply to the query, when a local model is installed."""
    from memory import semantic

    # shortcut: compares the newest 4,000 messages; store vectors per turn if older ones must match by meaning.
    rows = conn.execute(f"SELECT tm.id, tm.session_id, {_STARTS_TURN}, tm.content FROM transcript_messages tm"
                        f" WHERE {' AND '.join(clauses)} ORDER BY tm.id DESC LIMIT 4000", params).fetchall()[::-1]
    scores = semantic.message_scores(conn, query, [(row[0], row[3]) for row in rows])
    heads, best = {}, {}
    for message_id, session, starts_turn, _ in rows:
        if starts_turn or session not in heads:
            heads[session] = message_id
        head = (session, heads[session])
        best[head] = max(best.get(head, 0.0), scores.get(message_id, 0.0))
    return best if scores else {}


def search_turns(conn: sqlite3.Connection, query: str, limit: int = 3, **scope) -> list[Turn]:
    """Prior turns that cover enough of the query, best first; replaced ones last.

    Matching a request returns its reply too: the reply usually holds the answer
    and often shares no words with the question. Takes search_messages' scope filters.
    """
    filters = _scope(conn, conversation_only=True, **scope)
    terms = dict(list(_turn_terms(query).items())[:12])
    if filters is None or not terms:
        return []
    clauses, params = filters
    from memory import semantic

    where = " AND ".join([*clauses, "transcript_messages_fts MATCH ?"])
    # Counting turns would read the whole table; half the newest id is close enough to weigh words.
    total = (conn.execute("SELECT max(id) FROM transcript_messages").fetchone()[0] or 0) // 2
    weights, matched = {}, defaultdict(set)
    for term, match in terms.items():
        # shortcut: a very common word is read from its newest 2,000 hits; persist turn ids if that misses.
        heads = {tuple(row) for row in conn.execute(
            "SELECT tm.session_id, coalesce((SELECT max(id) FROM transcript_messages WHERE session_id ="
            f" tm.session_id AND {_STARTS_TURN} AND id <= tm.id), tm.id) FROM transcript_messages tm"
            " JOIN transcript_messages_fts ON transcript_messages_fts.rowid = tm.id"
            f" WHERE {where} ORDER BY transcript_messages_fts.rowid DESC LIMIT 2000", (*params, f"content : ({match})"))}
        weights[term] = math.log(1 + (max(total, len(heads)) - len(heads) + 0.5) / (len(heads) + 0.5))
        for head in heads:
            matched[head].add(term)
    total_weight = sum(weights.values())
    coverage = {head: sum(weights[term] for term in found) / total_weight for head, found in matched.items()}
    similar = _similar_turns(conn, query, clauses, params)
    by_meaning = set() if max(coverage.values(), default=0) >= _CLEAR_COVERAGE else {
        head for head, score in similar.items()
        if score >= semantic.MIN_TURN_SIMILARITY and coverage.get(head, 0) < _MIN_COVERAGE}
    ranked = sorted(by_meaning.union(head for head, share in coverage.items() if share >= _MIN_COVERAGE),
                    key=lambda head: (coverage.get(head, 0) + similar.get(head, 0), head[1]), reverse=True)
    turns = []
    for session, head in ranked:
        messages = _turn_messages(conn, clauses, params, session, head)
        # A question nobody answered is not evidence.
        if messages and not (messages[-1].role == "user" and messages[-1].content.rstrip().endswith("?")):
            turns.append(messages)
        if len(turns) == max(limit, 6):
            break
    subjects = [set(_turn_terms(" ".join(m.content for m in messages)).values()) for messages in turns]
    # The turn that replaced a decision may not match the question itself, so follow the decision to it.
    known = {messages[0].id for messages in turns}
    announced = [_announced(messages) for messages in turns]
    for messages in _replacements(conn, clauses, params):
        subject = _announced(messages)
        if messages[0].id not in known and any(
            messages[0].id > old[0].id and len(subject & topic) >= 3 for old, topic in zip(turns[:limit], subjects[:limit])
        ):
            turns.insert(0, messages)
            subjects.insert(0, set(_turn_terms(" ".join(m.content for m in messages)).values()))
            announced.insert(0, subject)
            break
    result = []
    for i, messages in enumerate(turns):
        newer = [other[0].id for j, other in enumerate(turns) if other[0].id > messages[0].id
                 and len(subjects[i] & announced[j]) >= 3]
        result.append(Turn(messages, min(newer, default=None),
                           (messages[0].session_id, messages[0].id) in by_meaning))
    return sorted(result, key=lambda turn: turn.replaced_by is not None)[:limit]


def get_session_messages(
    conn: sqlite3.Connection,
    session_id: str,
    limit: int = 50,
) -> list[TranscriptMessage]:
    """Retrieve all messages for a session, ordered by insertion (deterministic)."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    rows = conn.execute(
        "SELECT id, session_id, role, content, timestamp, metadata"
        " FROM transcript_messages"
        " WHERE session_id = ? ORDER BY id LIMIT ?",
        (session_id.strip(), store_mod.clamp_limit(limit)),
    ).fetchall()
    return [_row_to_message(row) for row in rows]


# Captured OpenCode parts that are status markers, not conversation.
NON_CONVERSATIONAL_PART_TYPES = ("step-finish", "step-start", "tool", "reasoning")


def is_usable(conn: sqlite3.Connection, msg: TranscriptMessage) -> bool:
    """Complete conversation text from a main session, not TRACE's own output."""
    return bool(msg.content.strip() and msg.role in ("user", "assistant")
                and not msg.metadata.get("incomplete")
                and msg.metadata.get("part_type") not in NON_CONVERSATIONAL_PART_TYPES
                and not synthetic.is_synthetic_memory_text(msg.content)
                and not session_parent(conn, msg.session_id))


def get_recent_conversation(
    conn: sqlite3.Connection,
    session_id: str,
    limit: int = 10,
    *,
    exclude_superseded: list[int] | None = None,
) -> list[TranscriptMessage]:
    """The newest ``limit`` user/assistant messages of a session, oldest first.

    Status rows captured from OpenCode (``step-finish`` reasons such as
    "tool-calls"/"stop", step markers) are excluded in SQL so they can never
    use up the budget, including rows stored by older capture versions.
    Text from an abandoned turn (``metadata.incomplete``) stays searchable
    but is never offered as conversation: it can stop mid-sentence.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    placeholders = ", ".join("?" for _ in NON_CONVERSATIONAL_PART_TYPES)
    active_clause = ""
    retired = ()
    if exclude_superseded and store_mod.has_evidence_schema(conn):
        active_clause = f" AND {_ACTIVE_EVIDENCE}"
        retired = (json.dumps(exclude_superseded),) * 2
    rows = conn.execute(
        "SELECT id, session_id, role, content, timestamp, metadata"
        " FROM transcript_messages tm"
        " WHERE session_id = ? AND role IN ('user', 'assistant')"
        " AND trim(content) <> ''"
        " AND COALESCE(json_extract(CASE WHEN json_valid(metadata) THEN metadata END,"
        f" '$.part_type'), '') NOT IN ({placeholders})"
        " AND NOT COALESCE(json_extract(CASE WHEN json_valid(metadata) THEN metadata END,"
        " '$.incomplete'), 0)"
        f"{active_clause} ORDER BY id DESC LIMIT ?",
        (session_id.strip(), *NON_CONVERSATIONAL_PART_TYPES, *retired, store_mod.clamp_limit(limit)),
    ).fetchall()
    return [_row_to_message(row) for row in reversed(rows)]


def newest_messages(conn: sqlite3.Connection, limit: int) -> list[TranscriptMessage]:
    """Newest usable user and assistant messages outside private tasks, without host notices."""
    clauses, params = _scope(conn, conversation_only=True, unassigned_only=True)
    rows = conn.execute(f"SELECT tm.* FROM transcript_messages tm WHERE {' AND '.join(clauses)}"
                        " ORDER BY tm.id DESC LIMIT ?", (*params, limit)).fetchall()
    return [replace(m, content=synthetic.without_host_notices(m.content)) if m.role == "user" else m
            for m in map(_row_to_message, rows) if is_usable(conn, m)]


def session_parent(conn: sqlite3.Connection, session_id: str) -> str | None:
    """Parent session id recorded at capture time (subagent sessions), if any."""
    row = conn.execute(
        "SELECT metadata FROM transcript_messages WHERE session_id = ? AND role = 'system'"
        " AND source_id = ? LIMIT 1",
        (session_id, f"session:{session_id}"),
    ).fetchone()
    if not row:
        return None
    try:
        meta = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    parent = meta.get("parent_id") if isinstance(meta, dict) else None
    return parent or None


_BOUND_SESSIONS = (
    "SELECT marker.session_id FROM task_sessions"
    # CROSS keeps the small table first; the planner otherwise scans every message.
    " CROSS JOIN transcript_messages AS marker ON marker.id = task_sessions.transcript_id"
    " WHERE marker.source_id = ('session:' || marker.session_id)"
)
_UNASSIGNED_SESSION = f"tm.session_id NOT IN ({_BOUND_SESSIONS})"


def list_sessions(conn: sqlite3.Connection, limit: int = 50, *, unassigned_only: bool = False) -> list[dict]:
    """List distinct session_ids with message counts, newest first."""
    where = f" WHERE {_UNASSIGNED_SESSION}" if unassigned_only and store_mod.has_session_bindings(conn) else ""
    rows = conn.execute(
        "SELECT session_id, COUNT(*) as count, MAX(timestamp) as last_activity"
        f" FROM transcript_messages tm{where}"
        " GROUP BY session_id"
        # Timestamps have one-second precision; ties go to the latest insert.
        " ORDER BY last_activity DESC, MAX(id) DESC"
        " LIMIT ?",
        (store_mod.clamp_limit(limit),),
    ).fetchall()
    return [dict(row) for row in rows]


def count_messages(conn: sqlite3.Connection) -> int:
    """Total transcript message count."""
    return conn.execute("SELECT COUNT(*) FROM transcript_messages").fetchone()[0]
