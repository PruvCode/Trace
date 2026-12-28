"""Derived compact engineering brief (Phase 11).

A read-time projection of canonical TRACE memory — never a second source
of truth. It assembles the minimum sufficient historical engineering
context for a fresh session:

- ACTIVE CONSTRAINTS: explicit user requirements (transcript, role=user),
  approved project rules, and active episodic decisions, authority-ranked.
  Superseded records are excluded here (counted, retained in history).
  Assistant suggestions are never promoted to active constraints.
- PREVIOUSLY REJECTED: failed/rejected attempt records and explicit user
  rejections from conversation history.
- CURRENT STATE: verified findings whose linked source is still fresh. Findings that cannot be
  compared with their source are listed apart.
- UNCERTAINTY: stale/deleted source-linked findings and conflicts.
  A decision/requirement stays active even when linked source changed
  (the code may violate the requirement); only source-derived facts go
  stale. This distinction is deliberate (§72).

Budgets are reference tokens (context_optimizer.estimate_tokens, full
serialized text, tokenizer identity reported). Items are included whole
or omitted whole — a decision is never truncated to fit an arbitrary
budget; the top-ranked constraint is always included whole even when it
alone exceeds the budget (flagged via over_budget).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from memory import (
    context_optimizer,
    episodic,
    freshness,
    query_intelligence,
    redact as redact_mod,
    relevance,
    rules as rules_mod,
    semantic,
    synthetic,
    transcript,
)

_CUE = re.compile(
    r"\b(approved|agreed|decided|decision|must|never|requires?|do not|don't|always|"
    r"policy|policies|contract|replaced|supersede[sd]?|supersession|correction|"
    r"instead of|default[s]?)\b",
    re.I,
)
_REJECTED = re.compile(
    r"\b(reject|rejected|failed|failure|abandoned|did not work|broke|broken|wrong approach)\b",
    re.I,
)
_CORRECTION = re.compile(
    r"\b(replace[sd]?|supersede[sd]?|supersession|correction|instead of|no longer|"
    r"policy update|requirement change|updated? policy|now\b[^.!?\n]{0,60}\bnot\b)\b",
    re.I,
)
_POLICY_TAG = re.compile(r"\bP-[A-Za-z0-9]+\b")
_CAMEL_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

_OVERLAP_STOP = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "must", "keep",
    "make", "sure", "only", "when", "also", "work", "using", "your", "available",
    "memory", "mechanism", "record", "recorded", "firm", "preparation", "task",
    "implement", "add", "update", "updated", "preserve", "return", "returns",
    "returning", "present", "unchanged", "nothing", "else", "change", "changed",
    "future", "upcoming", "current", "project", "file", "files", "code", "now",
    "not", "are", "was", "were", "has", "have", "had", "will", "would", "should",
    "could", "can", "may", "all", "any", "each", "one", "two", "per", "use", "uses",
})
_SUBJECT_STOP = _OVERLAP_STOP | frozenset({
    "policy", "policies", "decision", "decisions", "replace", "replaced",
    "supersede", "superseded", "supersession", "correction", "instead",
    "true", "false", "on", "off", "yes", "no", "after", "before", "every",
    "remain", "remains", "force", "note", "still",
})

_MAX_EXCERPT = 320
_MAX_USER_EXCERPT = 1600
_MAX_CONSTRAINTS = 8
_MAX_STATE = 5
_PRESERVE_CUE = re.compile(
    r"\b(?:keep|preserve|unchanged|backwards?[ -]?compatib\w*|do\s+not\s+(?:break|change|remove|modify)|don't\s+(?:break|change|remove|modify))\b",
    re.I,
)


@dataclass
class BriefResult:
    text: str
    ref_tokens: int
    tokenizer_identity: str
    included: list[str] = field(default_factory=list)
    omitted_superseded: int = 0
    omitted_unverified: int = 0
    stale: list[str] = field(default_factory=list)
    over_budget: bool = False


def _msg(payload: dict) -> str:
    for key in ("message", "text", "summary", "finding", "decision"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(redact_mod.redact_text(value).split())
    return ""


def _excerpt(text: str, limit: int = _MAX_EXCERPT) -> str:
    text = " ".join(redact_mod.redact_text(text).split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rstrip()
    if " " in cut and len(cut) > limit // 2:
        cut = cut.rsplit(" ", 1)[0].rstrip()
    return cut + "…"


def _user_requirement_excerpt(text: str, query: str = "", limit: int = _MAX_USER_EXCERPT) -> str:
    """Extract constraint, rejection, and preservation clauses from longer user
    messages so boilerplate lead-ins never truncate mandatory or negative
    requirements (D-P11-34 generalized).

    Retains all matching clauses in original order up to ``limit`` (1600 chars)
    rather than applying an arbitrary 320/520-char cutoff. Only when matching
    clauses still exceed ``limit`` does it prioritize negative/overlapping
    clauses and emit an explicit truncation marker so the agent knows full text
    remains in transcript memory.
    """
    redacted = redact_mod.redact_text(text)
    cleaned = " ".join(redacted.split())
    if len(cleaned) <= _MAX_EXCERPT:
        return cleaned
    # Split on sentence boundaries, newlines, or enumerated list markers while preserving content.
    raw_chunks = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9`'\"]|\d+[.)]\s)|(?=\s+(?:\d+[.)]|[-*])\s+)", redacted)
    clauses = [" ".join(c.split()).strip() for c in raw_chunks if c and c.strip()]
    if len(clauses) > 1:
        cued = [
            (
                idx,
                c,
                bool(_REJECTED.search(c)),
                _overlap(query, c) if query else 0,
            )
            for idx, c in enumerate(clauses)
            if _CUE.search(c) or _REJECTED.search(c) or _PRESERVE_CUE.search(c)
        ]
        if cued:
            joined = " ".join(c for _, c, _, _ in cued)
            if len(joined) <= limit:
                return joined
            marker = " [truncated — full requirement in transcript]"
            budget = max(200, limit - len(marker))
            # Prioritize negative constraints and highest query overlap, then restore original order.
            chosen: list[tuple[int, str]] = []
            used_len = 0
            for idx, c, is_neg, ov in sorted(cued, key=lambda x: (not x[2], -x[3], x[0])):
                add_len = len(c) + (1 if chosen else 0)
                if chosen and used_len + add_len > budget:
                    continue
                chosen.append((idx, c))
                used_len += add_len
            chosen.sort(key=lambda x: x[0])
            packed = " ".join(c for _, c in chosen)
            if len(packed) <= budget:
                return packed + marker
            return _excerpt(packed, budget) + marker
    if len(cleaned) <= limit:
        return cleaned
    marker = " [truncated — full requirement in transcript]"
    return _excerpt(cleaned, max(200, limit - len(marker))) + marker


def _canonical_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9_]+", (text or "").lower()))


def _stems(text: str, *, stop: frozenset[str] = _OVERLAP_STOP, include_numbers: bool = False) -> set[str]:
    if not text:
        return set()
    expanded = _CAMEL_SPLIT.sub(" ", text).replace("_", " ").replace("-", " ").replace("/", " ").replace(".", " ")
    out: set[str] = set()
    for token in re.findall(r"[A-Za-z0-9]+", expanded.lower()):
        if token.isdigit():
            if include_numbers:
                out.add(token)
            continue
        if len(token) < 3 or token in stop:
            continue
        out.add(token)
        if token.endswith("s") and len(token) >= 4 and (token[:-1] not in stop):
            out.add(token[:-1])
        if len(token) >= 5:
            out.add(token[:4])
    return out


def _overlap(query: str, text: str) -> int:
    if not query or not text:
        return 0
    return len(_stems(query) & _stems(text))


def _query_has_repo_anchor(conn, query: str) -> bool:
    """True when the query names an explicit path or an indexed symbol/file in this repo."""
    if not query:
        return False
    try:
        eng = query_intelligence.analyze(query)
        if eng.mentioned_paths or eng.stack_frames:
            return True
    except Exception:
        pass
    tokens = list(dict.fromkeys(
        t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query)
        if t.lower() not in _OVERLAP_STOP
    ))[:24]
    if not tokens:
        return False
    placeholders = ",".join("?" for _ in tokens)
    for sql in (
        f"SELECT 1 FROM symbols WHERE name IN ({placeholders}) LIMIT 1",
        f"SELECT 1 FROM graph_nodes WHERE name IN ({placeholders}) LIMIT 1",
    ):
        try:
            if conn.execute(sql, tokens).fetchone() is not None:
                return True
        except Exception:
            continue
    return False


def _filter_superseded_user_messages(messages: list[tuple[int, str]]) -> tuple[list[tuple[int, str]], int]:
    """Filter chronological (id, content) user messages when a later user turn
    explicitly supersedes/replaces an earlier user requirement (CAP-03)."""
    if len(messages) <= 1:
        return messages, 0
    superseded_indices: set[int] = set()
    for j in range(1, len(messages)):
        _new_id, new_text = messages[j]
        if not _CORRECTION.search(new_text):
            continue
        new_tags = {t.upper() for t in _POLICY_TAG.findall(new_text)}
        new_subj = _stems(new_text, stop=_SUBJECT_STOP, include_numbers=False)
        for i in range(j):
            if i in superseded_indices:
                continue
            _old_id, old_text = messages[i]
            old_tags = {t.upper() for t in _POLICY_TAG.findall(old_text)}
            if old_tags:
                if old_tags <= new_tags:
                    superseded_indices.add(i)
                continue
            old_subj = _stems(old_text, stop=_SUBJECT_STOP, include_numbers=False)
            if len(old_subj) >= 2 and len(old_subj & new_subj) / len(old_subj) >= 0.6:
                superseded_indices.add(i)
    kept = [m for idx, m in enumerate(messages) if idx not in superseded_indices]
    return kept, len(superseded_indices)


def _recent_user_messages(
    conn,
    *,
    exclude_session_id: str | None,
    task_id: str | None,
    limit: int = 100,
) -> list[tuple[int, str, str]]:
    """Fetch recent genuine user messages newest-first, then return chronological."""
    clauses = ["tm.role = 'user'"]
    params: list = []
    if exclude_session_id:
        clauses.append("tm.session_id <> ?")
        params.append(exclude_session_id)
    if task_id is not None:
        try:
            from memory import store as store_mod
            if not store_mod.has_session_bindings(conn):
                return []
            clauses.append(
                "tm.session_id IN (SELECT session_id FROM task_sessions WHERE task_id = ?)"
            )
            params.append(task_id)
        except Exception:
            return []
    else:
        try:
            from memory import store as store_mod
            if store_mod.has_session_bindings(conn):
                clauses.append(
                    "tm.session_id NOT IN (SELECT session_id FROM task_sessions)"
                )
        except Exception:
            pass
    where = " AND ".join(clauses)
    try:
        rows = conn.execute(
            f"SELECT tm.id, tm.session_id, tm.content, tm.metadata FROM transcript_messages tm "
            f"WHERE {where} ORDER BY tm.id DESC LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
    except Exception:
        return []
    usable: list[tuple[int, str, str]] = []
    parent_cache: dict[str, bool] = {}
    for row in reversed(rows):
        msg_id, sid, content, meta_raw = row[0], row[1], row[2] or "", row[3] or "{}"
        if not content.strip() or synthetic.is_synthetic_memory_text(content):
            continue
        try:
            import json
            meta = json.loads(meta_raw) if isinstance(meta_raw, str) else (meta_raw or {})
        except Exception:
            meta = {}
        if meta.get("incomplete") or meta.get("part_type") in transcript.NON_CONVERSATIONAL_PART_TYPES:
            continue
        if sid not in parent_cache:
            try:
                parent_cache[sid] = bool(transcript.session_parent(conn, sid))
            except Exception:
                parent_cache[sid] = False
        if parent_cache[sid]:
            continue
        usable.append((int(msg_id), sid, content))
    return usable


def _only_questions(text: str) -> bool:
    """A question states no requirement, whatever cue words it contains."""
    return all(part.endswith("?") for part in re.split(r"(?<=[.!?])\s+", text.strip()))


def restated_doubts(conn, root, message_ids, decisions) -> dict[int, freshness.Assessment]:
    """User messages that a saved decision restates, when the code behind that decision changed or cannot be checked."""
    wanted = set(message_ids)
    linked = {ev.id: found for ev in decisions if (found := wanted & {
        link.get("message_id") for link in ev.evidence or [] if link.get("type") == "transcript"})}
    if not linked:
        return {}
    text = dict(conn.execute("SELECT id, content FROM transcript_messages WHERE id IN (SELECT value FROM json_each(?))",
                             (json.dumps(sorted(set().union(*linked.values()))),)).fetchall())
    checked = freshness.assess(conn, root, [ev for ev in decisions if ev.id in linked])
    result: dict[int, freshness.Assessment] = {}
    for ev in decisions:
        for number in linked.get(ev.id, ()):
            # An agent's own decision is linked to the message it worked on, which may say something else.
            if checked[ev.id].label and transcript.query_coverage(_msg(ev.payload), text.get(number) or "") >= 0.8 and (
                    number not in result or result[number].state != freshness.STALE):
                result[number] = checked[ev.id]
    return result


def build_brief(
    conn,
    project_root,
    *,
    query: str = "",
    budget_tokens: int = 256,
    task_id: str | None = None,
    exclude_session_id: str | None = None,
) -> BriefResult:
    root = Path(project_root) if project_root else None
    superseded = episodic.superseded_map(conn, task_id)
    unassigned_only = task_id is None
    anchored_query = _query_has_repo_anchor(conn, query)
    items = []  # (rank_tuple, section, label, text, evidence_ref)
    seen_canonical: set[str] = set()
    stale_notes: list[str] = []
    unchecked_notes: list[str] = []
    seen_ids: set[int] = set()

    # --- 1. Episodic decisions (ACTIVE CONSTRAINTS; evaluated first for canonical dedup) ---
    try:
        events = episodic.search_events(
            conn,
            type="decision",
            active_only=True,
            newest_first=True,
            limit=50,
            task_id=task_id,
            unassigned_only=unassigned_only,
        )
    except Exception:
        events = []

    active_decisions_for_conflict = []
    decision_candidates = []
    for ev in events:
        if ev.id in seen_ids:
            continue
        seen_ids.add(ev.id)
        text = _msg(ev.payload)
        if not text:
            continue
        status = (ev.payload or {}).get("status") or "observed"
        # TRACE found these in an agent's reply by itself. They become constraints once the user confirms them.
        if status == "hypothesis" or ev.payload.get("review") == "waiting" and ev.payload.get("said_by") == "assistant":
            items.append(((9, 0, -ev.id), "unverified", f"#{ev.id}", text, f"event:{ev.id}"))
            continue
        ov = _overlap(query, f"{text} {ev.file or ''} {ev.symbol or ''}")
        if query:
            if (ev.file or ev.symbol) and ov == 0:
                continue
            if anchored_query and ov == 0:
                continue
        decision_candidates.append((ev, text, status, ov))
    checked = freshness.assess(conn, root, [ev for ev, _text, _status, _ov in decision_candidates])

    # Space is short, so project-wide decisions that share no words with the request go in by closest meaning.
    close = {}
    if query:
        unmatched = [(ev.id, text) for ev, text, _status, ov in decision_candidates if not ov]
        scores = semantic.text_scores(query, [text for _id, text in unmatched])
        close = {event_id: score for (event_id, _text), score in zip(unmatched, scores)}
    for ev, text, _status, _ov in decision_candidates:
        active_decisions_for_conflict.append((ev.id, ev.file, ev.symbol, ev.task_id, text))

    # --- 2. Approved git rules (.trace/RULES.md; proposed rules excluded) ---
    if root is not None:
        try:
            rule_set = rules_mod.load(root)
            approved = rule_set.approved
            if query:
                mentioned = rules_mod.mentioned(approved, query)
                if mentioned:
                    approved = mentioned
                elif anchored_query:
                    approved = [r for r in approved if _overlap(query, r.text) > 0]
            for idx, rule in enumerate(approved[:_MAX_CONSTRAINTS]):
                rtext = _excerpt(rule.text)
                ckey = _canonical_key(rtext)
                if not rtext or ckey in seen_canonical:
                    continue
                seen_canonical.add(ckey)
                items.append(((1, -_overlap(query, rtext), -idx), "constraints",
                              "approved rule", rtext, f"rule:{rule.key}"))
        except Exception:
            pass

    for ev, text, status, ov in decision_candidates:
        ckey = _canonical_key(text)
        if ckey in seen_canonical:
            continue
        seen_canonical.add(ckey)
        review = ev.payload.get("review")
        rank = 2 if status == "verified" or review == "confirmed" else 3
        label = f"unconfirmed decision #{ev.id}" if review == "waiting" else f"decision #{ev.id}"
        state = checked[ev.id]
        if state.state == freshness.STALE:
            source = f"linked source {state.detail} ({ev.file})" if ev.file else state.reason
            stale_notes.append(f"decision #{ev.id} {source}; requirement retained — current code may differ")
        elif state.label:
            unchecked_notes.append(f"decision #{ev.id} {state.reason}")
        if state.label:
            label = f"{state.label}; {label}"
        items.append(((rank, -ov, -close.get(ev.id, 0.0), -ev.id), "constraints", label, text,
                      f"event:{ev.id}"))

    try:
        conflicts = relevance.decision_conflicts(active_decisions_for_conflict)
        for ev_id, others in sorted(conflicts.items()):
            stale_notes.append(
                f"decision #{ev_id} has competing setting value(s) with event(s) {others}; verify latest intent"
            )
    except Exception:
        pass

    # --- 3. User requirements & user rejections from transcript (role=user only) ---
    raw_user_msgs = _recent_user_messages(
        conn, exclude_session_id=exclude_session_id, task_id=task_id, limit=120
    )
    cued_user: list[tuple[int, str]] = [
        (mid, content)
        for mid, _sid, content in raw_user_msgs
        if (_CUE.search(content) or _REJECTED.search(content)) and not _only_questions(content)
    ]
    if query and not cued_user:
        try:
            fts_hits = transcript.search_messages(
                conn,
                role="user",
                query=query,
                decision_only=True,
                natural=True,
                limit=15,
                task_id=task_id,
                unassigned_only=unassigned_only,
                exclude_session_id=exclude_session_id,
                exclude_superseded=list(superseded) or None,
            )
            cued_user = [
                (m.id, m.content)
                for m in sorted(fts_hits, key=lambda x: x.id)
                if m.content and not synthetic.is_synthetic_memory_text(m.content)
                and not _only_questions(m.content)
            ]
        except Exception:
            cued_user = []

    active_user_msgs, transcript_superseded = _filter_superseded_user_messages(cued_user)
    selected_user: list[tuple[int, str, int]] = []
    for mid, text in active_user_msgs:
        ov = _overlap(query, text)
        if query and ov == 0:
            continue
        selected_user.append((mid, text, ov))
    if not query:
        selected_user = selected_user[-5:]

    doubts = restated_doubts(conn, root, [mid for mid, _text, _ov in selected_user], events)
    for mid, text, ov in selected_user:
        excerpt = _user_requirement_excerpt(text, query=query)
        ckey = _canonical_key(excerpt)
        if not excerpt or ckey in seen_canonical:
            continue
        # If any active decision already contains or matches this exact statement, avoid duplicate bullets.
        if any(ckey in prev or prev in ckey for prev in seen_canonical if len(prev) >= 24 and len(ckey) >= 24):
            continue
        seen_canonical.add(ckey)
        doubt = f"{doubts[mid].label}; " if mid in doubts else ""
        is_pure_rejection = bool(_REJECTED.search(text)) and not bool(
            re.search(r"\b(must|always|approved|replaced|default[s]?\s+(?:on|off))\b", text, re.I)
        )
        if is_pure_rejection:
            items.append(((5, -ov, -mid), "rejected", f"{doubt}user rejection", excerpt, "transcript:user"))
        else:
            items.append(((0, -ov, -mid), "constraints", f"{doubt}user requirement", excerpt, "transcript:user"))

    # --- 4. Current state: verified findings (type=observation) with fresh source ---
    try:
        findings = episodic.search_events(
            conn,
            type="observation",
            active_only=True,
            newest_first=True,
            limit=50,
            task_id=task_id,
            unassigned_only=unassigned_only,
        )
    except Exception:
        findings = []
    finding_candidates = []
    for ev in findings:
        if ev.id in seen_ids:
            continue
        seen_ids.add(ev.id)
        if (ev.payload or {}).get("status") != "verified":
            continue
        text = _msg(ev.payload)
        if not text:
            continue
        ov = _overlap(query, f"{text} {ev.file or ''} {ev.symbol or ''}")
        if query and ((ev.file or ev.symbol or anchored_query) and ov == 0):
            continue
        finding_candidates.append((ev, text, ov))
    checked = freshness.assess(conn, root, [ev for ev, _text, _ov in finding_candidates])
    for ev, text, ov in finding_candidates:
        state = checked[ev.id]
        if state.state == freshness.STALE:
            stale_notes.append(f"finding #{ev.id} is {state.detail} ({ev.file or state.reason}); not presented as current fact")
            continue
        ckey = _canonical_key(text)
        if ckey in seen_canonical:
            continue
        seen_canonical.add(ckey)
        if state.label:
            unchecked_notes.append(f"finding #{ev.id} {state.reason}")
        items.append(((4, bool(state.label), -ov, -ev.id), "state", f"{state.label}; finding #{ev.id}" if state.label else f"finding #{ev.id}",
                      _excerpt(text, 300), f"event:{ev.id}"))

    # --- 5. Previously rejected attempts ---
    try:
        attempts = episodic.search_events(
            conn,
            type="attempt",
            active_only=True,
            newest_first=True,
            limit=30,
            task_id=task_id,
            unassigned_only=unassigned_only,
        )
    except Exception:
        attempts = []
    for ev in attempts:
        if ev.id in seen_ids:
            continue
        seen_ids.add(ev.id)
        text = _msg(ev.payload)
        if not text or not _REJECTED.search(text):
            continue
        ov = _overlap(query, f"{text} {ev.file or ''} {ev.symbol or ''}")
        if query and ((ev.file or ev.symbol or anchored_query) and ov == 0):
            continue
        ckey = _canonical_key(text)
        if ckey in seen_canonical:
            continue
        seen_canonical.add(ckey)
        items.append(((5, -ov, -ev.id), "rejected", f"attempt #{ev.id}",
                      _excerpt(text, 300), f"event:{ev.id}"))

    total_superseded = len(superseded) + transcript_superseded
    omitted_unverified = sum(1 for it in items if it[1] == "unverified")
    constraint_items = sorted([i for i in items if i[1] == "constraints"], key=lambda x: x[0])[:_MAX_CONSTRAINTS]
    state_items = sorted([i for i in items if i[1] == "state"], key=lambda x: x[0])[:_MAX_STATE]
    rejected_items = sorted([i for i in items if i[1] == "rejected"], key=lambda x: x[0])[:4]

    included: list[str] = []
    over_budget = False

    def render(selected):
        lines = ["ENGINEERING BRIEF — derived from project memory; verify against the current request and code."]
        if query:
            lines.append(f"CURRENT TASK: {_excerpt(query, 200)}")
        evidence = []
        if selected["constraints"]:
            lines.append("ACTIVE CONSTRAINTS")
            for _rank, _sec, label, text, ref in selected["constraints"]:
                lines.append(f"- [{label}] {text}")
                evidence.append(ref)
        if selected["rejected"]:
            lines.append("PREVIOUSLY REJECTED")
            for _rank, _sec, label, text, ref in selected["rejected"]:
                lines.append(f"- [{label}] {text}")
                evidence.append(ref)
        for title, unchecked in (("CURRENT STATE", False), ("NOT CHECKED AGAINST THE CURRENT CODE", True)):
            found = [item for item in selected["state"] if item[0][1] is unchecked]
            if found:
                lines.append(title)
            for _rank, _sec, label, text, ref in found:
                lines.append(f"- [{label}] {text}")
                evidence.append(ref)
        if stale_notes or unchecked_notes:
            lines.append("UNCERTAINTY")
            for note in [*stale_notes, *unchecked_notes][:4]:
                lines.append(f"- {_excerpt(note, 300)}")
        lines.append("Evidence: " + (", ".join(evidence) if evidence else "none")
                     + f". Superseded excluded: {total_superseded}.")
        return "\n".join(lines)

    selected = {"constraints": [], "rejected": [], "state": []}
    budget = max(1, int(budget_tokens))

    def fits(section, item):
        trial = {k: list(v) for k, v in selected.items()}
        trial[section].append(item)
        return context_optimizer.estimate_tokens(render(trial)) <= budget

    for item in constraint_items:
        if not selected["constraints"] and not fits("constraints", item):
            selected["constraints"].append(item)
            over_budget = True
            included.append(item[2])
            continue
        if fits("constraints", item):
            selected["constraints"].append(item)
            included.append(item[2])
    for item in rejected_items:
        if fits("rejected", item):
            selected["rejected"].append(item)
            included.append(item[2])
    for item in state_items:
        if fits("state", item):
            selected["state"].append(item)
            included.append(item[2])

    text = render(selected)
    if not (selected["constraints"] or selected["rejected"] or selected["state"] or stale_notes):
        text = ("ENGINEERING BRIEF — derived from project memory.\n"
                "No active historical constraints or verified findings are stored for this project/task. "
                f"Superseded excluded: {total_superseded}.")
    tokens = context_optimizer.estimate_tokens(text)
    return BriefResult(
        text=text,
        ref_tokens=tokens,
        tokenizer_identity=context_optimizer.tokenizer_identity(),
        included=included,
        omitted_superseded=total_superseded,
        omitted_unverified=omitted_unverified,
        stale=stale_notes,
        over_budget=over_budget or tokens > budget,
    )
