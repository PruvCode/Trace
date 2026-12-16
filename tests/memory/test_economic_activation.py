"""Exclusive tests for Section 07: Economic Activation Policy in context_manager."""

from __future__ import annotations

from memory import context_manager, query_intelligence


def _eng(text: str, **kw):
    return query_intelligence.analyze(text, **kw)


def test_verified_continuation_bypasses_automatic_injection():
    route, reasons = context_manager.assess_activation(
        _eng("update the session timeout handling"),
        has_relevant_memory=True,
        continuation_verified=True,
        explicit=False,
    )
    assert route == "BYPASS"
    assert any("continuation" in r.lower() for r in reasons)


def test_unknown_continuation_is_never_treated_as_verified():
    route, _ = context_manager.assess_activation(
        _eng("update the session timeout handling"),
        has_relevant_memory=True,
        continuation_verified=False,
        explicit=False,
    )
    assert route != "BYPASS"


def test_explicit_request_never_bypasses_even_on_verified_continuation():
    route, _ = context_manager.assess_activation(
        _eng("fix typo"),
        has_relevant_memory=False,
        continuation_verified=True,
        explicit=True,
    )
    assert route != "BYPASS"


def test_simple_task_with_memory_uses_memory_pathway():
    route, _ = context_manager.assess_activation(
        _eng("update export fields"),
        has_relevant_memory=True,
        continuation_verified=False,
        explicit=False,
    )
    assert route == "MEMORY"


def test_simple_task_without_memory_bypasses():
    route, _ = context_manager.assess_activation(
        _eng("fix typo now"),
        has_relevant_memory=False,
        continuation_verified=False,
        explicit=False,
    )
    assert route == "BYPASS"


def test_location_targeted_and_deep_pathways():
    assert context_manager.assess_activation(_eng("validate_session_token"))[0] == "LOCATION"
    assert context_manager.assess_activation(_eng("check auth logic"), file="auth.py")[0] == "TARGETED"
    trace = _eng('Traceback (most recent call last):\n  File "a/b.py", line 3, in boom\nValueError: broken')
    assert context_manager.assess_activation(trace)[0] == "DEEP"


def test_production_host_hook_activation_eliminates_unnecessary_scans(tmp_path, monkeypatch):
    """End-to-end production wiring test: message_context.build_message_context uses
    assess_activation() to actually skip get_session_start_context on BYPASS and MEMORY."""
    from contextlib import closing
    from memory import lookup, message_context, retrieval_candidates, session_context, store
    from trace_memory import cli, project

    (tmp_path / "auth.py").write_text("def validate_session_token(tok):\n    return tok.startswith('s_')\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    db = project.db_path(tmp_path)
    assert cli.main([
        "record", "--type", "decision",
        "--message", "All export responses must use snake_case customer_id and omit legacy_code.",
        str(tmp_path),
    ]) == 0

    calls = {"fallback_scan": 0, "deep_gather": 0}
    orig_scan = session_context.get_session_start_context
    orig_gather = retrieval_candidates.gather_ranked

    def counted_scan(*a, **kw):
        calls["fallback_scan"] += 1
        return orig_scan(*a, **kw)

    def counted_gather(*a, **kw):
        calls["deep_gather"] += 1
        return orig_gather(*a, **kw)

    monkeypatch.setattr(session_context, "get_session_start_context", counted_scan)
    monkeypatch.setattr(retrieval_candidates, "gather_ranked", counted_gather)

    # 1. Trivial prompt with no relevant memory -> BYPASS, zero fallback DB scan
    res_bypass = message_context.get_message_start_context(
        opencode_db_path=tmp_path / "none.db",
        trace_db_path=db,
        project_dir=tmp_path,
        query="fix typo now",
        session_id="ses_fresh_1",
    )
    assert res_bypass["text"] == ""
    assert res_bypass["stats"]["activation_pathway"] == "BYPASS"
    assert calls["fallback_scan"] == 0

    # 2. Fresh task matching prior decision -> MEMORY pathway delivers brief, zero fallback DB scan
    res_mem = message_context.get_message_start_context(
        opencode_db_path=tmp_path / "none.db",
        trace_db_path=db,
        project_dir=tmp_path,
        query="update customer_id export fields",
        session_id="ses_fresh_2",
    )
    assert "snake_case" in res_mem["text"]
    assert res_mem["stats"]["activation_pathway"] == "MEMORY"
    assert calls["fallback_scan"] == 0

    # 3. Exact symbol lookup via production lookup() -> LOCATION pathway, zero deep gather_ranked
    with closing(store.connect(db)) as conn:
        out = lookup.lookup(conn, tmp_path, query="validate_session_token", session_id="ses_lkp")
    assert "validate_session_token" in out
    assert lookup._LAST.activation_pathway == "LOCATION"
    assert calls["deep_gather"] == 0
