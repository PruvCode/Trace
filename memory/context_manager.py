"""Adaptive context management: necessity assessment, session ledger, delta.

One coordinator over the existing engines. Automatic context injection
can be bypassed when unnecessary; explicit retrieval is never bypassed.
Deduplication is scoped to (project, session, epoch): a host that does
not report compaction/reset cannot be assumed to retain delivered
evidence, so suppression only applies inside an explicitly managed
epoch supplied by the caller.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

ROUTES = ("BYPASS", "MEMORY_ONLY", "EXACT_LOOKUP", "TARGETED_RETRIEVAL",
          "DEEP_RETRIEVAL", "HANDOFF_RECOVERY")
ACTIVATION_PATHWAYS = ("BYPASS", "MEMORY", "LOCATION", "TARGETED", "DEEP")
_ROUTE_TO_PATHWAY = {
    "BYPASS": "BYPASS",
    "MEMORY_ONLY": "MEMORY",
    "HANDOFF_RECOVERY": "MEMORY",
    "EXACT_LOOKUP": "LOCATION",
    "TARGETED_RETRIEVAL": "TARGETED",
    "DEEP_RETRIEVAL": "DEEP",
}
ROUTE_BUDGET_TOKENS = {
    "BYPASS": 0,
    "MEMORY_ONLY": 256,
    "MEMORY": 256,
    "EXACT_LOOKUP": 512,
    "LOCATION": 512,
    "TARGETED_RETRIEVAL": 1024,
    "TARGETED": 1024,
    "DEEP_RETRIEVAL": 2048,
    "DEEP": 2048,
    "HANDOFF_RECOVERY": 1024,
}
_HISTORY_SIGNAL = re.compile(
    r"\b(previous|earlier|previously|decided|decision|restore|resume|continue|handoff|"
    r"where were we|again|used to|originally|why did)\b", re.I)
_HANDOFF_SIGNAL = re.compile(r"\b(resume|continue|handoff|where were we|pick up)\b", re.I)

_MAX_RECEIPTS = 10_000

# Phase 11 utility-aware delta (D-P11-12): suppressing a repeat only pays
# when the repeated payload is large enough that resend cost exceeds the
# interpretation overhead of a delta note. Small responses are always
# resent in full (Mode A); suppression applies only above this
# reference-token size (Mode C), within a caller-managed session+epoch.
MIN_SUPPRESS_REF_TOKENS = 256


def card_ref_tokens(card: dict) -> int:
    from memory import context_optimizer

    return context_optimizer.estimate_tokens(
        json.dumps(card, ensure_ascii=True, separators=(",", ":"), default=str))


def assess(eng, *, explicit: bool = False, symbols=(), file: str | None = None):
    """Deterministic necessity route for a query. Returns (route, reasons)."""
    reasons = []
    text = eng.raw_text or ""
    if _HANDOFF_SIGNAL.search(text) and not explicit:
        return "HANDOFF_RECOVERY", ["continuation language in request"]
    if eng.intent == "historical" or _HISTORY_SIGNAL.search(text):
        if not eng.stack_frames and len(eng.mentioned_paths) == 0 and not symbols:
            reasons.append("historical reference without repository anchors")
            return "MEMORY_ONLY", reasons
    if symbols or eng.intent == "exact_symbol":
        return "EXACT_LOOKUP", ["exact symbol request"]
    if file or eng.explicit_scope:
        return "TARGETED_RETRIEVAL", ["explicit file scope"]
    if eng.is_complex:
        deep = (eng.intent in ("failure_localization", "change_impact", "mixed")
                or len(eng.mentioned_paths) >= 2 or eng.stack_frames)
        route = "DEEP_RETRIEVAL" if deep else "TARGETED_RETRIEVAL"
        return route, [f"complex intent: {eng.intent}"]
    words = re.findall(r"[^\W\d][\w]*", text or "")
    if (not explicit and eng.word_count <= 8 and not eng.symbols and not eng.mentioned_paths
            and not any(len(w) >= 6 for w in words)):
        # No distinctive token that could match prior memory either.
        return "BYPASS", ["short self-contained request without anchors or distinctive terms"]
    return "TARGETED_RETRIEVAL", ["default targeted route"]


def assess_activation(
    eng,
    *,
    has_relevant_memory: bool = False,
    continuation_verified: bool = False,
    explicit: bool = False,
    symbols=(),
    file: str | None = None,
):
    """Deterministic economic activation policy over the five pathways:
    BYPASS, MEMORY, LOCATION, TARGETED, DEEP.

    Never performs an extra inference call and never treats unknown host
    context retention as verified continuation.
    """
    if continuation_verified and not explicit:
        return "BYPASS", ["verified uncompacted native continuation retains context"]
    route, reasons = assess(eng, explicit=explicit, symbols=symbols, file=file)
    pathway = _ROUTE_TO_PATHWAY.get(route, "TARGETED")
    if not explicit and pathway in ("BYPASS", "TARGETED"):
        if has_relevant_memory and not eng.is_complex and not file and not symbols and not eng.mentioned_paths:
            return "MEMORY", ["applicable historical memory without deeper retrieval anchors"]
        if not has_relevant_memory and pathway == "BYPASS":
            return "BYPASS", reasons
    return pathway, reasons


def budget_for(route: str, requested: int | None = None) -> int | None:
    """Reference-token budget (chars/4 estimate) for a route."""
    base = ROUTE_BUDGET_TOKENS.get(route)
    if requested is not None:
        return int(requested) if base is None else min(base, int(requested))
    return base


def project_id_for(project) -> str:
    return hashlib.sha256(str(Path(project).resolve()).encode()).hexdigest()[:16]


def evidence_id(card: dict, project) -> str:
    payload = [
        project_id_for(project),
        card.get("file"),
        card.get("id") or card.get("symbol") or card.get("target"),
        tuple(card.get("lines") or ()),
        hashlib.sha256((card.get("code") or "").encode()).hexdigest() if card.get("code") else "",
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _ensure(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS context_receipts(
            project_id TEXT NOT NULL, session_id TEXT NOT NULL, epoch TEXT NOT NULL,
            evidence_id TEXT NOT NULL, delivered_at REAL NOT NULL,
            PRIMARY KEY(project_id, session_id, epoch, evidence_id))
    """)


def filter_delta(conn, project, session_id: str, epoch: str, cards: list[dict]):
    """Split cards into (new, suppressed_count) for this session+epoch."""
    if not session_id:
        return list(cards), 0
    _ensure(conn)
    pid = project_id_for(project)
    known = {row[0] for row in conn.execute(
        "SELECT evidence_id FROM context_receipts WHERE project_id=? AND session_id=? AND epoch=?",
        (pid, session_id, epoch))}
    fresh, suppressed = [], 0
    for card in cards:
        if evidence_id(card, project) in known and card_ref_tokens(card) > MIN_SUPPRESS_REF_TOKENS:
            suppressed += 1
        else:
            fresh.append(card)
    return fresh, suppressed


def record_delivered(conn, project, session_id: str, epoch: str, cards) -> int:
    if not session_id or not cards:
        return 0
    _ensure(conn)
    pid = project_id_for(project)
    now = time.time()
    rows = [(pid, session_id, epoch, evidence_id(c, project), now) for c in cards]

    def _write():
        conn.executemany(
            "INSERT OR IGNORE INTO context_receipts VALUES (?,?,?,?,?)", rows)
        total = conn.execute("SELECT COUNT(*) FROM context_receipts").fetchone()[0]
        if total > _MAX_RECEIPTS:
            conn.execute(
                "DELETE FROM context_receipts WHERE rowid IN "
                "(SELECT rowid FROM context_receipts ORDER BY delivered_at LIMIT ?)",
                (total - _MAX_RECEIPTS,))

    if conn.in_transaction:
        _write()  # caller's transaction owns commit/rollback
    else:
        with conn:
            _write()
    return len(rows)
