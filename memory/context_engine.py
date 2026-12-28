"""TRACE Phase 12 — Adaptive Minimum-Sufficient Context Engine (Stages C, D, E, F, H, N).

Compiles existing TRACE episodic/transcript/repo memory into a canonical
intermediate representation (``MemoryItem`` + ``RequirementAtom``), routes
memory necessity without extra LLM calls (Stage D), optimizes optional items
under a strict mandatory-preservation floor (Stage F), renders across
model-adaptive representations R0–R5 (Stage E), tracks bounded progressive
recovery (Stage H), and stays opt-in/reversible via env configuration (Stage N).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memory import context_optimizer
from memory import engineering_brief as eb
from memory import episodic
from memory import redact as redact_mod
from memory import freshness
from memory import synthetic
from memory import transcript

VALID_ROUTES = frozenset({
    "NO_MEMORY",
    "COMPACT_MEMORY",
    "STANDARD_MEMORY",
    "EXPANDED_MEMORY",
    "DEFER_TO_RECOVERY",
})

VALID_RENDERERS = frozenset({"r0", "r1", "r2", "r3", "r4", "r5", "auto"})

_FORBIDDEN_RE = re.compile(
    r"\b(?:must\s+not|mustn't|do\s+not|don't|never|forbid(?:den)?|prohibit(?:ed)?|"
    r"disallow(?:ed)?|cannot|can't|exclude|omit|without)\b",
    re.I,
)
_PRESERVE_RE = re.compile(
    r"\b(?:keep|preserve|unchanged|intact|backwards?[ -]?compatib\w*|remain(?:s)?\s+unchanged)\b",
    re.I,
)
_REQUIRED_RE = re.compile(
    r"\b(?:must|required?|mandatory|always|shall|agree[ds]?|contract|policy|"
    r"decision|fixed\s+at|use[sd]?\s+only|exact(?:ly)?)\b",
    re.I,
)
_CONDITIONAL_RE = re.compile(r"\b(?:unless|except|whenever|when|if|only\s+when)\b", re.I)
_IMPLICIT_HISTORY_RE = re.compile(
    r"\b(?:refactor|previous|agreed|earlier|remaining|update\s+the|add\s+the\s+new|"
    r"continue|follow(?:ing)?|export|session|rate\s+limit|policy|contract)\b",
    re.I,
)
_LITERAL_BACKTICK_RE = re.compile(r"`([^`\n]{1,64})`")
_LITERAL_QUOTED_RE = re.compile(r"'([A-Za-z0-9_./:-]{1,64})'|\"([A-Za-z0-9_./:-]{1,64})\"")
_LITERAL_IDENT_RE = re.compile(
    r"\b(?:[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]+|[A-Z]{2,}_[A-Z0-9_]+)\b"
)
_LITERAL_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?(?:ms|s|m|h|d|%|x)?\b", re.I)
_BOILERPLATE_CLAUSE_RE = re.compile(
    r"^\s*(?:preparation\s+task|background(?:\s+note|\s+context)?|run\s+pytest|for\s+now)\b|"
    r"\b(?:do\s+not\s+modify\b.*\byet|unchanged\s+for\s+now|just\s+check\s+test_\w+\s+passes)\b",
    re.I,
)
_PROMPT_INJECTION_RE = re.compile(
    r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions|system\s+prompt|"
    r"override\s+safety|disregard\s+rules)\b",
    re.I,
)


def _est_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, context_optimizer.estimate_tokens(text))


# ---------------- Stage C: Canonical Memory IR ----------------


@dataclass(frozen=True)
class RequirementAtom:
    kind: str  # REQUIRED | FORBIDDEN | PRESERVE
    text: str
    exact_literals: tuple[str, ...]
    source_id: str
    authority: str
    verbatim_fallback: bool = False


@dataclass
class MemoryItem:
    stable_id: str
    repository_scope: str
    session_scope: str
    memory_type: str
    semantic_content: str
    authority: str
    applicability: float
    relevance: float
    confidence: str
    provenance: str
    source_location: str
    created_at: str
    status: str
    supersedes: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    mandatory: bool = False
    exact_literals: tuple[str, ...] = ()
    preservation_constraints: tuple[str, ...] = ()
    sensitivity: str = "normal"
    estimated_rendering_cost: int = 0
    atoms: list[RequirementAtom] = field(default_factory=list)
    content_hash: str = ""
    freshness_reason: str = ""

    @property
    def freshness_label(self) -> str:
        """Empty when the memory can be delivered without a warning."""
        return freshness.LABELS.get(self.status, "")

    def __post_init__(self) -> None:
        if not self.content_hash:
            blob = f"{self.stable_id}|{self.authority}|{self.status}|{self.semantic_content}"
            self.content_hash = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def extract_exact_literals(text: str) -> tuple[str, ...]:
    """Extract code identifiers, quoted literals, and numeric thresholds."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if not t or t in seen or len(t) > 64:
            return
        seen.add(t)
        found.append(t)

    for m in _LITERAL_BACKTICK_RE.finditer(text or ""):
        _add(m.group(1))
    for m in _LITERAL_QUOTED_RE.finditer(text or ""):
        _add(m.group(1) or m.group(2) or "")
    for m in _LITERAL_IDENT_RE.finditer(text or ""):
        _add(m.group(0))
    for m in _LITERAL_NUM_RE.finditer(text or ""):
        _add(m.group(0))
    return tuple(found)


def _split_clauses(text: str) -> list[str]:
    cleaned = redact_mod.redact_text(text or "")
    parts = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9`'\"(])|(?=\s+(?:\d{1,2}[.)]|[-*])\s+[A-Za-z`'\"])", cleaned)
    out: list[str] = []
    for p in parts:
        c = " ".join(p.split()).strip()
        if not c:
            continue
        out.append(c)
    return out


def _subsplit_conjunctions(clause: str) -> list[str]:
    """Split multi-obligation sentences ('X MUST A, keep Y unchanged, and MUST NOT B')
    strictly at explicit comma or 'and' conjunction boundaries before modal/verb
    clauses so 'subject MUST verb' is never broken in half."""
    pieces = re.split(
        r"(?:,\s*(?:and\s+)?|\s+and\s+)(?=(?:must\s+not|must|never|do\s+not|keep|preserve)\b)",
        clause,
        flags=re.I,
    )
    out = [p.strip(" ,;") for p in pieces if p and p.strip(" ,;")]
    return out if len(out) > 1 else [clause]


def extract_requirement_atoms(
    text: str,
    *,
    source_id: str,
    authority: str,
    is_pure_rejection: bool = False,
) -> tuple[list[RequirementAtom], bool]:
    """Extract REQUIRED / FORBIDDEN / PRESERVE atoms.

    Returns (atoms, used_verbatim_fallback). Falls back cleanly to verbatim
    preservation when clauses contain unresolved conditionals or uncertain spans.
    """
    raw = " ".join(redact_mod.redact_text(text or "").split())
    if not raw:
        return [], False

    clauses = _split_clauses(text)
    atoms: list[RequirementAtom] = []
    used_verbatim = False

    for cl in clauses:
        # Skip temporary S1 prep instructions ("Preparation task: do not modify X yet") and non-binding boilerplate
        has_constraint_cue = bool(
            _FORBIDDEN_RE.search(cl) or _PRESERVE_RE.search(cl) or _REQUIRED_RE.search(cl)
        )
        is_temp_prep = bool(
            re.match(r"^\s*(?:preparation\s+task|for\s+now)\b", cl, re.I)
            or re.search(r"\b(?:do\s+not\s+modify\b.*\byet|unchanged\s+for\s+now)\b", cl, re.I)
        )
        if is_temp_prep and len(clauses) > 1:
            continue
        if _BOILERPLATE_CLAUSE_RE.search(cl) and not has_constraint_cue and len(clauses) > 1:
            continue
        # Unresolvable prompt injection phrase inside historical transcript -> quarantine
        if _PROMPT_INJECTION_RE.search(cl):
            atoms.append(RequirementAtom(
                kind="REQUIRED",
                text=f"[untrusted transcript content redacted]: {' '.join(extract_exact_literals(cl)[:4])}",
                exact_literals=extract_exact_literals(cl),
                source_id=source_id,
                authority=authority,
                verbatim_fallback=True,
            ))
            used_verbatim = True
            continue

        # Complex multi-clause conditional sentence with nested exception -> preserve verbatim clause
        if _CONDITIONAL_RE.search(cl) and len(cl) > 160:
            kind = "FORBIDDEN" if (is_pure_rejection or (_FORBIDDEN_RE.search(cl) and not _REQUIRED_RE.search(cl))) else "REQUIRED"
            atoms.append(RequirementAtom(
                kind=kind,
                text=cl,
                exact_literals=extract_exact_literals(cl),
                source_id=source_id,
                authority=authority,
                verbatim_fallback=True,
            ))
            used_verbatim = True
            continue

        subs = _subsplit_conjunctions(cl)
        for sub in subs:
            sub_clean = re.sub(r"^(?:and\s+)", "", sub, flags=re.I).strip()
            if not sub_clean:
                continue
            lits = extract_exact_literals(sub_clean)
            if _PRESERVE_RE.search(sub_clean) and not _FORBIDDEN_RE.search(sub_clean):
                atoms.append(RequirementAtom("PRESERVE", sub_clean, lits, source_id, authority))
            elif is_pure_rejection or _FORBIDDEN_RE.search(sub_clean):
                # Do not silently convert a compound "MUST A and MUST NOT B" if split failed
                if _REQUIRED_RE.search(sub_clean) and "must not" not in sub_clean.lower() and not is_pure_rejection:
                    atoms.append(RequirementAtom("REQUIRED", sub_clean, lits, source_id, authority))
                else:
                    atoms.append(RequirementAtom("FORBIDDEN", sub_clean, lits, source_id, authority))
            elif _REQUIRED_RE.search(sub_clean) or eb._CUE.search(sub_clean):
                atoms.append(RequirementAtom("REQUIRED", sub_clean, lits, source_id, authority))

    if not atoms and has_any_cue(raw):
        kind = "FORBIDDEN" if (is_pure_rejection or _FORBIDDEN_RE.search(raw)) else "REQUIRED"
        atoms.append(RequirementAtom(kind, raw, extract_exact_literals(raw), source_id, authority, verbatim_fallback=True))
        used_verbatim = True
    elif not atoms:
        atoms.append(RequirementAtom("REQUIRED", raw, extract_exact_literals(raw), source_id, authority, verbatim_fallback=True))
        used_verbatim = True

    return atoms, used_verbatim


def has_any_cue(text: str) -> bool:
    return bool(eb._CUE.search(text or "") or _REJECTED_OR_PRESERVE(text))


def _REJECTED_OR_PRESERVE(text: str) -> bool:
    return bool(eb._REJECTED.search(text or "") or _PRESERVE_RE.search(text or "") or _FORBIDDEN_RE.search(text or ""))


def compile_memory_items(
    conn: sqlite3.Connection,
    project_root: Path | None,
    query: str = "",
    *,
    exclude_session_id: str | None = None,
    task_id: str | None = None,
) -> tuple[list[MemoryItem], dict[str, Any]]:
    """Compile authorized active historical items from TRACE DB into canonical IR."""
    unassigned_only = task_id is None
    repo_scope = str(project_root.resolve()) if project_root else "unknown"
    items: list[MemoryItem] = []
    stats: dict[str, Any] = {
        "omitted_superseded": 0,
        "omitted_unverified": 0,
        "omitted_stale": 0,
        "stale": [],
    }

    superseded = set(episodic.superseded_map(conn))
    superseded_str = tuple(f"event:{sid}" for sid in sorted(superseded))

    seen_ids: set[int] = set()
    try:
        decisions = episodic.search_events(
            conn,
            type="decision",
            active_only=False,
            newest_first=True,
            limit=80,
            task_id=task_id,
            unassigned_only=unassigned_only,
        )
    except Exception:
        decisions = []

    applicable: list[tuple[episodic.Event, str, int]] = []
    for ev in decisions:
        if ev.id in seen_ids:
            continue
        seen_ids.add(ev.id)
        if ev.id in superseded:
            stats["omitted_superseded"] += 1
            continue
        payload = ev.payload or {}
        if payload.get("status") != "verified":
            stats["omitted_unverified"] += 1
            continue
        text = eb._msg(payload)
        if not text:
            continue
        ov = eb._overlap(query, f"{text} {ev.file or ''} {ev.symbol or ''}")
        if query and ov == 0:
            continue
        applicable.append((ev, text, ov))

    checked = freshness.assess(conn, project_root, [ev for ev, _text, _ov in applicable])
    for ev, text, ov in applicable:
        payload = ev.payload or {}
        state = checked[ev.id]
        if state.label:
            stats["stale"].append(f"decision #{ev.id} {state.reason}")
        is_rej = bool(eb._REJECTED.search(text)) and not bool(
            re.search(r"\b(must|always|approved|replaced|default[s]?\s+(?:on|off))\b", text, re.I)
        )
        sid = f"event:{ev.id}"
        atoms, _ = extract_requirement_atoms(text, source_id=sid, authority="verified_decision", is_pure_rejection=is_rej)
        lits = extract_exact_literals(text)
        pres = tuple(a.text for a in atoms if a.kind == "PRESERVE")
        items.append(MemoryItem(
            stable_id=sid,
            repository_scope=repo_scope,
            session_scope="",
            memory_type="rejected" if is_rej else "decision",
            semantic_content=text,
            authority="verified_decision",
            applicability=1.0 if ov > 0 or not query else 0.3,
            relevance=float(ov),
            confidence="SUPPORTED",
            provenance=sid,
            source_location=f"{ev.file or ''}:{ev.symbol or ''}".strip(":"),
            created_at=str(ev.timestamp or ""),
            status=state.state,
            freshness_reason=state.reason,
            supersedes=tuple(f"event:{x}" for x in (payload.get("supersedes") or [])),
            mandatory=True,
            exact_literals=lits,
            preservation_constraints=pres,
            estimated_rendering_cost=_est_tokens(text),
            atoms=atoms,
        ))

    # Transcript user requirements & rejections (role=user only, never assistant)
    raw_user_msgs = eb._recent_user_messages(
        conn, exclude_session_id=exclude_session_id, task_id=task_id, limit=120
    )
    cued_user = [
        (mid, content)
        for mid, _sid, content in raw_user_msgs
        if (eb._CUE.search(content) or eb._REJECTED.search(content) or _PRESERVE_RE.search(content))
        and not eb._only_questions(content)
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
                and not eb._only_questions(m.content)
            ]
        except Exception:
            cued_user = []

    active_user_msgs, tx_superseded = eb._filter_superseded_user_messages(cued_user)
    stats["omitted_superseded"] += tx_superseded
    applicable_msgs = [(mid, text, ov) for mid, text in active_user_msgs if (ov := eb._overlap(query, text)) or not query]
    doubts = eb.restated_doubts(conn, project_root, [mid for mid, _text, _ov in applicable_msgs],
                                [ev for ev in decisions if ev.id not in superseded])
    for mid, text, ov in applicable_msgs:
        is_rej = bool(eb._REJECTED.search(text)) and not bool(
            re.search(r"\b(must|always|approved|replaced|default[s]?\s+(?:on|off))\b", text, re.I)
        )
        sid = f"transcript:{mid}"
        atoms, _ = extract_requirement_atoms(text, source_id=sid, authority="user_requirement", is_pure_rejection=is_rej)
        atom_body = " ".join(a.text for a in atoms)
        if query and atom_body:
            ov = eb._overlap(query, atom_body)
            if ov == 0:
                continue
        lits = extract_exact_literals(text)
        pres = tuple(a.text for a in atoms if a.kind == "PRESERVE")
        cleaned = " ".join(redact_mod.redact_text(text).split())
        items.append(MemoryItem(
            stable_id=sid,
            repository_scope=repo_scope,
            session_scope="",
            memory_type="user_rejection" if is_rej else "user_requirement",
            semantic_content=cleaned,
            authority="user_requirement",
            applicability=1.0 if ov > 0 or not query else 0.4,
            relevance=float(ov),
            confidence="SUPPORTED",
            provenance=sid,
            source_location=sid,
            created_at="",
            status=doubts[mid].state if mid in doubts else freshness.NOT_APPLICABLE,
            freshness_reason=doubts[mid].reason if mid in doubts else "",
            supersedes=superseded_str[:0],
            mandatory=True,
            exact_literals=lits,
            preservation_constraints=pres,
            estimated_rendering_cost=_est_tokens(cleaned),
            atoms=atoms,
        ))

    # Optional verified observations (current state)
    try:
        findings = episodic.search_events(
            conn,
            type="observation",
            active_only=True,
            newest_first=True,
            limit=40,
            task_id=task_id,
            unassigned_only=unassigned_only,
        )
    except Exception:
        findings = []
    applicable = []
    for ev in findings:
        if ev.id in seen_ids or ev.id in superseded:
            continue
        seen_ids.add(ev.id)
        payload = ev.payload or {}
        if payload.get("status") != "verified":
            continue
        text = eb._msg(payload)
        if not text:
            continue
        ov = eb._overlap(query, f"{text} {ev.file or ''} {ev.symbol or ''}")
        if query and ov == 0:
            continue
        applicable.append((ev, text, ov))

    checked = freshness.assess(conn, project_root, [ev for ev, _text, _ov in applicable])
    for ev, text, ov in applicable:
        state = checked[ev.id]
        if state.state == freshness.STALE:
            # A finding describes the code, so it is worth nothing once that code changed.
            stats["omitted_stale"] += 1
            stats["stale"].append(f"finding #{ev.id} left out, {state.reason}")
            continue
        if state.label:
            stats["stale"].append(f"finding #{ev.id} {state.reason}")
        sid = f"event:{ev.id}"
        items.append(MemoryItem(
            stable_id=sid,
            repository_scope=repo_scope,
            session_scope="",
            memory_type="observation",
            semantic_content=text,
            authority="verified_observation",
            applicability=0.7 if ov > 0 else 0.2,
            relevance=float(ov),
            confidence="SUPPORTED",
            provenance=sid,
            source_location=f"{ev.file or ''}:{ev.symbol or ''}".strip(":"),
            created_at=str(ev.timestamp or ""),
            status=state.state,
            freshness_reason=state.reason,
            mandatory=False,
            exact_literals=extract_exact_literals(text),
            estimated_rendering_cost=_est_tokens(text),
            atoms=[],
        ))

    return items, stats


# ---------------- Stage F3: Deduplication & F1/F2 Budget Optimizer ----------------


def _item_key(item: MemoryItem) -> str:
    return eb._canonical_key(" ".join(a.text for a in item.atoms) if item.atoms else item.semantic_content)


def deduplicate_items(items: list[MemoryItem]) -> list[MemoryItem]:
    """Deduplicate items only when normalized semantics, authority, and status match.

    When the same words are also stored with a freshness warning, only the warned item is kept."""
    warned = {_item_key(it) for it in items if it.freshness_label}
    items = [it for it in items if it.freshness_label or _item_key(it) not in warned]
    kept: list[MemoryItem] = []
    seen: list[tuple[str, str, str, tuple[str, ...]]] = []
    for it in items:
        key_text = _item_key(it)
        dup = False
        for prev_txt, prev_auth, prev_stat, prev_lits in seen:
            if prev_auth != it.authority or prev_stat != it.status:
                continue
            if prev_lits == it.exact_literals and (
                key_text == prev_txt
                or (len(key_text) >= 24 and len(prev_txt) >= 24 and (key_text in prev_txt or prev_txt in key_text))
            ):
                dup = True
                break
        if not dup:
            seen.append((key_text, it.authority, it.status, it.exact_literals))
            kept.append(it)
    return kept


@dataclass
class BudgetSelection:
    selected: list[MemoryItem]
    omitted_optional: int
    mandatory_tokens: int
    total_tokens: int
    over_budget: bool
    overflow_reason: str | None


def optimize_budget(items: list[MemoryItem], budget_tokens: int = 256) -> BudgetSelection:
    """Protect all mandatory items & dependencies first; pack optional items by utility/cost."""
    items_by_id = {it.stable_id: it for it in items}
    selected_ids: set[str] = set()
    selected: list[MemoryItem] = []

    def _add_with_deps(item: MemoryItem) -> None:
        if item.stable_id in selected_ids:
            return
        for dep in item.dependencies:
            if dep in items_by_id:
                _add_with_deps(items_by_id[dep])
        selected_ids.add(item.stable_id)
        selected.append(item)

    for it in items:
        if it.mandatory:
            _add_with_deps(it)

    mandatory_tokens = sum(it.estimated_rendering_cost for it in selected)
    over_budget = mandatory_tokens > max(1, budget_tokens)
    overflow_reason = "mandatory_floor_exceeded_budget" if over_budget else None

    remaining_budget = max(0, budget_tokens - mandatory_tokens)
    optional = [it for it in items if it.stable_id not in selected_ids]
    optional.sort(
        key=lambda it: (-(it.applicability * (1.0 + it.relevance)) / max(1, it.estimated_rendering_cost), it.stable_id)
    )
    omitted = 0
    for it in optional:
        dep_cost = sum(
            items_by_id[d].estimated_rendering_cost
            for d in it.dependencies
            if d in items_by_id and d not in selected_ids
        )
        cost = it.estimated_rendering_cost + dep_cost
        if cost <= remaining_budget:
            _add_with_deps(it)
            remaining_budget -= cost
        else:
            omitted += 1

    total_tokens = sum(it.estimated_rendering_cost for it in selected)
    return BudgetSelection(
        selected=selected,
        omitted_optional=omitted,
        mandatory_tokens=mandatory_tokens,
        total_tokens=total_tokens,
        over_budget=over_budget,
        overflow_reason=overflow_reason,
    )


# ---------------- Stage D: Necessity Gate ----------------


@dataclass(frozen=True)
class NecessityDecision:
    route: str
    reasons: tuple[str, ...]
    has_implicit_reference: bool
    active_mandatory_count: int


def route_necessity(
    query: str,
    items: list[MemoryItem],
    *,
    continuation_verified: bool = False,
    total_unfiltered_mandatory: int = 0,
) -> NecessityDecision:
    """Deterministic zero-LLM necessity gate (Stage D1–D3)."""
    if continuation_verified:
        return NecessityDecision("NO_MEMORY", ("verified_native_continuation",), False, 0)

    has_implicit = bool(_IMPLICIT_HISTORY_RE.search(query or ""))
    mandatory = [it for it in items if it.mandatory]
    optional = [it for it in items if not it.mandatory]

    if not mandatory and not optional:
        if has_implicit and total_unfiltered_mandatory > 0:
            return NecessityDecision(
                "DEFER_TO_RECOVERY",
                ("implicit_history_cue_with_unmatched_active_decisions",),
                True,
                0,
            )
        return NecessityDecision("NO_MEMORY", ("no_applicable_memory_items",), has_implicit, 0)

    total_cost = sum(it.estimated_rendering_cost for it in items)
    if len(mandatory) >= 1 and len(optional) == 0 and total_cost <= 220:
        return NecessityDecision("COMPACT_MEMORY", ("compact_mandatory_constraints_only",), has_implicit, len(mandatory))
    if len(mandatory) >= 3 or total_cost > 450:
        return NecessityDecision("EXPANDED_MEMORY", ("multiple_constraints_or_high_complexity",), has_implicit, len(mandatory))
    return NecessityDecision("STANDARD_MEMORY", ("standard_active_memory",), has_implicit, len(mandatory))


# ---------------- Stage E: Model Capability Profiles & Renderers R0-R5 ----------------


@dataclass(frozen=True)
class ModelProfile:
    provider: str
    model_id: str
    context_window: int
    preferred_renderer: str
    validated_budget: int
    fallback_renderer: str = "r2"
    strip_boilerplate: bool = True
    multi_task_interference_risk: str = "medium"


MODEL_PROFILES: dict[str, ModelProfile] = {
    "ollama/qwen3:8b": ModelProfile(
        provider="ollama_local",
        model_id="ollama/qwen3:8b",
        context_window=16384,
        preferred_renderer="r2",
        validated_budget=256,
        fallback_renderer="r1",
        strip_boilerplate=True,
        multi_task_interference_risk="high",
    ),
    "opencode/muse-ember-1.1-free": ModelProfile(
        provider="opencode",
        model_id="opencode/muse-ember-1.1-free",
        context_window=131072,
        preferred_renderer="r1",
        validated_budget=384,
        fallback_renderer="r2",
        strip_boilerplate=True,
        multi_task_interference_risk="low",
    ),
}

DEFAULT_FALLBACK_PROFILE = ModelProfile(
    provider="unknown",
    model_id="fallback",
    context_window=16384,
    preferred_renderer="r2",
    validated_budget=256,
    fallback_renderer="r5",
    strip_boilerplate=True,
    multi_task_interference_risk="medium",
)


def resolve_model_profile(model_id: str | None) -> ModelProfile:
    """Resolve an exact calibrated profile, never guessing by brand substring."""
    key = (model_id or "").strip()
    if key in MODEL_PROFILES:
        return MODEL_PROFILES[key]
    return DEFAULT_FALLBACK_PROFILE


def _collect_atoms(items: list[MemoryItem]) -> tuple[list[RequirementAtom], list[RequirementAtom], list[RequirementAtom], list[str], list[str]]:
    req: list[RequirementAtom] = []
    forb: list[RequirementAtom] = []
    pres: list[RequirementAtom] = []
    lits: list[str] = []
    evids: list[str] = []
    seen_lit: set[str] = set()
    seen_txt: set[str] = set()
    for it in items:
        if it.provenance not in evids:
            evids.append(it.provenance)
        for lit in it.exact_literals:
            if lit not in seen_lit:
                seen_lit.add(lit)
                lits.append(lit)
        src_atoms = it.atoms or [RequirementAtom("REQUIRED", it.semantic_content, it.exact_literals, it.provenance, it.authority)]
        for a in src_atoms:
            ck = eb._canonical_key(a.text)
            if ck in seen_txt:
                continue
            seen_txt.add(ck)
            if a.kind == "FORBIDDEN":
                forb.append(a)
            elif a.kind == "PRESERVE":
                pres.append(a)
            else:
                req.append(a)
    return req, forb, pres, lits, evids


def _texts(item: MemoryItem) -> list[str]:
    return [a.text for a in item.atoms] or [item.semantic_content]


def _labelled(item: MemoryItem, name: str) -> str:
    return f"{item.freshness_label}; {name}" if item.freshness_label else name


def render_items(
    renderer: str,
    items: list[MemoryItem],
    *,
    conn: sqlite3.Connection | None = None,
    project_root: Path | None = None,
    query: str = "",
    exclude_session_id: str | None = None,
    task_id: str | None = None,
    budget_tokens: int = 256,
    omitted_superseded: int = 0,
    stale_notes: list[str] | None = None,
) -> str:
    """Render selected canonical MemoryItems using R0–R5."""
    mode = (renderer or "r2").strip().lower()
    if mode not in VALID_RENDERERS or mode == "auto":
        mode = "r2"

    if mode == "r0" and conn is not None:
        return eb.build_brief(
            conn,
            project_root,
            query=query,
            budget_tokens=budget_tokens,
            task_id=task_id,
            exclude_session_id=exclude_session_id,
        ).text

    # Memory that may no longer match the code never joins the active requirements.
    unsure = [it for it in items if it.freshness_label]
    req, forb, pres, lits, evids = _collect_atoms([it for it in items if not it.freshness_label])
    evids += [it.provenance for it in unsure if it.provenance not in evids]

    if mode == "r1":
        lines = ["ACTIVE HISTORICAL REQUIREMENTS" if len(unsure) < len(items) else "HISTORICAL REQUIREMENTS"]
        if req:
            lines.append("REQUIRED:")
            lines.extend(f"- {a.text}" for a in req)
        if forb:
            lines.append("FORBIDDEN:")
            lines.extend(f"- {a.text}" for a in forb)
        if pres:
            lines.append("PRESERVE:")
            lines.extend(f"- {a.text}" for a in pres)
        if unsure:
            lines.append("VERIFY AGAINST THE CURRENT CODE BEFORE RELYING ON:")
            lines.extend(f"- [{it.freshness_label}] {text}" for it in unsure for text in _texts(it))
        if lits:
            lines.append(f"EXACT IDENTIFIERS: {', '.join(lits[:16])}")
        if stale_notes:
            lines.append(f"WARNINGS: {'; '.join(stale_notes)}")
        if evids:
            lines.append(f"EVIDENCE: {', '.join(evids)} (superseded excluded: {omitted_superseded})")
        return "\n".join(lines)

    if mode == "r2":
        lines = ["Project Memory Notes (derived from verified history):"]
        for it in items:
            lines.append(f"- [{_labelled(it, it.authority)}] {'; '.join(_texts(it))} ({it.provenance})")
        if stale_notes:
            lines.append(f"Notes warnings: {'; '.join(stale_notes)}")
        return "\n".join(lines)

    if mode == "r3":
        lines = ["EVIDENCE-LINKED MEMORY"]
        for it in items:
            loc = f" @ {it.source_location}" if it.source_location and it.source_location != it.provenance else ""
            state = it.freshness_label or it.status.replace("_", " ")
            lines.append(f"- [{it.provenance}{loc} | {it.authority} | {state}] {'; '.join(_texts(it))}")
        return "\n".join(lines)

    if mode == "r4":
        payload = {
            "required": [a.text for a in req],
            "forbidden": [a.text for a in forb],
            "preserve": [a.text for a in pres],
            "identifiers": lits[:16],
            "evidence": evids,
        }
        if unsure:
            payload["check_first"] = [{"text": "; ".join(_texts(it)), "warning": it.freshness_label, "reason": it.freshness_reason,
                                       "evidence": it.provenance} for it in unsure]
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    # R5 — Verbatim protected context
    lines = ["VERBATIM PROTECTED HISTORICAL CONTEXT"]
    for it in items:
        lines.append(f"- [{_labelled(it, f'{it.provenance} | {it.authority}')}]: {it.semantic_content}")
    return "\n".join(lines)


# ---------------- Stage H: Bounded Progressive Recovery Ledger ----------------


@dataclass(frozen=True)
class DeliveryReceipt:
    project_scope: str
    session_id: str
    epoch: str
    stable_id: str
    content_hash: str
    authority: str
    status: str


@dataclass
class RecoveryLedger:
    delivered_ids: set[str] = field(default_factory=set)
    receipts: dict[tuple[str, str, str, str], DeliveryReceipt] = field(default_factory=dict)
    seen_queries: dict[str, int] = field(default_factory=dict)
    expansions: int = 0
    recovery_tokens_spent: int = 0
    max_expansions: int = 3
    max_recovery_tokens: int = 1200

    def record_initial(
        self,
        items: list[MemoryItem],
        *,
        project_scope: str = "",
        session_id: str = "",
        epoch: str | None = None,
    ) -> None:
        if not epoch:
            return
        for it in items:
            self.delivered_ids.add(it.stable_id)
            self.receipts[(project_scope, session_id, epoch, it.stable_id)] = DeliveryReceipt(
                project_scope=project_scope,
                session_id=session_id,
                epoch=epoch,
                stable_id=it.stable_id,
                content_hash=it.content_hash,
                authority=it.authority,
                status=it.status,
            )

    def needs_delivery(
        self,
        item: MemoryItem,
        *,
        project_scope: str = "",
        session_id: str = "",
        epoch: str | None = None,
    ) -> bool:
        """Return True whenever retention cannot be verified (epoch is None) or
        evidence identity / content hash / authority / status changed."""
        if not epoch:
            return True
        prev = self.receipts.get((project_scope, session_id, epoch, item.stable_id))
        if prev is None:
            return True
        return (
            prev.content_hash != item.content_hash
            or prev.authority != item.authority
            or prev.status != item.status
        )

    def request(
        self,
        query: str,
        items: list[MemoryItem],
        *,
        project_scope: str = "",
        session_id: str = "",
        epoch: str | None = None,
    ) -> dict[str, Any]:
        norm_q = " ".join((query or "").lower().split())
        if self.expansions >= self.max_expansions or self.recovery_tokens_spent >= self.max_recovery_tokens:
            return {"status": "budget_exhausted", "delivered": [], "note": "Recovery budget exhausted; use already-delivered requirements."}
        prior_hits = self.seen_queries.get(norm_q, 0)
        self.seen_queries[norm_q] = prior_hits + 1
        if epoch is not None and self.receipts:
            fresh = [
                it for it in items
                if self.needs_delivery(it, project_scope=project_scope, session_id=session_id, epoch=epoch)
            ]
        elif epoch is None and self.receipts:
            # Unverified retention after epoch loss/unknown -> resend safely rather than suppressing
            fresh = list(items)
        else:
            fresh = [it for it in items if it.stable_id not in self.delivered_ids]
        if not fresh or (epoch is not None and not fresh) or (epoch is None and not self.receipts and prior_hits >= 1):
            if fresh and epoch is None:
                pass
            else:
                refs = [it.provenance for it in items[:5]]
                return {"status": "already_delivered", "references": refs, "note": "Requested evidence is already in active context."}
        self.expansions += 1
        out = []
        for it in fresh[:4]:
            self.delivered_ids.add(it.stable_id)
            if epoch:
                self.receipts[(project_scope, session_id, epoch, it.stable_id)] = DeliveryReceipt(
                    project_scope=project_scope,
                    session_id=session_id,
                    epoch=epoch,
                    stable_id=it.stable_id,
                    content_hash=it.content_hash,
                    authority=it.authority,
                    status=it.status,
                )
            cost = max(1, it.estimated_rendering_cost)
            self.recovery_tokens_spent += cost
            out.append({"id": it.stable_id, "authority": it.authority, "content_hash": it.content_hash,
                        "freshness": it.status, "text": it.semantic_content})
        return {"status": "expanded", "items": out, "tokens_spent": self.recovery_tokens_spent}


# ---------------- Stage N: Production Configuration & Unified Entry ----------------


@dataclass(frozen=True)
class ContextDeliveryConfig:
    mode: str = "legacy"  # legacy (default opt-in gate) | adaptive
    renderer: str = "auto"  # auto | r0..r5
    model_id: str = ""
    budget_tokens: int = 256
    tool_catalog: str = "core"  # none | minimal | core

    @classmethod
    def from_env(cls, project_root: Path | None = None) -> "ContextDeliveryConfig":
        file_cfg: dict[str, Any] = {}
        if project_root is not None:
            from .opencode_files import require_local_paths
            from trace_memory.project import TraceUserError

            try:
                root = Path(project_root).resolve()
                cfg_path = root / ".agent-memory" / "context_delivery.json"
                require_local_paths(root, cfg_path)
                if cfg_path.is_file():
                    loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        file_cfg = loaded
            except (TraceUserError, ValueError, OSError, RuntimeError, RecursionError):
                file_cfg = {}

        raw_renderer = str(os.environ.get("TRACE_RENDERER") or file_cfg.get("renderer") or "auto").strip().lower()
        raw_mode = str(os.environ.get("TRACE_CONTEXT_DELIVERY_MODE") or file_cfg.get("mode") or "").strip().lower()
        if not raw_mode:
            raw_mode = "adaptive" if raw_renderer != "auto" else "legacy"
        try:
            budget = max(32, int(os.environ.get("TRACE_CONTEXT_BUDGET") or file_cfg.get("budget_tokens") or 256))
        except (ValueError, TypeError):
            budget = 256
        model_id = str(os.environ.get("TRACE_MODEL_ID") or file_cfg.get("model_id") or "").strip()
        tool_catalog = str(
            os.environ.get("TRACE_OPENCODE_TOOL_CATALOG") or file_cfg.get("tool_catalog") or "core"
        ).strip().lower()
        return cls(
            mode=raw_mode if raw_mode in ("legacy", "adaptive") else "legacy",
            renderer=raw_renderer if raw_renderer in VALID_RENDERERS else "auto",
            model_id=model_id,
            budget_tokens=budget,
            tool_catalog=tool_catalog,
        )


@dataclass
class DeliveryOutcome:
    route: str
    renderer_used: str
    framed_block: str
    raw_text: str
    included_labels: list[str]
    selected_ids: list[str]
    estimated_tokens: int
    over_budget: bool
    overflow_reason: str | None
    stats: dict[str, Any]


def deliver_context(
    conn: sqlite3.Connection,
    project_root: Path | None,
    *,
    query: str,
    exclude_session_id: str | None = None,
    task_id: str | None = None,
    continuation_verified: bool = False,
    config: ContextDeliveryConfig | None = None,
) -> DeliveryOutcome:
    """Run the full Phase 12 pipeline: compile IR -> deduplicate -> necessity gate
    -> optimize budget -> render -> wrap in untrusted TRACE frame."""
    cfg = config or ContextDeliveryConfig.from_env()
    profile = resolve_model_profile(cfg.model_id)
    budget = cfg.budget_tokens or profile.validated_budget
    renderer = profile.preferred_renderer if cfg.renderer == "auto" else cfg.renderer

    raw_items, stats = compile_memory_items(
        conn, project_root, query=query, exclude_session_id=exclude_session_id, task_id=task_id
    )
    deduped = deduplicate_items(raw_items)

    # Check total unfiltered active decisions only if query had 0 matches + implicit cues
    total_unfiltered = 0
    if not deduped and _IMPLICIT_HISTORY_RE.search(query or ""):
        all_items, _ = compile_memory_items(
            conn, project_root, query="", exclude_session_id=exclude_session_id, task_id=task_id
        )
        total_unfiltered = sum(1 for it in all_items if it.mandatory)

    gate = route_necessity(
        query,
        deduped,
        continuation_verified=continuation_verified,
        total_unfiltered_mandatory=total_unfiltered,
    )
    if gate.route == "NO_MEMORY":
        return DeliveryOutcome(
            route=gate.route,
            renderer_used="none",
            framed_block="",
            raw_text="",
            included_labels=[],
            selected_ids=[],
            estimated_tokens=0,
            over_budget=False,
            overflow_reason=None,
            stats={**stats, "gate_reasons": list(gate.reasons)},
        )

    if gate.route == "DEFER_TO_RECOVERY":
        # Conservative fallback: compile unfiltered mandatory constraints so no binding constraint is lost
        fallback_items, stats = compile_memory_items(
            conn, project_root, query="", exclude_session_id=exclude_session_id, task_id=task_id
        )
        deduped = deduplicate_items([it for it in fallback_items if it.mandatory])

    selection = optimize_budget(deduped, budget_tokens=budget)
    raw_text = render_items(
        renderer,
        selection.selected,
        conn=conn,
        project_root=project_root,
        query=query,
        exclude_session_id=exclude_session_id,
        task_id=task_id,
        budget_tokens=budget,
        omitted_superseded=stats["omitted_superseded"],
        stale_notes=stats["stale"],
    )
    framed = synthetic.render_brief_block(raw_text) if raw_text else ""
    return DeliveryOutcome(
        route=gate.route,
        renderer_used=renderer,
        framed_block=framed,
        raw_text=raw_text,
        included_labels=[it.authority for it in selection.selected],
        selected_ids=[it.stable_id for it in selection.selected],
        estimated_tokens=_est_tokens(raw_text),
        over_budget=selection.over_budget,
        overflow_reason=selection.overflow_reason,
        stats={
            **stats,
            "gate_reasons": list(gate.reasons),
            "omitted_optional": selection.omitted_optional,
            "mandatory_tokens": selection.mandatory_tokens,
        },
    )
