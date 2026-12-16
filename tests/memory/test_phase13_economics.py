"""Phase 13 exclusive regression tests: D-P13-01 brief footer anti-spelunking
and D-P13-02 content-hash / epoch-aware semantic context deduplication.
"""

from __future__ import annotations

from memory import context_engine as ce
from memory import synthetic


def test_d_p13_01_brief_footer_prevents_spelunking_and_keeps_raw_synthetic_footer():
    framed_brief = synthetic.render_brief_block("ACTIVE CONSTRAINTS\n- use display_name")
    assert framed_brief.startswith(synthetic.BRIEF_TITLE)
    assert "Do not inspect .agent-memory/ or .trace-service/ internals." in framed_brief
    assert "unless superseded by the current request" in framed_brief

    # Raw transcript framing preserves SYNTHETIC_FOOTER verbatim
    raw_block = synthetic.render_user_block([{"kind": "message", "role": "user", "text": "hello"}])
    assert raw_block.endswith(synthetic.SYNTHETIC_FOOTER)


def test_d_p13_02_content_hash_and_epoch_aware_dedup_and_safe_fallback():
    item_v1 = ce.MemoryItem(
        stable_id="transcript:1",
        repository_scope="/repo/a",
        session_scope="s1",
        memory_type="user_requirement",
        semantic_content="batch_export MUST output display_name.",
        authority="user_requirement",
        applicability=1.0,
        relevance=2.0,
        confidence="SUPPORTED",
        provenance="transcript:1",
        source_location="transcript:1",
        created_at="2026-12-16T00:00:00Z",
        status="current",
        mandatory=True,
        estimated_rendering_cost=18,
    )
    ledger = ce.RecoveryLedger(max_expansions=3, max_recovery_tokens=500)
    ledger.record_initial([item_v1], project_scope="/repo/a", session_id="s2", epoch="e1")

    # Same epoch + unchanged hash -> suppressed safely as already_delivered
    assert ledger.needs_delivery(item_v1, project_scope="/repo/a", session_id="s2", epoch="e1") is False
    r_same = ledger.request("display_name", [item_v1], project_scope="/repo/a", session_id="s2", epoch="e1")
    assert r_same["status"] == "already_delivered"

    # Unverified retention (epoch=None) -> NEVER suppress; resends safely
    assert ledger.needs_delivery(item_v1, project_scope="/repo/a", session_id="s2", epoch=None) is True
    r_unknown = ledger.request("display_name", [item_v1], project_scope="/repo/a", session_id="s2", epoch=None)
    assert r_unknown["status"] == "expanded"

    # New epoch after compaction -> resends full item
    assert ledger.needs_delivery(item_v1, project_scope="/repo/a", session_id="s2", epoch="e2") is True
    r_new_epoch = ledger.request("display_name", [item_v1], project_scope="/repo/a", session_id="s2", epoch="e2")
    assert r_new_epoch["status"] == "expanded"

    # Changed content hash -> resends updated item even within e1
    item_v2 = ce.MemoryItem(
        stable_id="transcript:1",
        repository_scope="/repo/a",
        session_scope="s1",
        memory_type="user_requirement",
        semantic_content="batch_export MUST output display_name and currency_code.",
        authority="user_requirement",
        applicability=1.0,
        relevance=2.0,
        confidence="SUPPORTED",
        provenance="transcript:1",
        source_location="transcript:1",
        created_at="2026-12-16T00:00:00Z",
        status="current",
        mandatory=True,
        estimated_rendering_cost=20,
    )
    assert item_v2.content_hash != item_v1.content_hash
    assert ledger.needs_delivery(item_v2, project_scope="/repo/a", session_id="s2", epoch="e1") is True


def test_stage_c_calibrated_profiles_match_empirical_winners():
    assert ce.resolve_model_profile("ollama/qwen3:8b").preferred_renderer == "r2"
    assert ce.resolve_model_profile("opencode/muse-ember-1.1-free").preferred_renderer == "r1"
    assert ce.resolve_model_profile("unknown/experimental-x") == ce.DEFAULT_FALLBACK_PROFILE
