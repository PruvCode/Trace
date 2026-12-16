"""Exclusive regression tests for Priority 1: Evidence-Support Verification (D-P11-22 / D-P11-26).

Verifies:
1. Multi-word backticked/quoted phrases (`cli show`, "Dashboard listening...")
   and file extensions (`f.txt`) do not emit false exact symbols.
2. Generic/builtin exact matches (`set`, `add`, `args`, `Error`) do not grant
   SUPPORTED confidence when requested specific symbols are absent from the repo.
3. For test_discovery (`test_relationship` obligation), a named implementation
   anchor alone cannot grant SUPPORTED without a verified test witness.
4. Positive controls: real specific symbol match, resolved stack frame, and
   verified anchor_tests_relation still receive SUPPORTED confidence.
"""

from __future__ import annotations

import pytest

from memory import query_intelligence, retrieval_confidence


def test_quoted_ident_ignores_multiword_phrases_and_file_extensions():
    q1 = 'Pr Title: chore(cli): mirror cli-daemon spawn pattern in `cli show` Review Comment: missing `stopSelfDestruct()`?'
    eng1 = query_intelligence.analyze(q1)
    assert "stopSelfDestruct" in eng1.symbols
    assert "cli" not in eng1.symbols

    q2 = 'Check "Dashboard listening on port 8080" and "f.txt" and "escaped space in path"'
    eng2 = query_intelligence.analyze(q2)
    assert "Dashboard" not in eng2.symbols
    assert "txt" not in eng2.symbols
    assert "escaped" not in eng2.symbols

    q3 = 'Clarify docs for `Runtime::spawn` and `computeHash(buf, len)`'
    eng3 = query_intelligence.analyze(q3)
    assert "Runtime" in eng3.symbols and "spawn" in eng3.symbols
    assert "computeHash" in eng3.symbols


def test_generic_exact_with_missing_specific_symbols_cannot_be_supported():
    # Counterexample: query asks about observedMap / observedSet (absent from repo),
    # only generic `set`/`add` matched exact channel.
    candidates = [
        {
            "channels": {"exact", "lexical_def", "semantic", "semantic_file"},
            "score": 1.47,
            "semantic_max": 0.52,
            "generic_exact_only": True,
            "verified_exact_symbols": [],
        },
        {
            "channels": {"semantic", "semantic_file"},
            "score": 0.80,
            "semantic_max": 0.41,
        },
    ]
    witness = {
        "specific_query_symbols": ("observedMap", "observedSet"),
        "matched_specific_symbols": (),
        "resolved_anchor_paths": (),
        "resolved_stack_paths": (),
    }
    conf = retrieval_confidence.assess(candidates, obligation="review_context", witness=witness)
    assert conf["status"] != retrieval_confidence.SUPPORTED
    assert any("specific" in r.lower() or "generic" in r.lower() for r in conf["reasons"])


def test_test_discovery_anchor_alone_cannot_grant_supported():
    # Counterexample: implementation anchor matched exact+lexical, but no test file witness exists.
    candidates = [
        {
            "channels": {"exact", "lexical_def", "semantic"},
            "score": 1.80,
            "semantic_max": 0.62,
            "named_anchor": True,
            "role": "implementation",
            "anchor_tests_relation": False,
            "verified_exact_symbols": ["parseRoute"],
        },
    ]
    conf = retrieval_confidence.assess(candidates, obligation="test_relationship")
    assert conf["status"] != retrieval_confidence.SUPPORTED


def test_positive_control_verified_specific_symbol_is_supported():
    candidates = [
        {
            "channels": {"exact", "lexical_def", "semantic"},
            "score": 1.90,
            "semantic_max": 0.65,
            "generic_exact_only": False,
            "verified_exact_symbols": ["stopSelfDestruct"],
            "role": "implementation",
        },
    ]
    witness = {
        "specific_query_symbols": ("stopSelfDestruct",),
        "matched_specific_symbols": ("stopSelfDestruct",),
        "resolved_anchor_paths": (),
        "resolved_stack_paths": (),
    }
    conf = retrieval_confidence.assess(candidates, obligation="review_context", witness=witness)
    assert conf["status"] == retrieval_confidence.SUPPORTED


def test_positive_control_test_discovery_with_verified_test_witness_is_supported():
    candidates = [
        {
            "channels": {"graph", "lexical_def", "semantic"},
            "score": 1.65,
            "semantic_max": 0.58,
            "role": "regression_test",
            "anchor_tests_relation": True,
        },
    ]
    conf = retrieval_confidence.assess(candidates, obligation="test_relationship")
    assert conf["status"] == retrieval_confidence.SUPPORTED


def test_negative_control_generic_topical_similarity_is_related_candidate_not_partial():
    # Counterexample: high semantic + lexical + semantic-seeded graph overlap,
    # but ZERO verified repository witness (no specific symbol, anchor, or stack frame).
    candidates = [
        {
            "channels": {"graph", "lexical_def", "lexical_file", "semantic", "semantic_file"},
            "score": 1.55,
            "semantic_max": 0.58,
            "role": "implementation",
        },
    ]
    witness = {
        "specific_query_symbols": (),
        "matched_specific_symbols": (),
        "resolved_anchor_paths": (),
        "resolved_stack_paths": (),
    }
    conf = retrieval_confidence.assess(candidates, obligation="review_context", witness=witness)
    assert conf["status"] == retrieval_confidence.RELATED_CANDIDATE


def test_negative_control_missing_specific_symbols_even_with_high_semantic_is_related_candidate():
    candidates = [
        {
            "channels": {"lexical_def", "lexical_file", "semantic", "semantic_file"},
            "score": 1.40,
            "semantic_max": 0.62,
            "role": "implementation",
        },
    ]
    witness = {
        "specific_query_symbols": ("renderCustomPipeline", "mergeScheduler"),
        "matched_specific_symbols": (),
        "resolved_anchor_paths": (),
        "resolved_stack_paths": (),
    }
    conf = retrieval_confidence.assess(candidates, obligation="general", witness=witness)
    assert conf["status"] == retrieval_confidence.RELATED_CANDIDATE


def test_positive_control_legitimate_partial_support_with_resolved_anchor_preserved():
    # Positive control: implementation anchor IS resolved in repo, so PARTIALLY_SUPPORTED
    # is genuinely justified for test_relationship even before a test witness is found.
    candidates = [
        {
            "channels": {"lexical_def", "semantic"},
            "score": 1.30,
            "semantic_max": 0.50,
            "named_anchor": True,
            "role": "implementation",
            "anchor_tests_relation": False,
        },
    ]
    witness = {
        "specific_query_symbols": (),
        "matched_specific_symbols": (),
        "resolved_anchor_paths": ("src/billing/invoice.py",),
        "resolved_stack_paths": (),
    }
    conf = retrieval_confidence.assess(candidates, obligation="test_relationship", witness=witness)
    assert conf["status"] == retrieval_confidence.PARTIALLY_SUPPORTED
