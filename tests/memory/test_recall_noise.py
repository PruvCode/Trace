"""Automated notices are not the user's words, and recorded decisions lead the chat that mentions them."""

import json

import pytest

from memory import dialogue, episodic, session_context, store, synthetic, transcript
from trace_memory import native, project

NOTICE = "<task-notification>\n<task-id>b1</task-id>\n<summary>Background command finished</summary>\n</task-notification>"
REMINDER = "<system-reminder>\nPull request 7 was merged, so its branch no longer updates it.\n</system-reminder>\n"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACE_CONTEXT_DELIVERY_MODE", raising=False)
    project.init_project(tmp_path)
    return tmp_path


def submit(root, prompt, event="UserPromptSubmit", turn="t1", host="claude"):
    key = "last_assistant_message" if event == "Stop" else "prompt"
    return native.dispatch(host, event, root, {
        "hook_event_name": event, "session_id": "s", "cwd": str(root), "prompt_id": turn, "turn_id": turn, key: prompt})


def saved(root):
    with store.connect(project.db_path(root)) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT role, content FROM transcript_messages WHERE role <> 'system' ORDER BY id")]


def say(conn, session, ask, reply=None):
    first = transcript.record_message(conn, session_id=session, role="user", content=ask)
    if reply:
        transcript.record_message(conn, session_id=session, role="assistant", content=reply)
    return first


def test_a_notice_is_not_saved_or_answered_from_memory(root):
    assert submit(root, NOTICE) == {}
    submit(root, "The build is finished.", "Stop")
    assert saved(root) == [("assistant", "The build is finished.")]


def test_only_the_users_words_are_saved_after_a_notice(root):
    submit(root, REMINDER + NOTICE + "\n\nPrepare the release")
    assert saved(root) == [("user", "Prepare the release")]


@pytest.mark.parametrize("text", [
    "Why does Claude send <system-reminder>x</system-reminder> blocks?",
    "<system-reminder> never closed, what is this?",
    "<div>keep</div>",
])
def test_the_users_own_markup_is_kept(root, text):
    submit(root, text)
    assert saved(root) == [("user", text)]


def test_an_approved_rule_that_looks_like_a_notice_is_still_framed():
    assert synthetic.render_rules_block(REMINDER.strip()).startswith(synthetic.RULES_TITLE)


def test_notices_saved_earlier_are_skipped_and_replace_nothing(root):
    with store.connect(project.db_path(root)) as conn:
        for i in range(10):
            say(conn, f"n{i}", f"Fix the typo on page {i}.", "Done.")
        old = say(conn, "a", "Which branch updates the merged pull request?", "The release branch updates it.")
        say(conn, "b", REMINDER, "Understood, the branch of the merged pull request is left alone.")
        turns = transcript.search_turns(conn, "merged pull request branch")
        assert {turn.messages[0].id: turn.replaced_by for turn in turns}[old] is None
        assert not any("system-reminder" in m.content for turn in turns for m in turn.messages)
    assert "system-reminder" not in dialogue.recall(project.db_path(root), "now", "Which branch updates the pull request?")


@pytest.mark.parametrize(("announcement", "retires"), [
    ("The nightly export is done. I also replaced the lint script.", False),
    ("The nightly export moves on. A published export cannot be replaced.", False),
    ("The nightly export schedule in the billing job is replaced: it now runs hourly.", True),
])
def test_only_the_replaced_subject_is_retired(root, announcement, retires):
    details = " It reads the billing schedule, the export bucket and the nightly job settings."
    with store.connect(project.db_path(root)) as conn:
        for i in range(10):
            say(conn, f"n{i}", f"Fix the typo on page {i}.", "Done.")
        old = say(conn, "a", "When does the nightly billing export job run?", "The schedule is 02:00.")
        say(conn, "b", "Continue", announcement + details)
        turns = transcript.search_turns(conn, "nightly billing export schedule")
    assert bool({turn.messages[0].id: turn.replaced_by for turn in turns}[old]) is retires


def test_a_decision_that_answers_the_question_comes_first(root):
    with store.connect(project.db_path(root)) as conn:
        for i in range(6):
            say(conn, f"s{i}", "Continue", "The security fixes are merged and the release checks for 2.4 are running. " * 9)
        decision = episodic.record_event(conn, type="decision", repo="demo", payload={
            "message": "The security fixes go into release 2.4 because a published version is final.", "status": "verified"})
        found = session_context.search_context(conn, "why were the security fixes included in release 2.4")
        assert (found[0]["kind"], found[0]["id"]) == ("event", decision)
        assert any(row["kind"] == "transcript" for row in found)
        say(conn, "short", "The security fixes go into release 2.4 tonight.")
        weak = session_context.search_context(conn, "security fixes tonight release")
        assert weak[0]["kind"] == "transcript", json.dumps(weak[:2])
