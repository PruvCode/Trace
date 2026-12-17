"""Local transcript evidence, independent of benchmark names or prompts."""

from contextlib import closing

import pytest

from memory import episodic, session_context, store, transcript
from trace_memory import project


@pytest.fixture
def db(tmp_path):
    project.init_project(tmp_path)
    with closing(store.connect(tmp_path / ".agent-memory/memory.db")) as conn:
        yield conn


def add(db, *lines, role="user", session="a", **kw):
    return [transcript.record_message(db, session_id=session, role=role, content=s, **kw) for s in lines]


def search(db, query="What is the current API timeout?", **kw):
    return session_context.search_context(db, query, **kw)


BASE = "The API timeout is 30 seconds."
CHANGE = "Increase the API timeout to 60 seconds."


@pytest.mark.parametrize(
    "updates",
    [
        [CHANGE],
        ["Set the API timeout to 80 seconds."],
        [CHANGE, "Set the API timeout to 30 seconds."],
        [CHANGE, "Increase the API timeout to 75 seconds.", "Set the API timeout to 90 seconds."],
    ],
)
def test_current(db, updates):
    ids = add(db, BASE, *updates)
    rows = search(db)
    assert [r["id"] for r in rows] == ids[-1:]
    assert rows[0]["possible_supersedes"] == ids[:-1]
    assert transcript.count_messages(db) == len(ids)


def test_past(db):
    add(db, BASE, CHANGE)
    assert {r["content"] for r in search(db, "What was the previous API timeout?")} == {BASE, CHANGE}


@pytest.mark.parametrize(
    "other",
    [
        "Temporarily increase the API timeout to 60 seconds.",
        "If offline, set the API timeout to 60 seconds.",
        "Set the staging API timeout to 60 seconds.",
        "Set the API timeout to 60 seconds for v2.",
        "Set the public API timeout to 60 seconds.",
        "Do not set the API timeout to 60 seconds.",
        "Should we increase the API timeout to 60 seconds?",
        "Try setting the API timeout to 60 seconds.",
    ],
)
def test_separate(db, other):
    add(db, BASE, other)
    assert BASE in [r["content"] for r in search(db)]
    assert not any("possible_supersedes" in r for r in search(db))


def test_conflict(db):
    ids = add(db, BASE, "The API timeout is 45 seconds.", timestamp="2025-01-01T00:00:00Z")
    rows = search(db)
    assert len(rows) == 2
    assert all(r["conflicts_with"] == [i for i in ids if i != r["id"]] for r in rows)


def test_authority(db):
    add(db, BASE)
    add(db, CHANGE, role="assistant")
    assert BASE in [r["content"] for r in search(db)]
    assert not any("possible_supersedes" in r for r in search(db))


def test_explicit(db):
    kw = dict(type="decision", repo="local", source="agent")
    old = episodic.record_event(db, payload={"summary": BASE}, **kw)
    new = episodic.record_event(db, payload={"summary": CHANGE, "supersedes": old}, **kw)
    assert [r["id"] for r in search(db)] == [new]


def test_chain(db, tmp_path):
    ids = add(
        db, "The frontend service is maintained by Priya.", "Priya moved the deployment pipeline to GitHub Actions."
    )
    add(db, "Paul moved the deployment pipeline to CircleCI.", "Priya bought a house.")
    q = "Which deployment pipeline is used by the frontend service maintainer?"
    assert {r["id"] for r in search(db, q)} == set(ids)
    assert len(search(db, q, limit=1)) == 1
    assert not search(db, q, file="src/other.py")
    other = tmp_path / "other"
    other.mkdir()
    project.init_project(other)
    assert not project.get_recent_context(other, q)


def test_long_prompt(db):
    add(db, "Nadia saw the yellow sailboat at the marina.")
    q = "What happened to Nadia near the marina? " + "Discuss the possible outcomes. " * 21
    assert search(db, q)[0]["id"] == 1
    assert not search(db, q, mode="exact")
    assert not search(db, q.replace("Nadia", "Hanna").replace("marina", "library"))


def test_empty_brief(db, tmp_path):
    add(db, "Nadia kept the compass in her suitcase.")
    text = project.engineering_brief(tmp_path, query="Where was Nadia's compass?")["text"]
    assert "suitcase" in text and "transcript" in text.lower() and "1" in text


def test_ordered_history_requires_explicit_choice(db, monkeypatch):
    # Phase 15: trusted timestamps (strictly increasing) generalize the view
    # by default; numbering alone (equal timestamps) still needs the flag.
    t1 = "2026-01-01T00:00:00+00:00"
    transcript.record_message(db, session_id="a", role="user", content="4. The owner of Willow is Jess.", timestamp=t1)
    transcript.record_message(db, session_id="a", role="user", content="6. The owner of Willow is Minh.", timestamp=t1)
    q = "Who is the owner of Willow?"
    monkeypatch.delenv("TRACE_ORDERED_HISTORY", raising=False)
    assert len(search(db, q)) == 2
    monkeypatch.setenv("TRACE_ORDERED_HISTORY", "1")
    assert search(db, q)[0]["possible_supersedes"] == [1]
    assert len(search(db, "Who was the previous owner of Willow?")) == 2


@pytest.mark.parametrize(
    "kw",
    [
        {"session": "b"},
        {"metadata": {"status": "hypothesis"}},
        {"timestamp": "1990-04-11T03:01:00Z"},
    ],
)
def test_scope_and_time(db, kw):
    add(db, BASE)
    add(db, CHANGE, **kw)
    assert len(search(db)) == 2


def test_trigger_controls(db):
    from memory import transcript_evidence

    add(db, "Riley keeps the archive at Willow.")
    rows = transcript.search_messages(db)
    calls = []
    for q in ("Where is Riley?", "Where was the archive before?", "archive"):
        transcript_evidence.expand(q, rows, lambda phrase: calls.append(phrase) or [])
    assert not calls
    transcript_evidence.expand("What is the location of the owner of Willow?", [], lambda t: calls.append(t) or [])
    assert calls == ['"Willow"']


def test_verified_fallback_survives_transcript_match(db):
    add(db, "The Atlas delay is 3 seconds.", "Set the Atlas delay to 8 seconds.")
    verified = episodic.record_event(
        db, type="decision", repo="local", source="agent",
        payload={"status": "verified", "summary": "The Atlas delay is 3 seconds."},
    )
    rows = search(db, "What is the current Atlas delay?")
    assert any(r["kind"] == "event" and r["id"] == verified for r in rows)
    assert not any("possible_supersedes" in r for r in rows)


def test_single_complete_attribute_does_not_expand(db):
    from memory import transcript_evidence

    add(db, "The release manager of the North Coast team is Serena.")
    calls = []
    transcript_evidence.expand(
        "Who is the release manager of the North Coast team?",
        transcript.search_messages(db), lambda t: calls.append(t) or [],
    )
    assert not calls
