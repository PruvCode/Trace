"""Token-budget-aware selection of evidence for delivery to the agent.

Internal retrieval may inspect broadly; delivery is a greedy, diversity-
preserving subset under an explicit budget. Token counting uses the
declared MiniLM reference tokenizer when its assets are configured
(``TRACE_SEMANTIC_MODEL_DIR``) and falls back to a labelled
characters/4 estimate otherwise. Reference-token counts are never
presented as provider token usage.
"""

from __future__ import annotations

import hashlib
import json
import os

_REFERENCE_TOKENIZER = None
_REFERENCE_TRIED = False
_REFERENCE_ENV = None


def tokenizer_identity() -> str:
    """Identity of the token counter in use: 'minilm-reference' or 'chars4-estimate'."""
    return "minilm-reference" if _load_reference_tokenizer() is not None else "chars4-estimate"


def _load_reference_tokenizer():
    global _REFERENCE_TOKENIZER, _REFERENCE_TRIED, _REFERENCE_ENV
    folder = os.environ.get("TRACE_SEMANTIC_MODEL_DIR")
    if _REFERENCE_TRIED and _REFERENCE_ENV == folder:
        return _REFERENCE_TOKENIZER
    _REFERENCE_TRIED = True
    _REFERENCE_ENV = folder
    _REFERENCE_TOKENIZER = None
    if not folder:
        return None
    try:
        from tokenizers import Tokenizer

        from .local_directory import local_directory

        path = local_directory(folder) / "tokenizer.json"
        if path.is_file():
            tok = Tokenizer.from_file(str(path))
            tok.no_padding()
            tok.no_truncation()
            _REFERENCE_TOKENIZER = tok
    except Exception:
        _REFERENCE_TOKENIZER = None
    return _REFERENCE_TOKENIZER


def optimize_cards_by_tokens(cards: list[dict], *, token_budget: int) -> list[dict]:
    """Token-budgeted variant using the declared chars/4 estimate.

    Counts are estimates (see estimate_tokens), labelled as such by the
    caller; they are never presented as provider token usage.
    """
    return optimize_cards(cards, max_chars=max(0, int(token_budget) * 4))


def estimate_tokens(text: str) -> int:
    """Reference-token count when available, else labelled chars/4 estimate."""
    if not text:
        return 0
    tokenizer = _load_reference_tokenizer()
    if tokenizer is not None:
        try:
            return max(1, len(tokenizer.encode(text).ids))
        except Exception:
            pass
    return max(1, (len(text) + 3) // 4)


def card_chars(card: dict) -> int:
    return len(json.dumps(card, ensure_ascii=True, separators=(",", ":"))) + 1


def _key(card: dict):
    # Status/ambiguity cards without a file must never dedupe against each
    # other: target+status identity is part of the key.
    return (card.get("file"), card.get("id") or card.get("symbol") or card.get("target"),
            card.get("status") if not card.get("file") else None,
            tuple(card.get("lines") or ()), hashlib.sha256((card.get("code") or "").encode()).hexdigest())


def optimize_cards(cards: list[dict], *, max_chars: int, reserve_chars: int = 0) -> list[dict]:
    """Deduplicate cards and shrink excerpts (never file identity) to fit.

    Diversity first: one card per file precedes any file's second card.
    Identity (file/symbol/lines) is always preserved; code payload is
    allocated greedily in priority order and trimmed from the tail cards.
    """
    seen = set()
    unique = []
    for card in cards:
        key = _key(card)
        if key in seen:
            continue
        seen.add(key)
        unique.append(dict(card))
    first_per_file, rest, files_seen = [], [], set()
    for card in unique:
        if card.get("file") in files_seen:
            rest.append(card)
        else:
            files_seen.add(card.get("file"))
            first_per_file.append(card)
    ordered = first_per_file + rest
    budget = max(0, max_chars - reserve_chars)
    # Skeleton cost (everything except code) is always affordable first.
    used = 0
    for card in ordered:
        skeleton = dict(card)
        skeleton["code"] = ""
        used += card_chars(skeleton) + (32 if card.get("code") else 0)  # truncated-marker headroom
    for card in ordered:
        code = card.get("code") or ""
        if not code:
            continue
        room = budget - used
        if room <= 0:
            card["code"] = ""
            card["code_truncated"] = True
            continue
        if len(code) > room:
            trimmed = code[:room]
            # Do not cut a span mid-line: back off to the last whole line.
            if room > 40 and "\n" in trimmed:
                trimmed = trimmed.rsplit("\n", 1)[0]
            card["code"] = trimmed
            card["code_truncated"] = True
            used += len(trimmed)
        else:
            used += len(code)
    return ordered


def _location_stub(card: dict, *, compact: bool = False) -> dict:
    stub = {}
    keys = ("symbol", "file", "lines", "status", "target") if compact else ("symbol", "id", "file", "lines", "status", "target")
    for k in keys:
        if k in card:
            stub[k] = card[k]
    if not compact and ("code" in card or card.get("code_truncated")):
        stub["code_truncated"] = True
    return stub


def _serialize_card(card: dict, redact_fn) -> str:
    payload = redact_fn(card) if redact_fn else card
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def enforce_serialized_budget(
    header_lines: list[str],
    cards: list[dict],
    *,
    token_budget: int | None = None,
    max_chars: int | None = None,
    redact_fn=None,
    extra_lines: tuple[str, ...] | list[str] = (),
) -> tuple[list[str], list[dict], bool]:
    """Serialize ``cards`` under a strict token_budget (or max_chars fallback).

    Counts header lines, file paths, line references, JSON structure,
    confidence/constraints lines, and truncation/incomplete-coverage notices
    directly via ``estimate_tokens`` so serialized output never overflows
    ``token_budget``.
    """
    t_budget = None if token_budget is None else max(1, int(token_budget))
    c_budget = None if max_chars is None else max(1, int(max_chars))

    def _fits(cand_lines: list[str]) -> bool:
        joined = "\n".join(cand_lines)
        if t_budget is not None and estimate_tokens(joined) > t_budget:
            return False
        if c_budget is not None and len(joined) > c_budget:
            return False
        return True

    lines = list(header_lines)
    # If the uncompacted header alone exceeds a tight budget, keep essential lines cleanly.
    while len(lines) > 1 and not _fits(lines):
        lines.pop()
    if t_budget is not None and estimate_tokens("\n".join(lines)) > t_budget and lines:
        while lines[0] and estimate_tokens("\n".join(lines)) > t_budget:
            lines[0] = lines[0][:-1]

    rendered: list[dict] = []
    truncated = False
    incomplete = False
    for raw_card in cards:
        card = dict(raw_card)
        line = _serialize_card(card, redact_fn)
        if _fits([*lines, line]):
            lines.append(line)
            rendered.append(card)
            continue

        truncated = True
        if "related" in card:
            card.pop("related", None)
            card["related_truncated"] = True
            line = _serialize_card(card, redact_fn)
            if _fits([*lines, line]):
                lines.append(line)
                rendered.append(card)
                continue

        if card.get("code"):
            orig_code = card["code"]
            # Binary search largest line-aligned prefix that fits.
            lo, hi = 0, len(orig_code)
            best_card = None
            best_line = None
            while lo <= hi:
                mid = (lo + hi) // 2
                if mid == 0:
                    lo = mid + 1
                    continue
                snippet = orig_code[:mid]
                if "\n" in snippet and mid < len(orig_code):
                    head = snippet.rsplit("\n", 1)[0]
                    if head:
                        snippet = head
                trial = dict(card)
                trial["code"] = snippet
                trial["code_truncated"] = True
                trial_line = _serialize_card(trial, redact_fn)
                if _fits([*lines, trial_line]):
                    best_card = trial
                    best_line = trial_line
                    lo = mid + 1
                else:
                    hi = mid - 1
            if best_card is not None and best_line is not None:
                lines.append(best_line)
                rendered.append(best_card)
                continue

        # Fall back to location-only stub rather than dropping identity silently.
        stub = _location_stub(card)
        stub_line = _serialize_card(stub, redact_fn)
        if _fits([*lines, stub_line]):
            lines.append(stub_line)
            rendered.append(stub)
            continue

        # For the very first card under a very tight budget (e.g. 48-64 tokens),
        # compact secondary header metadata and hash IDs so primary file identity survives.
        if not rendered:
            c_stub = _location_stub(card, compact=True)
            c_line = _serialize_card(c_stub, redact_fn)
            while len(lines) > 1 and not _fits([*lines, c_line]):
                lines.pop()
            if _fits([*lines, c_line]):
                lines.append(c_line)
                rendered.append(c_stub)
                continue
            compact_hdr = ["TRACE context."]
            if _fits([*compact_hdr, c_line]):
                lines = [*compact_hdr, c_line]
                rendered.append(c_stub)
                continue

        incomplete = True
        break

    if incomplete or truncated:
        notice = (
            "Incomplete coverage: token budget reached."
            if incomplete
            else "Results truncated to fit budget."
        )
        if _fits([*lines, notice]):
            lines.append(notice)
        elif incomplete:
            short_notice = "Truncated (budget)."
            if _fits([*lines, short_notice]):
                lines.append(short_notice)

    for note in extra_lines:
        if note and _fits([*lines, note]):
            lines.append(note)

    # Hard final invariant: never return serialized text over t_budget.
    if t_budget is not None:
        while len(lines) > 1 and estimate_tokens("\n".join(lines)) > t_budget:
            removed = lines.pop()
            if removed.startswith("{") and rendered:
                rendered.pop()
                truncated = True
    return lines, rendered, truncated
