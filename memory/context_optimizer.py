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
