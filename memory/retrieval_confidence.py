"""Calibrated, evidence-based confidence for ranked file candidates.

Confidence is assessed from channel agreement, exact/stack anchors and
score margins — never from a single global cosine threshold.
"""

from __future__ import annotations

SUPPORTED = "SUPPORTED"
PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
RELATED_CANDIDATE = "RELATED_CANDIDATE"
CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
AMBIGUOUS = "AMBIGUOUS"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

_ANCHOR_CHANNELS = {"exact", "stack"}


def assess(candidates, *, obligation: str | None = None, witness: dict | None = None) -> dict:
    """Assess candidate dicts carrying channels/scores/semantic_max and witness metadata.

    Separates candidate relevance from evidence support:
    - Generic-only exact symbol matches do not count as verified anchors.
    - When a query names specific symbols that are absent from the repository
      (with no resolved stack/anchor path), support is capped below SUPPORTED.
    - For ``test_relationship`` obligations, a named implementation anchor alone
      cannot grant SUPPORTED without a verified test witness.
    """
    if not candidates:
        return {"status": INSUFFICIENT_EVIDENCE, "score": 0.0,
                "reasons": ["no candidates were generated"]}
    top = candidates[0]
    channels = set(top.get("channels") or ())
    reasons: list[str] = []
    generic_exact_only = bool(top.get("generic_exact_only"))
    has_stack = "stack" in channels
    has_verified_exact = ("exact" in channels) and not generic_exact_only
    anchor = has_stack or has_verified_exact
    if anchor:
        reasons.append("exact or stack anchor evidence")
    elif "exact" in channels and generic_exact_only:
        reasons.append("only generic/common symbol matched exact channel")
    semantic_max = float(top.get("semantic_max") or 0.0)
    score = 0.25 * min(len(channels), 3) / 3.0
    if anchor:
        score += 0.35
    if semantic_max >= 0.5:
        score += 0.15
    elif semantic_max >= 0.35:
        score += 0.08
    if len(candidates) > 1:
        second = float(candidates[1].get("score") or 0.0)
        first = float(top.get("score") or 0.0)
        if first > 0 and second > 0 and first / second >= 1.5:
            score += 0.15
            reasons.append("clear score margin over runner-up")
    if len(channels) >= 2:
        reasons.append(f"{len(channels)} independent retrieval channels agree")
    score = max(0.0, min(1.0, score))
    if anchor and len(channels) >= 2:
        status = SUPPORTED
    elif anchor or (len(channels) >= 2 and semantic_max >= 0.35):
        status = SUPPORTED if score >= 0.6 else PARTIALLY_SUPPORTED
    elif len(channels) >= 2:
        status = PARTIALLY_SUPPORTED
    elif channels == {"semantic", "semantic_file"} or (channels and semantic_max >= 0.55):
        status = PARTIALLY_SUPPORTED
    elif channels:
        status = AMBIGUOUS
    else:
        status = INSUFFICIENT_EVIDENCE

    # Evidence-support witness checks (separate from candidate relevance).
    if witness is not None:
        spec_q = tuple(witness.get("specific_query_symbols") or ())
        matched_spec = tuple(witness.get("matched_specific_symbols") or ())
        resolved_anchors = tuple(witness.get("resolved_anchor_paths") or ())
        resolved_stacks = tuple(witness.get("resolved_stack_paths") or ())
        has_verified_component = (
            anchor
            or bool(matched_spec)
            or bool(resolved_anchors)
            or bool(resolved_stacks)
            or any(
                c.get("anchor_tests_relation") or c.get("from_anchor_seed")
                for c in candidates[:5]
            )
        )
        if spec_q and not matched_spec and not resolved_anchors and not resolved_stacks:
            reasons.append("requested specific symbols were not found in repository")
            if status in (SUPPORTED, PARTIALLY_SUPPORTED):
                status = RELATED_CANDIDATE
        elif not has_verified_component and status in (SUPPORTED, PARTIALLY_SUPPORTED):
            reasons.append("topical/lexical similarity only; no verified repository witness")
            status = RELATED_CANDIDATE

    if obligation == "test_relationship":
        top_slice = candidates[:5]
        has_test_witness = any(
            c.get("role") == "regression_test"
            and (
                c.get("anchor_tests_relation")
                or bool(c.get("verified_exact_symbols"))
                or (float(c.get("semantic_max") or 0.0) >= 0.55 and len(c.get("channels") or ()) >= 2)
            )
            for c in top_slice
        )
        if has_test_witness and any(c.get("anchor_tests_relation") for c in top_slice):
            status = SUPPORTED
            reasons.append("verified test-to-implementation relation")
        elif status == SUPPORTED and not has_test_witness:
            status = PARTIALLY_SUPPORTED
            reasons.append("no verified test-to-implementation witness found")

    if status == AMBIGUOUS and not reasons:
        reasons.append("only a single weak retrieval channel supports the top file")
    return {"status": status, "score": round(score, 4), "reasons": reasons}


def should_abstain(candidates, confidence: dict) -> bool:
    """Abstain only on genuinely unsupported evidence (not on partial hits).

    Calibrated on a repository-disjoint development subset (positives vs
    no-gold queries): weak top semantic evidence with a diffuse margin and
    no exact/stack anchor abstains; anchored or clearly-led candidates
    never do. The rule requires a semantic channel to have contributed, so
    lexical-only installs cannot false-abstain on a zero semantic score.
    """
    if not candidates:
        return True
    top = candidates[0]
    channels = set(top.get("channels") or ())
    if channels & _ANCHOR_CHANNELS:
        return False
    if top.get("named_anchor") and len(channels) >= 3:
        return False
    # Phase 11 D-P11-21 Cause C completion: a top candidate with a verified
    # structural TESTS relation to a named anchor is relevant-evidence
    # agreement (not mere anchor recognition, §13C): do not abstain purely
    # on low semantic score. Validated against the abstention track before
    # adoption (see NATIVE_RELEVANCE_REMEDIATION.md).
    if top.get("anchor_tests_relation"):
        return False
    if confidence.get("status") == INSUFFICIENT_EVIDENCE:
        return True
    semantic_max = float(top.get("semantic_max") or 0.0)
    if confidence.get("status") == AMBIGUOUS and channels <= {"semantic"} and semantic_max < 0.5:
        return True
    if not (channels & {"semantic", "semantic_file"}):
        return False
    first = float(top.get("score") or 0.0)
    second = float(candidates[1].get("score") or 0.0) if len(candidates) > 1 else 0.0
    margin = first / second if second > 0 else 99.0
    return semantic_max < 0.45 and margin < 1.5
