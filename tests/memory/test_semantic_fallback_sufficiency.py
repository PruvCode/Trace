"""Regression tests for evidence-sufficiency-based semantic fallback (Defect 1)."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from memory import episodic, semantic, session_context, store, task_library, transcript


def _fake_model(np, keywords_to_dim: dict[str, int]):
    class FakeModel:
        spec = semantic.MINILM

        def __init__(self):
            self.np = np

        def encode(self, texts):
            mat = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for i, text in enumerate(texts):
                low = text.lower()
                for kw, dim in keywords_to_dim.items():
                    if kw in low:
                        mat[i, dim] += 1.0
                norm = float(np.linalg.norm(mat[i]))
                if norm > 0:
                    mat[i] /= norm
            return mat

    return FakeModel()


def test_partial_irrelevant_lexical_hit_still_triggers_semantic_fallback(tmp_path: Path, monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/fake/minilm")
    monkeypatch.setattr(
        semantic,
        "_model",
        lambda kind: _fake_model(np, {
            "ingestion": 1, "worker": 1, "retry": 1, "production": 2, "prod": 2,
            "limit": 3, "attempts": 3,
        }),
    )
    semantic._TRANSCRIPT_VECTOR_CACHE.clear()

    db = tmp_path / "memory.db"
    with closing(store.connect(db)) as conn:
        store.init_schema(conn)
        transcript.record_message(
            conn,
            session_id="s1",
            role="user",
            content="Staging background job retry setting is 2 attempts.",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        transcript.record_message(
            conn,
            session_id="s1",
            role="user",
            content="Prod ingestion worker allows 5 attempts before dead-lettering.",
            timestamp="2026-01-01T00:01:00+00:00",
        )
        # "retry" partially hits staging turn, but prod + ingestion are missing lexically.
        results = session_context.search_context(
            conn, "What is the production ingestion worker retry limit?", limit=10
        )
        contents = [r["content"] for r in results]
        assert any("5 attempts" in c for c in contents), f"Missing semantic recovery in {contents}"
        assert "5 attempts" in contents[0]


def test_version_cue_missing_triggers_semantic_fallback(tmp_path: Path, monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/fake/minilm")
    monkeypatch.setattr(
        semantic,
        "_model",
        lambda kind: _fake_model(np, {
            "auth": 1, "oauth2": 1, "v2": 2, "second": 2, "revision": 2, "api": 3,
        }),
    )
    semantic._TRANSCRIPT_VECTOR_CACHE.clear()

    db = tmp_path / "memory.db"
    with closing(store.connect(db)) as conn:
        store.init_schema(conn)
        transcript.record_message(
            conn,
            session_id="s1",
            role="user",
            content="API v1 uses legacy HMAC tokens for auth.",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        transcript.record_message(
            conn,
            session_id="s1",
            role="user",
            content="The second API revision switches authentication to OAuth2.",
            timestamp="2026-01-01T00:01:00+00:00",
        )
        results = session_context.search_context(conn, "Which auth does API v2 use?", limit=10)
        contents = [r["content"] for r in results]
        assert any("OAuth2" in c for c in contents)


def test_semantic_fallback_preserves_verified_decision_and_isolation(tmp_path: Path, monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/fake/minilm")
    monkeypatch.setattr(
        semantic,
        "_model",
        lambda kind: _fake_model(np, {"database": 1, "prototyping": 2, "local": 2}),
    )
    semantic._TRANSCRIPT_VECTOR_CACHE.clear()

    db_a = tmp_path / "a.db"
    db_b = tmp_path / "b.db"
    with closing(store.connect(db_b)) as conn_b:
        store.init_schema(conn_b)
        transcript.record_message(
            conn_b,
            session_id="sb",
            role="user",
            content="Secret other project uses DynamoDB for local prototyping.",
            timestamp="2026-01-01T00:00:00+00:00",
        )
    with closing(store.connect(db_a)) as conn_a:
        store.init_schema(conn_a)
        episodic.record_event(
            conn_a,
            type="decision",
            repo="app",
            source="agent",
            payload={"decision": "Production database is SQLite.", "status": "verified"},
        )
        transcript.record_message(
            conn_a,
            session_id="s-bound",
            role="system",
            source_id="session:s-bound",
            content="Session started",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        transcript.record_message(
            conn_a,
            session_id="s-bound",
            role="user",
            content="Bound task uses Redis for local prototyping.",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        task_library.bind_session(conn_a, task_library.create_task(conn_a, "isolated")["id"], "s-bound")
        transcript.record_message(
            conn_a,
            session_id="s-main",
            role="user",
            content="Quick sandbox suggestion: spin up MongoDB locally for early experiments.",
            timestamp="2026-01-01T00:01:00+00:00",
        )
        results = session_context.search_context(conn_a, "Which database was suggested for local prototyping?", limit=10)
        joined = " ".join(r["content"] for r in results)
        assert "MongoDB" in joined
        assert "SQLite" in joined
        assert "DynamoDB" not in joined
        assert "Redis" not in joined
