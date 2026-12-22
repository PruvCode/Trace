"""Recall returns a request together with the reply that answered it."""

import pytest

from memory import dialogue, episodic, store, transcript


@pytest.fixture
def db(tmp_path):
    path = tmp_path / ".agent-memory" / "memory.db"
    path.parent.mkdir()
    with store.connect(path) as conn:
        store.init_schema(conn)
    return path


def say(db, session, ask, reply=None):
    with store.connect(db) as conn:
        first = transcript.record_message(conn, session_id=session, role="user", content=ask)
        if reply:
            transcript.record_message(conn, session_id=session, role="assistant", content=reply)
    return first


def noise(db, count=20):
    for i in range(count):
        say(db, f"noise{i}", f"Fix the typo on page {i}.", f"Corrected the wording on page {i}.")


def test_recall_returns_the_answer_not_just_the_question(db):
    noise(db)
    say(db, "a", "Why does the connection pool keep exhausting in staging?", "Streamed responses were never closed.")
    assert "never closed" in dialogue.recall(db, "now", "What exhausted the connection pool in staging?")


def test_a_question_is_not_a_requirement(db, monkeypatch):
    noise(db)
    say(db, "a", "What retry policy should the wrapper use by default?", "Three attempts.")
    say(db, "b", "Which colour must the banner use? Always blue.", "Done.")
    for mode in ("legacy", "adaptive"):
        monkeypatch.setenv("TRACE_CONTEXT_DELIVERY_MODE", mode)
        monkeypatch.setenv("TRACE_RENDERER", "r1")
        assert "should the wrapper" not in dialogue.recall(db, "now", "What is the default sidebar width?")
    assert "Always blue" in dialogue.recall(db, "now", "Which colour does the banner use?")


def test_replaced_decision_comes_last_and_is_labelled(db):
    noise(db)
    old = say(db, "a", "What retry policy do we use for requests?", "Retry policy: 3 attempts, fixed backoff.")
    new = say(db, "b", "Revisit the retry policy for requests.", "Replacing the retry policy: 5 attempts, jitter backoff.")
    with store.connect(db) as conn:
        turns = transcript.search_turns(conn, "retry policy backoff")
    assert [(t.messages[0].id, t.replaced_by) for t in turns] == [(new, None), (old, new)]
    assert dialogue.recall(db, "now", "What retry policy backoff applies?").count('"replaced_later":true') == 2


def test_unrelated_and_unanswered_questions_return_nothing(db):
    noise(db)
    say(db, "a", "Which message queue did we choose?")
    with store.connect(db) as conn:
        assert transcript.search_turns(conn, "Which message queue did we choose?") == []
        assert transcript.search_turns(conn, "Who maintains the Android application?") == []
        assert transcript.search_turns(conn, "?!") == []


def test_turns_respect_session_and_evidence_scope(db):
    noise(db)
    say(db, "a", "Where do uploads live?", "Uploads live in bucket alpha.")
    with store.connect(db) as conn:
        assert transcript.search_turns(conn, "where uploads live", exclude_session_id="a") == []
        assert transcript.search_turns(conn, "where uploads live", task_id="other") == []
        ids = [m.id for t in transcript.search_turns(conn, "where uploads live") for m in t.messages]
        event = episodic.record_event(conn, type="decision", source="agent", repo="r",
                                      payload={"message": "Uploads live in alpha."}, evidence=[{"type": "transcript", "message_id": i} for i in ids])
        assert transcript.search_turns(conn, "where uploads live", exclude_superseded=[event]) == []


def test_recall_queries_do_not_scan_every_message(db):
    with store.connect(db) as conn:
        plan = " ".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + transcript._BOUND_SESSIONS))
    assert "SCAN marker" not in plan and "SCAN task_sessions" in plan


def test_sharing_only_filler_words_does_not_retire_a_decision(db):
    noise(db)
    say(db, "a", "Try moving search to Elasticsearch.", "It needed more of the heap than we have, so we went back to Postgres.")
    say(db, "b", "Speed up the import.", "Switched it from inserts to COPY, so more of it is done in batches than we had.")
    with store.connect(db) as conn:
        turns = transcript.search_turns(conn, "Can we move search to Elasticsearch?")
    assert "Postgres" in turns[0].messages[-1].content and turns[0].replaced_by is None


def test_a_recorded_finding_outranks_a_turn_that_only_sounds_similar(db, monkeypatch):
    from memory import semantic, session_context

    noise(db)
    say(db, "a", "Emails land in spam.", "Added a DMARC policy.")
    monkeypatch.setattr(semantic, "message_scores", lambda conn, query, rows: {
        key: 0.9 if "spam" in text else 0.0 for key, text in rows})
    with store.connect(db) as conn:
        event = episodic.record_event(conn, type="decision", source="agent", repo="r",
                                      payload={"message": "Junk mail is filtered by the gateway."})
        rows = session_context.search_context(conn, "Why is junk mail filtered for partners?")
        assert (rows[0]["kind"], rows[0]["id"]) == ("event", event) and "spam" in rows[1]["content"]
        # Words settle this one, so the similar-sounding turn stays out.
        assert not any(t.by_meaning for t in transcript.search_turns(conn, "typo page wording"))


def test_replacement_is_found_through_the_decision_it_replaces(db):
    noise(db)
    say(db, "a", "Which storage backs the response cache?", "The response cache uses hishel with SQLite storage.")
    say(db, "b", "Prices look stale.", "We moved hishel from SQLite to Redis for the cache, with a short lifetime.")
    with store.connect(db) as conn:
        turns = transcript.search_turns(conn, "Which storage backs the response cache?")
    assert "Redis" in turns[0].messages[-1].content and turns[-1].replaced_by


@pytest.mark.parametrize("history", [3, 40])
def test_reworded_question_matches_by_meaning_with_packaged_vectors(db, history):
    pytest.importorskip("wordllama")
    noise(db, history)
    say(db, "a", "Emails to Outlook users land in spam. What did you change?", "Added a DMARC policy.")
    say(db, "b", "Write down the schedule.", "Staff salaries go out on the 25th of every month.")
    assert "25th" in dialogue.recall(db, "now", "When do employees get paid?")
    assert dialogue.recall(db, "now", "Who maintains the Android application?") == ""
