"""Bounded session-start context assembly for automatic retrieval.

Retrieval reads the current project's TRACE database only (isolation by
construction — no other project's database is ever opened). When the new
session's first prompt matches earlier messages, those matches lead the
block and only a short tail of the last session stays, within a smaller
budget, because the block repeats on every model request. Otherwise
retrieval falls back to recency: the newest conversation of prior sessions
plus recent recorded findings. An unbound query naming a source file and
indexed definition uses matching history and can return empty.

Recency policy:
- the newest 10 user/assistant messages, taken from the most recent prior
  session first and from older sessions only while that budget is unused;
  status rows (step-finish "tool-calls"/"stop", step markers) never count
- subagent (child) sessions and the current session are skipped
- at most 5 recent findings recorded by agents/people (auto-captured tool
  activity is searchable but never presented as a finding)
- at most 20 items and 4000 characters; when over budget the oldest
  messages yield first, and up to FINDINGS_RESERVE characters stay
  reserved for findings
- long messages keep their head and tail (conclusions are often last);
  assistant messages up to 1500 characters, others up to 500
- malformed rows skipped; any retrieval error fails open (empty result)
- secret-like values redacted with the shared capture-side rules
- no embeddings, no network, local SQLite only
"""

from __future__ import annotations

import argparse
import os
import re
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from memory import captured_outcomes, freshness as snapshots
from memory import episodic as episodic_mod
from memory import evidence as evidence_mod
from memory import redact as redact_mod
from memory import relevance
from memory import rules as rules_mod
from memory import search_fallback
from memory import search_routing
from memory import store as store_mod
from memory import synthetic as synthetic_mod
from memory import task_library
from memory import transcript as transcript_mod

MAX_TAIL_MESSAGES = 10
MAX_FINDINGS = 5
MAX_ITEMS = 20
MAX_CHARS = 4000
MAX_ITEM_CHARS = 500
# Assistant messages carry the conclusions (often a long final summary); a
# 500-char cap cut a real 1.1k-char summary mid-fact in live testing.
MAX_ASSISTANT_ITEM_CHARS = 1500
FINDINGS_RESERVE = 1200
# With task matches: the block is resent on every request, so stay small.
MAX_RELEVANT = 6
MAX_TASK_TAIL = 2
MAX_TASK_CHARS = 2000

# Payload keys that carry the human-readable part of a recorded event.
_FINDING_KEYS = ("finding", "decision", "summary", "message", "content", "action")
_FINDING_DETAIL_KEYS = ("detail", "result", "rationale")


_PICKS_UP = re.compile(
    r"\b(continue|resume|keep going|carry on|pick(?:ing)? (?:\w+ )?up|left off|where (?:were|are) we|what(?:'s| is) next"
    r"|next steps?|finish|unfinished|last (?:time|session|chat)|previous(?:ly)?|earlier|yesterday|so far)\b", re.I)


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    """Keep head and tail of an over-long item; conclusions are often last."""
    limit = max(0, limit)
    if len(text) <= limit:
        return text, False
    if limit <= 5:
        return text[:limit], True
    head = limit * 2 // 5
    tail = limit - head - 3
    return text[:head] + " … " + text[-tail:], True


def _tail_messages(
    conn: sqlite3.Connection,
    exclude_session_id: str | None,
    limit: int = MAX_TAIL_MESSAGES,
    *,
    retired: list[int] | None = None,
) -> tuple[list[dict], list[str]]:
    """Newest conversational messages across prior sessions, oldest first.

    Prefer the newest session. When it contains only user prompts, reserve
    one slot for a prior assistant conclusion with a decision or constraint.
    """
    if limit <= 0:
        return [], []
    try:
        sessions = transcript_mod.list_sessions(conn, limit=50, unassigned_only=True)
    except (sqlite3.Error, ValueError):
        return [], []
    groups: list[list[dict]] = []
    remaining = limit
    for entry in sessions:
        seek_conclusion = remaining <= 0 and limit >= 3 and not any(
            item["role"] == "assistant" for group in groups for item in group
        )
        if remaining <= 0 and not seek_conclusion:
            break
        try:
            session_id = entry.get("session_id")
            when = entry.get("last_activity")
        except AttributeError:
            continue
        if not session_id or session_id == exclude_session_id:
            continue
        try:
            if transcript_mod.session_parent(conn, session_id):
                continue  # subagent transcript, not a user-facing session
            messages = transcript_mod.get_recent_conversation(conn, session_id, 3 if seek_conclusion else remaining,
                                                              exclude_superseded=retired)
        except (sqlite3.Error, ValueError):
            continue
        group: list[dict] = []
        for msg in messages:
            content = (msg.content or "").strip()
            if not content or synthetic_mod.is_synthetic_memory_text(content):
                continue
            cap = MAX_ASSISTANT_ITEM_CHARS if msg.role == "assistant" else MAX_ITEM_CHARS
            # Redact first: truncation can cut a secret out of its pattern.
            text, _ = _truncate(redact_mod.redact_text(content), cap)
            group.append({
                "kind": "message",
                "role": msg.role,
                "text": text,
                "session": session_id,
                "when": when,
            })
        if seek_conclusion:
            summary = next((item for item in reversed(group)
                            if item["role"] == "assistant" and _DECISION.search(item["text"])), None)
            if summary:
                groups[-1].pop(0)
                groups.append([summary])
            break
        if group:
            groups.append(group)
            remaining -= len(group)
    ordered = [item for group in reversed(groups) for item in group]
    return ordered, [group[0]["session"] for group in groups if group]


_STOP = frozenset("""about after again also before being could does done each from have into just like make more most
must need only other over same should some such than that their them then there these they this those through under
until very want were what when where which while will with without would your code file files change changes""".split())


# Stated constraints and specifics are what a later session cannot rediscover.
_SPECIFIC = re.compile(
    r"\b(?:must|never|always|do not|don't|because|decision|decided|requires?|only|until|breaks?|caused|capped)\b|\d", re.I)
_DECISION = re.compile(r"\b(?:" + "|".join(transcript_mod.DECISION_WORDS) + r")\b", re.I)


def _query_terms(text: str, limit: int = 16) -> list[str]:
    """Distinctive words of the task prompt, with word endings dropped for matching."""
    words = dict.fromkeys(w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", text or ""))
    return [w[:-2] if len(w) >= 6 else w for w in words if w not in _STOP][:limit]


_usable_message = transcript_mod.is_usable

# A recorded finding that contains more than this share of a question's words leads the conversation about it.
_FINDING_COVERAGE = 0.5
_LEADING_FINDINGS = 3


def _asks(msg: transcript_mod.TranscriptMessage) -> bool:
    text = msg.content.strip()
    return msg.role == "user" and (
        text.endswith("?") or text.split(maxsplit=1)[0].casefold() in store_mod._QUESTION_OPENERS)


def search_context(
    conn: sqlite3.Connection, query: str, limit: int = 10, *, semantic: bool | None = None,
    mode: search_routing.Mode | None = None, file: str | None = None, project_root: Path | None = None,
) -> list[dict]:
    """Rank active unassigned findings and conversations for explicit lookup."""
    mode = search_routing.mode_for(mode, semantic)
    query = query[:2000]
    parsed = search_routing.parse(query, file)
    if not parsed.text and not parsed.file:
        return []
    natural = mode != "exact" and not parsed.literal
    scope = {"file": parsed.file, "normalize_file": True, "unassigned_only": True, "active_only": True}

    def find_events(text, expand):
        return [
            event for event in episodic_mod.search_events(
                conn, query=text or None, limit=store_mod.MAX_LIMIT, natural=expand, newest_first=True, **scope,
            ) if not _is_captured_tool_activity(event.payload)
        ]

    def find_messages(text, expand):
        if parsed.file:
            return []
        return [
            msg for msg in transcript_mod.search_messages(
                conn, query=text, limit=store_mod.MAX_LIMIT, natural=expand, unassigned_only=True,
                conversation_only=True, exclude_superseded=list(episodic_mod.superseded_map(conn)),
            ) if _usable_message(conn, msg)
        ]

    events = find_events(parsed.text, natural)
    hybrid_ranks = {}
    exact = []
    messages = find_messages(parsed.text, natural)
    fallback_events, fallback_messages = [], []
    embed = natural and bool(parsed.text) and mode in ("hybrid", "semantic")
    if mode == "auto" and natural and parsed.text:
        # Do not echo a repeated question as evidence. Other user turns can
        # contain facts even if they end with a follow-up question.
        asks_question = (parsed.text.endswith("?")
                         or parsed.text.split(maxsplit=1)[0].casefold() in store_mod._QUESTION_OPENERS)

        def question_only(msg):
            return (asks_question and msg.role == "user"
                    and " ".join(msg.content.casefold().split()) == " ".join(parsed.text.casefold().split()))

        messages = [msg for msg in messages if not question_only(msg)]
        # The final FTS tier is partial coverage.
        tiers = store_mod.fts_search(parsed.text, "events_fts", natural=True)[2] if events or messages else ()
        threshold = max(1, len(tiers))
        identifiers = {
            word.casefold() for word in store_mod._IDENTIFIER.findall(parsed.text)
            if len(store_mod._identifier_parts(word)) > 1
        }

        def credible(tier, text):
            return tier < threshold or bool(identifiers) and any(
                word.casefold() in identifiers for word in store_mod._IDENTIFIER.findall(text)
            )

        sufficient = any(
            credible(event.search_tier, text) or transcript_mod.query_coverage(parsed.text, text) > _FINDING_COVERAGE
            for event in events for text in [f"{event.symbol or ''} {_finding_text(event.payload)}"]
        ) or any(
            credible(msg.search_tier, msg.content)
            for msg in messages
        )
        if not sufficient:
            # Partial matches are still useful when aliases and local vectors miss.
            fallback_events = events
            fallback_messages = messages
            events, messages = [], []
            for variant in search_fallback.variants(project_root, query, parsed.text):
                proposed_events = find_events(variant, False)
                proposed_messages = [msg for msg in find_messages(variant, False) if not question_only(msg)]
                if proposed_events or proposed_messages:
                    events, messages = proposed_events, proposed_messages
                    break
            else:
                embed = search_routing.should_embed(parsed, lexical_miss=True)
    if embed:
        from memory.semantic import rank_events, rank_transcripts

        ranked, used = rank_events(
            conn, parsed.text, [event.id for event in events], file=parsed.file, vector_only=mode == "semantic",
        )
        if ranked:
            # Preserve verbatim matches and retrieve canonical provenance for any new candidates.
            exact = [event.id for event in events if event.search_tier == 0]
            ids = list(dict.fromkeys([*exact, *ranked]))[:store_mod.MAX_LIMIT]
            events = [
                event for event in episodic_mod.search_events(conn, ids=ids, limit=len(ids), **scope)
                if not _is_captured_tool_activity(event.payload)
            ]
            hybrid_ranks = {event_id: rank for rank, event_id in enumerate(ids)}
            if used == "semantic":
                messages = []
        if not parsed.file:
            messages = rank_transcripts(conn, parsed.text, messages or fallback_messages,
                                        vector_only=mode == "semantic")
    if not events and not messages:
        events, messages = fallback_events, fallback_messages
    conflicts = relevance.decision_conflicts(
        (e.id, e.file, e.symbol, e.task_id, _finding_text(e.payload)) for e in events if e.type == "decision"
    )
    candidates = []
    checked = _freshness(conn, project_root, events)
    for order, event in enumerate(events):
        stale = checked[event.id].reason
        record = {
            "kind": "event", "id": event.id, "type": event.type, "timestamp": event.timestamp,
            "source": event.source, "file": event.file, "symbol": event.symbol,
            "evidence_refs": event.evidence_refs, "content": _finding_text(event.payload),
        }
        if event.id in conflicts:
            record["conflicts_with"] = conflicts[event.id]
            record["needs_revalidation"] = True
        if stale:
            record["freshness"] = stale
            record["needs_revalidation"] = True
        if isinstance(event.payload, dict):
            if event.payload.get("status"):
                record["status"] = event.payload["status"]
            if event.payload.get("supersedes"):
                record["supersedes"] = event.payload["supersedes"]
        rank = hybrid_ranks.get(event.id, order)
        if hybrid_ranks and event.id not in exact:
            # Prefer evidence and corrections among near neighbors.
            rank += 1.1 * bool(not event.evidence_refs and not record.get("supersedes"))
            rank += 1.1 * bool(record.get("status") == "hypothesis")
        candidates.append((0 if hybrid_ranks else event.search_tier, bool(stale), rank, record))
    candidates.extend(
        (msg.search_tier + (1 if hybrid_ranks else 0)
         + (3 if events and msg.role == "user" and msg.content.rstrip().endswith("?") else 0),
         False, order, {**msg.as_record(), "kind": "transcript"})
        for order, msg in enumerate(messages)
    )
    if mode == "auto" and natural and parsed.text and not parsed.file:
        turns = transcript_mod.search_turns(
            conn, parsed.text, unassigned_only=True, exclude_superseded=list(episodic_mod.superseded_map(conn)))
        if turns:
            # A finding is short and was kept on purpose, so one that covers most of the question beats a long
            # turn that merely mentions its words. A short statement that covers more still comes first.
            stated = max((transcript_mod.query_coverage(parsed.text, msg.content) for turn in turns for msg in turn.messages
                          if not turn.replaced_by and len(msg.content) <= MAX_ITEM_CHARS and not _asks(msg)), default=0)
            candidates = [row for row in candidates if row[3]["kind"] == "event"]
            covered = {row[3]["id"]: transcript_mod.query_coverage(
                parsed.text, f"{row[3]['symbol'] or ''} {row[3]['content']}") for row in candidates}
            leading = sorted((key for key, share in covered.items() if share > _FINDING_COVERAGE and share >= stated),
                             key=covered.get, reverse=True)[:_LEADING_FINDINGS]
            candidates = [(0, row[1], leading.index(row[3]["id"]), row[3]) if row[3]["id"] in leading else row
                          for row in candidates]
            for order, turn in enumerate(turns):
                replaced = {"replaced_by": turn.replaced_by} if turn.replaced_by else {}
                # A recorded finding outranks an echo of this question and a turn that only sounds similar.
                echo = " ".join(turn.messages[0].content.casefold().split()) == " ".join(parsed.text.casefold().split())
                candidates.extend(
                    (store_mod.MAX_LIMIT if replaced or echo or turn.by_meaning else 1, False, order, {**msg.as_record(), "kind": "transcript", **replaced})
                    for msg in turn.messages)
    results = []
    seen = set()
    remaining = MAX_CHARS
    for _, _, _, row in sorted(candidates, key=lambda candidate: (candidate[1], candidate[0], candidate[2])):
        row = redact_mod.redact_value(row)
        match = " ".join(row["content"].casefold().split())
        if not match or match in seen:
            continue
        row["content"] = _truncate(row["content"], MAX_ITEM_CHARS)[0]
        size = len(json.dumps(row)) + 1
        if size > remaining and row.get("metadata"):
            row["metadata"] = {}
            size = len(json.dumps(row)) + 1
        if size <= remaining:
            results.append(row)
            seen.add(match)
            remaining -= size
        if len(results) >= min(MAX_ITEMS, store_mod.clamp_limit(limit)):
            break
    return results


def _relevant_messages(conn: sqlite3.Connection, query: str, exclude_session_id: str | None,
                       limit: int = MAX_RELEVANT, *, task_id: str | None = None,
                       retired: list[int] | None = None, symbols: tuple[str, ...] = ()) -> list[dict]:
    """Prior-session messages ranked by match with the current task (best first).

    Messages sharing more of the task's terms come first, a stated constraint
    or specific value counts as one more, and BM25 breaks ties.
    """
    terms = list(symbols) if symbols else _query_terms(query)
    if not terms:
        return []
    prefixes = terms if symbols else [f"{term}*" for term in terms]
    named = set(symbols)
    scope = {"unassigned_only": task_id is None, "task_id": task_id, "exclude_session_id": exclude_session_id}
    if retired:
        scope["exclude_superseded"] = retired
    try:
        turns = [] if symbols else transcript_mod.search_turns(conn, query, limit=max(1, limit // 2), **scope)
        if turns:
            return [{"kind": "message", "role": msg.role, "session": msg.session_id, "when": msg.timestamp,
                     "text": _truncate(redact_mod.redact_text(msg.content.strip()), MAX_ITEM_CHARS)[0],
                     "worktree": msg.metadata.get("worktree"),
                     **({"replaced": True} if turn.replaced_by else {})}
                    for turn in turns for msg in turn.messages][:limit]
        match = " OR ".join(prefixes) if symbols else query
        hits = transcript_mod.search_messages(conn, query=match, natural=not symbols,
                                              limit=store_mod.MAX_LIMIT, **scope)
        if len(prefixes) > 1 and len(hits) == store_mod.MAX_LIMIT:
            # Preserve a matching explicit decision when short routine messages fill the FTS shortlist.
            decisions = transcript_mod.search_messages(
                conn, query=" ".join(prefixes), limit=limit, decision_only=True, **scope,
            )
            hits = list({message.id: message for message in [*decisions, *hits]}.values())
    except (sqlite3.Error, ValueError, store_mod.SearchQueryError):
        return []

    def score(msg: transcript_mod.TranscriptMessage) -> int:
        content = msg.content or ""
        words = re.findall(r"[a-z0-9_]+", content.lower())
        return sum(any(w.startswith(t) for w in words) for t in terms) + bool(
            _SPECIFIC.search(content) or _DECISION.search(content)
        )

    out: list[dict] = []
    hits.sort(key=lambda message: (message.search_tier, -score(message)))
    if not named and task_id is None and (not hits or hits[0].search_tier >= 3):
        from memory.semantic import MIN_TURN_SIMILARITY, rank_transcripts

        try:
            parsed = search_routing.parse(query)
            if not parsed.file and search_routing.should_embed(parsed, lexical_miss=True):
                # Nobody asked for this search, so a loose match is worse than silence.
                hits = rank_transcripts(conn, parsed.text, hits, exclude_session=exclude_session_id,
                                        floor=MIN_TURN_SIMILARITY)
        except ValueError:
            pass
    for msg in hits:
        content = (msg.content or "").strip()
        if msg.session_id == exclude_session_id or not _usable_message(conn, msg):
            continue
        if named and (not named.intersection(re.findall(r"[a-z0-9_]+", content.lower()))
                      or (msg.role != "user" and not _DECISION.search(content))):
            continue
        cap = MAX_ASSISTANT_ITEM_CHARS if msg.role == "assistant" and task_id is None else MAX_ITEM_CHARS
        out.append({"kind": "message", "role": msg.role, "text": _truncate(redact_mod.redact_text(content), cap)[0],
                    "session": msg.session_id, "when": msg.timestamp,
                    "worktree": msg.metadata.get("worktree")})
        if len(out) >= limit:
            break
    return out


def _is_captured_tool_activity(data: object) -> bool:
    """Auto-captured tool-call payloads, including legacy rows stored before source="capture"."""
    return isinstance(data, dict) and "tool" in data and "input" in data and (
        "status" in data or "tool_status" in data)


def _finding_text(payload: object) -> str:
    try:
        data = json.loads(payload) if isinstance(payload, str) else payload
    except (ValueError, TypeError):
        return str(payload or "")
    if not isinstance(data, dict):
        return str(payload or "")
    main = next((str(data[k]) for k in _FINDING_KEYS if data.get(k)), "")
    extra = [str(data[k]) for k in _FINDING_DETAIL_KEYS if data.get(k)]
    if not main and not extra:
        details = {key: value for key, value in data.items() if key != "acceptance"}
        return json.dumps(details, sort_keys=True) if details else ""
    return " — ".join([main, *extra] if main else extra)


def _staleness(project_root: Path | None, file: str | None, recorded: str | None) -> str | None:
    """Label a file-linked finding whose file changed after it was recorded.

    Only the finding's own file is checked, so unrelated edits or commits
    never mark it. Modification time is a conservative signal: a checkout
    that rewrites the file also triggers the warning. Findings without a
    file link make no staleness claim.
    """
    if project_root is None or not file:
        return None
    path = (project_root / file).resolve()
    if not path.is_relative_to(project_root.resolve()):
        return None
    if not path.exists():
        return f"may be stale: {file} no longer exists"
    try:
        when = datetime.fromisoformat(recorded) if recorded else None
    except ValueError:
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    if path.stat().st_mtime > when.timestamp() + 1:
        return f"may be stale: {file} changed after this was recorded"
    return None


def _freshness(conn: sqlite3.Connection, project_root: Path | None, events) -> dict[int, snapshots.Assessment]:
    """What each finding says about code, compared with that code. A commit is history, so only its file's age counts."""
    checked = snapshots.assess(conn, project_root, [event for event in events if event.source == "agent"])
    for event in events:
        if event.id not in checked:
            try:
                note = _staleness(project_root, event.file, event.timestamp)
            except (OSError, RuntimeError):
                note = None
            checked[event.id] = snapshots.Assessment(snapshots.STALE, note) if note else snapshots.Assessment(snapshots.NOT_APPLICABLE)
    return checked


def _recent_findings(conn: sqlite3.Connection, project_root: Path | None = None, *, retired=()) -> list[dict]:
    """The most recent current findings (agent/person/git), chronological.

    Superseded findings are left out (they stay searchable with
    ``superseded_by``); hypotheses and verified findings are labeled, and a
    finding whose linked file changed since it was recorded is flagged.
    """
    try:
        # Unbound sessions only receive general findings.
        scope = " AND task_id IS NULL" if store_mod.has_task_schema(conn) else ""
        rows = conn.execute(
            "SELECT id, type, payload, file, timestamp, symbol FROM events WHERE source <> 'capture'"
            f"{scope} AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY id DESC LIMIT ?",
            (json.dumps(list(retired)), MAX_FINDINGS * 5),
        ).fetchall()
    except sqlite3.Error:
        return []
    conflicts = relevance.decision_conflicts(
        (r[0], r[3], r[5], None, _finding_text(r[2])) for r in rows if r[1] == "decision"
    )
    items: list[dict] = []
    checked = _freshness(conn, project_root, episodic_mod.search_events(
        conn, ids=[row[0] for row in rows], limit=store_mod.MAX_LIMIT)) if rows else {}
    for row in rows:
        try:
            event_type = row[1] or "event"
            payload = row[2] or ""
            try:
                data = json.loads(payload)
            except (ValueError, TypeError):
                data = None
            if _is_captured_tool_activity(data):
                continue
            text = _finding_text(payload).strip()
            if not text:
                continue
            labels = []
            status = data.get("status") if isinstance(data, dict) else None
            if status == "hypothesis":
                labels.append("hypothesis, unverified")
            elif status == "verified":
                labels.append("verified")
            state = checked[row[0]]
            if state.reason:
                labels.append(state.reason)
            text, _ = _truncate(redact_mod.redact_text(text), MAX_ITEM_CHARS)
            item = {
                "kind": "finding",
                "role": f"{event_type} ({'; '.join(labels)})" if labels else str(event_type),
                "text": text, "checked": state.state,
            }
            if state.label:
                item.update(uncertain=True, freshness=state.state)
            if row[0] in conflicts:
                item.update(uncertain=True, event_id=row[0], conflicts_with=conflicts[row[0]])
            items.append(item)
        except (IndexError, KeyError, TypeError, AttributeError, OSError):
            continue
    items.sort(key=lambda item: item.get("freshness") == "stale")
    items = items[:MAX_FINDINGS]
    items.reverse()  # oldest first within each freshness tier
    return items


def _decision_targets(conn, project, event, text, hashes):
    indexed = relevance.decision_targets(conn, project, text, event.file, event.symbol, hashes)
    requirements = relevance.target_requirements(text, indexed)
    primary = (event.file or "").replace("\\", "/")
    targets = []
    for target in indexed:
        if rule := requirements.get(target["symbol"]):
            targets.append({**target, "decision_excerpt": rule})
        elif target["path"] == primary and event.symbol in (target["symbol"], target["qualified"]):
            targets.append(target)
    return targets


def _source_matches(conn, project, task_id, query, retired, file=None):
    query = " ".join(part for part in (query, file) if part)
    exact, definitions = relevance.graph_matches(
        conn, query, task_id, unassigned_only=task_id is None, exclude=retired,
    )
    if file is not None:
        normalized = file.replace("\\", "/")
        exact = {event_id: code for event_id, code in exact.items() if code["path"] == normalized}
        definitions = tuple(pair for pair in definitions if pair[0] == normalized)
    symbols = tuple(dict.fromkeys(name.lower() for _, name in definitions))
    if project is None or not definitions:
        return exact, symbols
    terms = list(dict.fromkeys(name for _, name in definitions if name.isidentifier()
                              and name not in {"AND", "OR", "NOT"}))
    if not terms:
        return exact, symbols
    # Older records have a single primary location. Resolve explicitly named
    # secondary definitions against the current snapshot before adding a match.
    try:
        decisions = episodic_mod.search_events(
            conn, type="decision", query=" OR ".join(terms), task_id=task_id,
            unassigned_only=task_id is None, limit=16,
        )
    except store_mod.SearchQueryError:
        return exact, symbols
    focus = set(definitions)
    hashes = {}
    excluded = set(retired)
    for event in decisions:
        if (event.id in exact or event.id in excluded or event.superseded_by is not None
                or event.source == "capture" or not any(event.evidence_refs)
                or not isinstance(event.payload, dict) or event.payload.get("status") != "verified"):
            continue
        text = _truncate(redact_mod.redact_text(_finding_text(event.payload).strip()), MAX_ITEM_CHARS)[0]
        for target in _decision_targets(conn, project, event, text, hashes):
            path, name = target["path"], target["symbol"]
            if (path, name) in focus and "decision_excerpt" in target:
                exact[event.id] = {"path": path, "name": name}
                break
    return exact, symbols


def _scoped_findings(conn, project, task_id, query, *, exact=None, file=None, retired=()) -> list[dict]:
    terms = _query_terms(query or "")
    match = query if terms else None
    if terms and task_id is not None:
        # Bound tasks rank local evidence and failure history above generic word overlap.
        match = " OR ".join(f"{term}*" for term in terms)
    exact_only = exact is not None
    if exact is None:
        exact, _ = _source_matches(conn, project, task_id, query, retired, file)
    if task_id is None and not match and not exact:
        return []
    options = {"task_id": task_id, "unassigned_only": task_id is None, "limit": 25, "file": file, "normalize_file": True}
    hits = episodic_mod.search_events(conn, query=match, natural=True, **options) if match and not exact_only else []
    match_tiers = {event.id: event.search_tier for event in hits}
    candidates = episodic_mod.search_events(conn, ids=list(exact), **{**options, "file": None, "limit": 30}) if exact else []
    if match and not exact_only:
        candidates += episodic_mod.search_events(conn, query=match, natural=True, decision_only=True, **options)
        candidates += hits
    if task_id is not None and not exact_only:
        candidates += episodic_mod.search_events(conn, newest_first=True, **options)
        if file is None:
            candidates += episodic_mod.search_events(conn, task_id=task_id, newest_first=True,
                                                     captured_failure_only=True, limit=3)
    selected = {}
    for event in candidates:
        if event.superseded_by is not None or not isinstance(event.payload, dict):
            continue
        if event.source == "capture":
            if task_id is None or event.payload.get("kind") != "test_outcome" or not event.evidence:
                continue
        elif _is_captured_tool_activity(event.payload):
            continue
        if _finding_text(event.payload).strip():
            selected.setdefault(event.id, event)

    keys = []
    priorities = {}
    seen = set()
    for event in sorted(selected.values(), key=lambda item: item.id, reverse=True):
        keys.extend((link["commit"], link["path"]) for link in event.evidence[:2] if link["type"] == "git")
        if event.commit and event.file:
            keys.append((event.commit, event.file))
    objects = evidence_mod.git_objects(project, keys)
    checked = {key: evidence_mod.freshness(project, key[1], value) for key, value in objects.items()}
    items = []
    supported_decisions = set()
    conflicts = relevance.decision_conflicts(
        (e.id, e.file, e.symbol, e.task_id, _finding_text(e.payload))
        for e in selected.values() if e.type == "decision"
    )
    assessed = _freshness(conn, project, selected.values())
    for event in selected.values():
        refs = []
        states = []
        for ref, link in zip(event.evidence_refs[:2], event.evidence[:2]):
            state = checked.get((link.get("commit"), link.get("path")), "unknown")
            states.append(state)
            refs.append({"ref": ref, "type": link["type"], "freshness": state})
        if len(event.evidence) > len(refs):
            states.append("unknown")
        if event.commit and event.file:
            states.append(checked.get((event.commit, event.file), "unknown"))
        if assessed[event.id].state != snapshots.NOT_APPLICABLE:
            states.append(assessed[event.id].state)
        if assessed[event.id].state == snapshots.CURRENT:
            # The agent went on editing after a commit it is linked to, and that newer code is unchanged.
            states = ["current" if state == "stale" else state for state in states]
        freshness = "stale" if "stale" in states else ("current" if states and set(states) == {"current"} else "unknown")
        status = event.payload.get("status")
        text = _truncate(redact_mod.redact_text(_finding_text(event.payload).strip()), MAX_ITEM_CHARS)[0]
        checks = []
        supported_decision = (event.type == "decision" and status == "verified" and refs
                              and freshness != "stale" and event.id not in conflicts)
        if supported_decision:
            try:
                checks = episodic_mod.acceptance_checks(event.payload)
            except ValueError:
                pass
        failed = captured_outcomes.failure_nodes(event.payload) if event.source == "capture" else []
        dedupe = (event.type, event.file, event.symbol, status, freshness, text, tuple(checks), tuple(failed))
        if dedupe in seen:
            continue
        seen.add(dedupe)
        label = "test outcome" if event.source == "capture" else event.type
        if status in ("hypothesis", "observed", "verified"):
            label = f"{label} ({status})"
        if task_id is None:
            label = f"{label} (unassigned fallback)"
        item = {
            "kind": "finding", "role": label, "event_id": event.id, "task_id": event.task_id,
            "freshness": freshness, "evidence": refs or None,
            "checked": assessed[event.id].state,
            "text": text, "uncertain": status == "hypothesis" or freshness == "stale" or bool(assessed[event.id].label),
        }
        if event.id in conflicts:
            item.update(uncertain=True, conflicts_with=conflicts[event.id])
        if event.id in exact:
            item["code"] = exact[event.id]
        if event.source != "capture":
            item["categories"] = relevance.classify(event, text)
        if status == "verified" and not refs:
            item["source_evidence"] = "unavailable"
        if checks:
            item["acceptance"] = checks
        if supported_decision and (task_id is not None or event.id in exact):
            supported_decisions.add(event.id)
        if failed:
            item["previously_failed_checks"] = failed
        priority = relevance.priority(event, exact=event.id in exact, matched=event.id in match_tiers,
                                      freshness=freshness, has_evidence=bool(refs))
        priorities[event.id] = (*priority[:-1], match_tiers.get(event.id, 0), priority[-1])
        items.append(item)
    items.sort(key=lambda item: priorities[item["event_id"]])
    # Once exact source evidence answers the task, generic status updates add
    # noise. Keep linked attempts, contradictory history and other sourced work.
    if any(item.get("code") and item["event_id"] in supported_decisions for item in items):
        items = [item for item in items
                 if item["evidence"] or (item.get("code") and selected[item["event_id"]].type != "observation")]
    shortlisted = items[:MAX_FINDINGS]
    if not any(item.get("previously_failed_checks") for item in shortlisted):
        failure = next((item for item in items[MAX_FINDINGS:] if item.get("previously_failed_checks")), None)
        if failure:
            shortlisted[-1] = failure
    verified_files = {}
    for item in shortlisted:
        if item["event_id"] not in supported_decisions:
            continue
        event = selected[item["event_id"]]
        targets = _decision_targets(conn, project, event, item["text"], verified_files)
        if targets:
            item["code_targets"] = targets
    return shortlisted


def _apply_budgets(items: list[dict], max_items: int = MAX_ITEMS, max_chars: int = MAX_CHARS) -> tuple[list[dict], bool]:
    """Enforce item/character budgets on an already-prioritized list.

    Items are kept in order until a budget is hit; the rest are dropped
    whole (never re-sliced mid-item).
    """
    kept: list[dict] = []
    total = 0
    for item in items:
        if len(kept) >= max(0, max_items) or total + len(item["text"]) > max(0, max_chars):
            return kept, True
        kept.append(item)
        total += len(item["text"])
    return kept, False


def _select(messages: list[dict], findings: list[dict], max_items: int, max_chars: int) -> tuple[list[dict], bool]:
    """Fit messages and findings into the budgets; the oldest messages yield first."""
    reserve = min(sum(len(f["text"]) for f in findings), FINDINGS_RESERVE)
    msg_kept, msg_cut = _apply_budgets(
        list(reversed(messages)), max_items - min(len(findings), max_items), max_chars - reserve
    )
    used = sum(len(m["text"]) for m in msg_kept)
    find_kept, find_cut = _apply_budgets(
        list(reversed(findings)), max_items - len(msg_kept), max_chars - used
    )
    return list(reversed(msg_kept)) + list(reversed(find_kept)), msg_cut or find_cut


def format_block(items: list[dict]) -> str:
    """Render items as a compact human-readable context block."""
    if not items:
        return ""
    return "\n".join(["<TRACE MEMORY>", *synthetic_mod.render_records(items), "</TRACE MEMORY>"])


def _approved_rules(project_root: Path | None, query: str | None) -> list[rules_mod.Rule]:
    if os.environ.get("TRACE_NOTES_FIRST") == "0" or not query or project_root is None:
        return []
    root = Path(project_root)
    if not (root / rules_mod.RULES_PATH).is_file():
        return []
    try:
        approved = rules_mod.load(root)
        return [] if approved.approval_errors else rules_mod.mentioned(approved.approved, query)
    except (OSError, ValueError):
        return []


def approved_notes(project_root: Path | None, query: str | None) -> str:
    """Approved rules the request names, rendered as plain notes."""
    return rules_mod.render_notes(_approved_rules(project_root, query))


def get_session_start_context(
    trace_db_path: str | Path,
    *,
    exclude_session_id: str | None = None,
    max_items: int = MAX_ITEMS,
    max_chars: int = MAX_CHARS,
    query: str | None = None,
    task_id: str | None = None,
    use_bound_task: bool = True,
    project_root: Path | None = None,
    file: str | None = None,
    notes_first: bool = False,
) -> dict[str, Any]:
    """Assemble bounded prior-session context. Never raises for DB problems.

    With ``notes_first`` (automatic injection only), approved rules that the
    request names replace the recall block: the result has ``notes`` set and no
    items. Deeper memory stays available through explicit pulls.

    With ``query`` (the new session's task prompt), prior messages that match
    it are kept ahead of the plain recency tail.

    Returns {"items", "text", "truncated", "stats"}. Empty memory, missing
    DB, or any retrieval error yields items=[] and text="".
    """
    started = time.perf_counter()
    stats: dict[str, Any] = {
        "prior_sessions": [],
        "message_items": 0,
        "finding_items": 0,
        "latency_ms": 0,
    }
    if notes_first:
        db_guess = Path(trace_db_path)
        rules = _approved_rules(project_root or (db_guess.resolve().parent.parent
                                if db_guess.parent.name == ".agent-memory" else None), query)
        if rules:
            selected = rules[:max(0, min(MAX_ITEMS, max_items))]
            notes = rules_mod.render_notes(selected)
            while selected and len(notes) > max_chars:
                selected.pop()
                notes = rules_mod.render_notes(selected)
            stats["notes"] = True
            stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return {"items": [], "text": notes, "notes": notes,
                    "truncated": len(selected) < len(rules), "stats": stats}
    try:
        db_path = Path(trace_db_path)
        if not db_path.exists():
            return {"items": [], "text": "", "truncated": False, "stats": stats}
        conn = store_mod.connect(db_path)
        try:
            # Staleness checks need the project tree: <project>/.agent-memory/memory.db
            root = project_root or (db_path.resolve().parent.parent if db_path.parent.name == ".agent-memory" else None)
            task_id = task_id or (task_library.bound_task_id(conn, exclude_session_id) if use_bound_task else None)
            retired = list(episodic_mod.superseded_map(conn))
            if file is not None and task_id is None:
                return {"items": [], "text": "", "truncated": False, "stats": stats}
            if task_id is not None:
                store_mod.ensure_evidence_schema(conn)
                max_chars = min(max_chars, MAX_TASK_CHARS)
                prior_sessions = []
                findings = _scoped_findings(conn, root, task_id, query, file=file, retired=retired)
                messages = (_relevant_messages(conn, query, exclude_session_id, limit=2, task_id=task_id, retired=retired)
                            if query and file is None else [])
                supported = {item["text"] for item in findings if item.get("evidence")}
                messages = [item for item in messages if item["text"] not in supported]
                if file is None and not findings and not messages:
                    findings = _scoped_findings(conn, root, None, query, retired=retired)
                    if not findings and query:
                        messages = _relevant_messages(conn, query, exclude_session_id, limit=2, retired=retired)
                    stats["task_fallback"] = bool(findings or messages)
            else:
                matches, symbols = _source_matches(conn, root, None, query, retired)
                relevant = (_relevant_messages(conn, query, exclude_session_id, retired=retired, symbols=symbols)
                            if query else [])
                exact = _scoped_findings(conn, root, None, query, exact=matches) if matches else []
                if symbols:
                    exact = [item for item in exact if item.get("evidence") or not item["role"].startswith("observation")]
                if exact or symbols:
                    findings = list(reversed(exact))
                    supported = {item["text"] for item in exact if item.get("evidence")}
                    messages = list(reversed([item for item in relevant if item["text"] not in supported][:2]))
                    prior_sessions = list(dict.fromkeys(item["session"] for item in messages))
                    max_chars = min(max_chars, MAX_TASK_CHARS)
                else:
                    ranked = _scoped_findings(conn, root, None, query, retired=retired) if query else []
                    # Prompt hooks must not present recent chatter as evidence for
                    # an unrelated request. Keep continuity when the user asks to pick work up.
                    focused = notes_first and query and not _PICKS_UP.search(query)
                    findings = list(reversed(ranked)) if ranked or focused else _recent_findings(conn, root, retired=retired)
                    tail_limit = 0 if focused else (MAX_TASK_TAIL if relevant else MAX_TAIL_MESSAGES)
                    messages, prior_sessions = _tail_messages(conn, exclude_session_id, tail_limit, retired=retired)
                    if relevant:
                        max_chars = min(max_chars, MAX_TASK_CHARS)
                        stats["relevant_items"] = len(relevant)  # Before dropping those that are also recent.
                        seen = {m["text"] for m in messages}
                        relevant = [m for m in relevant if m["text"] not in seen]
                        # _select keeps the END of the list first, so relevant hits win.
                        messages += list(reversed(relevant))
        finally:
            conn.close()
    except Exception:
        return {"items": [], "text": "", "truncated": False, "stats": stats}

    try:
        if task_id is not None:
            items, truncated = [], False
            # Keep matched decisions across files ahead of routine transcript excerpts.
            failure = next((item for item in findings[1:] if item.get("previously_failed_checks")), None)
            priority = [failure] if failure else []
            remaining = [item for item in findings[1:] if item is not failure]
            decisions = [item for item in remaining if item.get("evidence") and item.get("code")
                         and item["role"].startswith("decision (verified)") and not item.get("uncertain")]
            other = [item for item in remaining if item not in decisions]
            for item in [*findings[:1], *priority, *decisions, *messages, *other]:
                if item.get("code_targets") and len(synthetic_mod.render_user_block([*items, item])) > max_chars:
                    item = {**item, "code_targets": [
                        {key: value for key, value in target.items() if key != "decision_excerpt"}
                        for target in item["code_targets"]
                    ]}
                    truncated = True
                if (item.get("acceptance") and len(synthetic_mod.render_user_block([*items, item])) > max_chars):
                    item = {key: value for key, value in item.items() if key != "acceptance"}
                    truncated = True
                if item.get("code_targets") and len(synthetic_mod.render_user_block([*items, item])) > max_chars:
                    item = {key: value for key, value in item.items() if key != "code_targets"}
                if len(items) < max_items and len(synthetic_mod.render_user_block([*items, item])) <= max_chars:
                    items.append(item)
                else:
                    truncated = True
        else:
            items, truncated = _select(messages, findings, max_items, max_chars)
        # Oldest first, so the newest session is the one labeled "previous".
        items.sort(key=lambda i: (i["kind"] != "message", str(i.get("when") or "")))
        while items and len(synthetic_mod.render_user_block(items)) > max_chars:
            oldest_message = next((i for i in items if i["kind"] == "message"), None) if task_id is None else None
            items.remove(oldest_message if oldest_message is not None else items[-1])
            truncated = True
        if task_id is not None:
            prior_sessions = list(dict.fromkeys(i["session"] for i in items if i["kind"] == "message"))
        text = format_block(items)
    except Exception:  # noqa: BLE001 - one bad row must not break the agent's session
        return {"items": [], "text": "", "truncated": False, "stats": stats}
    stats["prior_sessions"] = prior_sessions
    stats["message_items"] = sum(1 for i in items if i["kind"] == "message")
    stats["finding_items"] = sum(1 for i in items if i["kind"] == "finding")
    stats["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return {
        "items": items,
        "text": text,
        "truncated": truncated,
        "stats": stats,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI: print the session-start block (or nothing). Always fail-open."""
    sys.stdout.reconfigure(encoding="utf-8")  # see memory.message_context.main
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Assemble TRACE session-start context")
    parser.add_argument("--db", required=True, help="TRACE memory.db path")
    parser.add_argument("--exclude-session", default=None, help="Current session id to exclude")
    args = parser.parse_args(argv)
    try:
        result = get_session_start_context(args.db, exclude_session_id=args.exclude_session)
    except Exception:
        return 0
    stats = dict(result.get("stats", {}))
    stats["items"] = len(result.get("items", []))
    stats["chars"] = sum(len(item.get("text", "")) for item in result.get("items", []))
    sys.stderr.write(json.dumps(stats, sort_keys=True) + "\n")
    if result["text"]:
        sys.stdout.write(result["text"] + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
