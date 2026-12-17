"""Regression tests for unified conceptual query routing (Defect 2)."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from memory import lookup, query_intelligence, search_routing, store


def test_conceptual_queries_with_engineering_cues_route_to_unified():
    q1 = query_intelligence.analyze(
        "Support --state=closed for merged pull requests.\n"
        "Currently `gh pr list` only returns open items instead of merged ones."
    )
    assert query_intelligence.is_unified_task(q1) is True

    q2 = query_intelligence.analyze("Where does parse_config_timeout live and read env defaults?")
    assert q2.intent in ("config", "conceptual")
    assert query_intelligence.is_unified_task(q2) is True

    q3 = query_intelligence.analyze("Check src/server.py behavior around keepalive")
    assert query_intelligence.is_unified_task(q3) is True

    q4 = query_intelligence.analyze("Fix compiler crash\n\nFixes #4412")
    assert query_intelligence.is_unified_task(q4) is True


def test_short_exact_and_structured_function_spec_preserve_legacy_route():
    exact = query_intelligence.analyze("parse_token")
    assert exact.intent == "exact_symbol"
    assert query_intelligence.is_unified_task(exact) is False

    short_single = query_intelligence.analyze("build")
    assert query_intelligence.is_unified_task(short_single) is False

    short = query_intelligence.analyze("parse json payload")
    assert query_intelligence.is_unified_task(short) is False

    repoqa_style = query_intelligence.analyze(
        "\n1. **Purpose**: Combine adjacent string literals into one valid expression.\n"
        "2. **Input**: Takes a list of AST nodes.\n"
        "3. **Output**: Returns normalized expression string.\n"
    )
    assert query_intelligence.is_unified_task(repoqa_style) is False


def test_discover_calls_gather_ranked_for_unified_conceptual_query(tmp_path: Path, monkeypatch):
    db = tmp_path / "memory.db"
    with closing(store.connect(db)) as conn:
        store.init_schema(conn)
        called = {"unified": 0, "legacy": 0}

        def fake_gather(conn, project, eng, scope, mode="auto", file=None, budgets=None):
            called["unified"] += 1
            return []

        def fake_legacy(conn, query, scope, mode, *, eng=None):
            called["legacy"] += 1
            return [], "lexical"

        monkeypatch.setattr(lookup.retrieval_candidates, "gather_ranked", fake_gather)
        monkeypatch.setattr(lookup, "_discover_legacy", fake_legacy)

        parsed = search_routing.parse("Support `--state=closed` flag instead of open-only listing")
        lookup.discover(conn, parsed, "code", "auto", project=tmp_path)
        assert called["unified"] == 1
        assert called["legacy"] == 0

        parsed_spec = search_routing.parse("1. **Purpose**: Parse integer token.\n2. **Input**: raw string.")
        lookup.discover(conn, parsed_spec, "code", "auto", project=tmp_path)
        assert called["legacy"] == 1
