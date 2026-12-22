"""Native conversation recall, using disposable projects only."""
from contextlib import closing

from memory import session_context, store, transcript


def test_weak_matches_survive_a_missing_model_and_inflected_words(tmp_path):
    with closing(store.connect(tmp_path / "db")) as conn:
        store.init_schema(conn)
        transcript.record_message(conn, session_id="a", role="user",
                                  content="I graduated with a degree in physics.")
        for query in ("What degree did I graduate with?", "Earlier: which degree in physics did I receive?"):
            assert session_context.search_context(conn, query)[0]["session_id"] == "a"
        assert not session_context.search_context(conn, '"graduate"')
        assert not session_context.search_context(conn, 'graduate AND physics')
        assert not session_context.search_context(conn, 'Where is the purple CSS grid?')


def test_transcript_vectors_are_opt_in_scoped_and_invalidated(tmp_path, monkeypatch):
    import pytest
    from memory import dialogue, semantic, task_library
    from trace_memory import project

    np = pytest.importorskip("numpy")
    seen = []

    class Encoder:
        def encode(self, texts):
            seen.extend(texts)
            matrix = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for i, text in enumerate(texts):
                matrix[i, int("screen" in text)] = 1
            return matrix

    encoder = Encoder()
    encoder.np = np
    # Unsetting the model folder below must mean "no model", even where the static extra is installed.
    monkeypatch.setattr(semantic, "_packaged_folder", lambda: None)
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/test/model")
    monkeypatch.setattr(semantic, "_model", lambda kind: encoder)
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    target = "Erase dormant accounts after ninety days."
    query = "How long until inactive profiles are deleted?"
    dialogue.capture(db, "test", "origin", "user", target, "one")
    for i in range(12):
        dialogue.capture(db, "test", "noise", "user", f"Help with the screen {i}", str(i))
    with closing(store.connect(db)) as conn:
        for role, metadata in [("tool", {}), ("assistant", {"incomplete": True}),
                               ("assistant", {"part_type": "reasoning"})]:
            transcript.record_message(conn, session_id="noise", role=role, content="hidden", metadata=metadata)
        transcript.record_message(conn, session_id="child", role="system", source_id="session:child",
                                  metadata={"parent_id": "origin"}, content="Session started")
        transcript.record_message(conn, session_id="child", role="user", content="hidden")
    assert not project.index_semantics(tmp_path)["transcripts"]
    assert target not in dialogue.recall(db, "next", query)
    assert project.index_semantics(tmp_path, transcripts=True)["transcripts"] == 13
    assert "hidden" not in seen
    assert project.index_semantics(tmp_path, transcripts=True)["embedded"] == 0
    for mode in ("auto", "semantic", "hybrid"):
        result = project.get_recent_context(tmp_path, query, mode=mode)
        assert result[0]["session_id"] == "origin" and result[0]["kind"] == "transcript"
    assert not project.get_recent_context(tmp_path, query, file="other.py")
    block = dialogue.recall(db, "next", query)
    assert target in block and "screen" not in block
    assert target not in dialogue.recall(db, "origin", query)
    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR")
    assert dialogue.recall(db, "next", "How do we export a PDF?") == ""
    assert "screen" in dialogue.recall(db, "next", "What did we discuss last time?")
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/test/model")
    with closing(store.connect(db)) as conn:
        conn.execute("UPDATE transcript_messages SET content='changed' WHERE content=?", (target,))
        conn.commit()
        assert not session_context.search_context(conn, query)
        conn.execute("UPDATE transcript_messages SET content=? WHERE content='changed'", (target,))
        conn.commit()
        task_library.bind_session(conn, task_library.create_task(conn, "isolated")["id"], "origin")
        assert not session_context.search_context(conn, query)
    project.index_semantics(tmp_path)
    with closing(store.connect(db)) as conn:
        assert not conn.execute("SELECT 1 FROM semantic_vectors WHERE kind='transcript'").fetchone()


def test_a_loose_match_stays_out_of_automatic_recall_but_not_out_of_search(tmp_path, monkeypatch):
    import pytest
    from memory import dialogue, semantic
    from trace_memory import project

    np = pytest.importorskip("numpy")

    class Encoder:
        def encode(self, texts):
            matrix = np.zeros((len(texts), semantic.MINILM.dimension), dtype="<f4")
            for i, text in enumerate(texts):
                matrix[i, :2] = (0.3, 0.954) if "invoice" in text else (1, 0)
            return matrix

    encoder = Encoder()
    encoder.np = np
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", "/test/model")
    monkeypatch.setattr(semantic, "_model", lambda kind: encoder)
    project.init_project(tmp_path)
    db = project.db_path(tmp_path)
    dialogue.capture(db, "test", "a", "user", "Corrected the invoice layout.", "one")
    project.index_semantics(tmp_path, transcripts=True)
    question = "Which vendor maintains our mobile application?"
    assert dialogue.recall(db, "next", question) == ""
    assert project.get_recent_context(tmp_path, question, mode="semantic")


def test_conflicting_active_settings_need_revalidation_until_superseded(tmp_path):
    from memory import episodic, synthetic

    db = tmp_path / "memory.db"
    with closing(store.connect(db)) as conn:
        store.init_schema(conn)

        def decide(text, file="billing.py", **extra):
            return episodic.record_event(conn, type="decision", file=file, repo="project", source="agent",
                                         payload={"message": text, **extra})

        before = decide("Payment timeout is 30 seconds.")
        other = decide("Payment timeout is 10 seconds.", "other.py")
        current = decide("Payment timeout = 60s.")
        rows = session_context.search_context(conn, "Payment timeout", mode="lexical")
        results = {r["id"]: r for r in rows}
        assert results[before]["conflicts_with"] == [current]
        assert results[current]["needs_revalidation"]
        assert "conflicts_with" not in results[other]
        for q in ("", "Payment timeout"):
            items = session_context.get_session_start_context(db, query=q)["items"]
            text = synthetic.render_user_block(items)
            assert "conflicts_with" in text and "needs_revalidation" in text
        decide("Payment timeout = 60 seconds.", supersedes=before)
        rows = session_context.search_context(conn, "Payment timeout", mode="lexical")
        assert all("conflicts_with" not in row and row["id"] != before for row in rows)
