"""Decisions a person may want to keep, found in saved conversations.

memory.decisions saves the ones from finished turns, unconfirmed. The rest are worked out from
the transcript each time they are listed, so only a rejection has to be stored.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from memory import choices, episodic, redact, store, transcript

MAX_MESSAGES = 2000
SOURCE = "suggestion:"
MAX_TEXT = 300
MAX_TYPED = 1500  # a longer user message is usually a pasted document

_DECIDED = re.compile(
    r"^(?:decision|decided|agreed|policy)\s*[:–-]"
    r"|\b(?:we|i)(?:['’]ve| have)? (?:decided|agreed|chose|settled on|standardi[sz]ed on)\b"
    r"|\blet['’]s (?:go with|use|stick with|switch to|keep)\b"
    r"|\bwe(?:['’]re| are) (?:going with|switching to|sticking with)\b"
    r"|\bwe(?:['’]ll| will) (?:go with|use|stick with|switch to|keep)\b", re.I)
# Only the user's instructions bind; an assistant saying "never" is usually explaining something.
_INSTRUCTED = re.compile(
    r"(?:^|[,;]\s*|\b(?:and|but|so|again),?\s+)(?:please\s+)?(?:don['’]t|do not|never|always)\s+\w+"
    r"|\b(?:from now on|going forward)\b|\bmust (?:not|never|always)\b|\buse\b.{1,60}\binstead of\b", re.I)
_UNSETTLED = re.compile(
    r"\?\s*$|\b(?:should (?:we|i)|could|might|maybe|perhaps|would you|do you want|want me to|if you(?:['’]d)? like"
    r"|for example|e\.g\.|don['’]t (?:know|think|understand|worry|see|mind|have|need|want)|do not (?:know|think|understand))\b", re.I)
# Code, quotes, tables, command output and pasted documents are not the speaker's own statements.
_NOT_SPEECH = re.compile(r"```.*?(?:```|\Z)|<([a-z][\w-]*)[^>\n]*>.*?</\1>|^[ \t]*[>|].*$", re.S | re.M)


def _sentences(content: str) -> list[str]:
    parts = re.split(r"\n|(?<=[.!?])\s+", _NOT_SPEECH.sub("\n", content))
    return [re.sub(r"^\s*(?:[-*#]+|\d+[.)])\s+|\*\*|__", "", part).strip() for part in parts]


def _states_decision(role: str, text: str) -> bool:
    # "Let's use option 2" says nothing without its question. memory.choices reads the two together.
    return (len(text) <= MAX_TEXT and len(transcript.informative_words(text)) >= 2 and not _UNSETTLED.search(text)
            and not choices.is_reference(text)
            and bool(_DECIDED.search(text) or role == "user" and _INSTRUCTED.search(text)))


def _key(text: str) -> str:
    return hashlib.sha256(" ".join(transcript.informative_words(text)).encode()).hexdigest()[:8]


def _rejected(conn: sqlite3.Connection) -> set[str]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rejected_suggestions'").fetchone():
        return set()
    return {row[0] for row in conn.execute("SELECT key FROM rejected_suggestions")}


def pending(conn: sqlite3.Connection, messages: list[transcript.TranscriptMessage] | None = None) -> list[dict]:
    """Statements that read like decisions and are neither recorded nor rejected, newest first."""
    store.ensure_capture_schema(conn)
    skip = _rejected(conn) | {row[0].removeprefix(SOURCE) for row in conn.execute(
        "SELECT source_id FROM events WHERE source_id LIKE ?", (SOURCE + "%",))}
    recorded = [str(row[0]) for row in conn.execute(
        "SELECT json_extract(payload, '$.message') FROM events WHERE type = 'decision' AND json_valid(payload)") if row[0]]
    backing = {row[0] for row in conn.execute(
        "SELECT transcript_id FROM event_evidence JOIN events ON events.id = event_id"
        " WHERE type = 'decision' AND transcript_id IS NOT NULL")} if store.has_evidence_schema(conn) else set()
    found = {}
    for message in transcript.newest_messages(conn, MAX_MESSAGES) if messages is None else messages:
        if message.id in backing or "answers" in message.metadata or message.role == "user" and len(message.content) > MAX_TYPED:
            continue
        for sentence in _sentences(message.content):
            if not _states_decision(message.role, sentence):
                continue
            text = redact.redact_text(sentence)
            key = _key(text)
            if key in skip or key in found or any(transcript.query_coverage(text, known) >= 0.75 for known in recorded):
                continue
            found[key] = {"id": key, "text": text, "said_by": message.role, "message_id": message.id,
                          "timestamp": message.timestamp}
    return list(found.values())


def _find(conn: sqlite3.Connection, key: str) -> dict:
    match = next((item for item in pending(conn) if item["id"] == key), None)
    if match is None:
        raise ValueError(f"no pending suggestion {key!r}")
    return match


def accept(conn: sqlite3.Connection, project: Path, key: str, message: str | None = None) -> int:
    """Record a suggestion as a decision, linked to the message it came from."""
    item = _find(conn, key)
    return episodic.record_event(
        conn, type="decision", source="agent", repo=project.name, source_id=SOURCE + key, project_root=project,
        payload={"message": (message or item["text"]).strip(), "status": "verified"},
        evidence=[{"type": "transcript", "message_id": item["message_id"]}])


def reject(conn: sqlite3.Connection, key: str) -> None:
    _find(conn, key)
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS rejected_suggestions (key TEXT PRIMARY KEY)")
        conn.execute("INSERT OR IGNORE INTO rejected_suggestions VALUES (?)", (key,))
