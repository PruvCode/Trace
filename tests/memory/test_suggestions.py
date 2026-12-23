"""Decisions are suggested from saved chat and recorded only when a person accepts them."""

import json

import pytest

from memory import episodic, session_context, store, suggestions, task_library, transcript
from trace_memory import cli, project


@pytest.fixture
def root(tmp_path):
    project.init_project(tmp_path)
    return tmp_path


def say(root, content, role="user", session="s"):
    with store.connect(project.db_path(root)) as conn:
        return transcript.record_message(conn, session_id=session, role=role, content=content)


def pending(root):
    with store.connect(project.db_path(root)) as conn:
        return suggestions.pending(conn)


def run(root, *args):
    return cli.main(["decisions", *args, "--project", str(root)])


@pytest.mark.parametrize(("role", "text"), [
    ("user", "Let's use Postgres for the job queue."),
    ("user", "Don't retry POST requests to the billing service."),
    ("user", "Looks good, but never log the customer email."),
    ("assistant", "**Decision:** keep the export schedule at 02:00 UTC."),
    ("assistant", "We decided to store amounts in integer cents."),
])
def test_a_clear_decision_is_suggested(root, role, text):
    message = say(root, text, role)
    assert [(item["message_id"], item["said_by"]) for item in pending(root)] == [(message, role)]


@pytest.mark.parametrize(("role", "text"), [
    ("user", "Should we use Postgres for the job queue?"),
    ("user", "Don't worry about the billing service timeout."),
    ("user", "Run the billing service tests again."),
    ("user", "```\nnever retry the billing service\n```"),
    ("user", "> Don't retry the billing service."),
    ("user", "Do not deploy the billing service on Friday.\n" + "Background detail about the project. " * 60),
    ("assistant", "SQLite connections must never cross threads, which is why it failed."),
    ("assistant", "Maybe let's use Postgres for the job queue."),
])
def test_other_talk_is_not_suggested(root, role, text):
    say(root, text, role)
    assert pending(root) == []


def test_private_task_conversation_is_not_suggested(root):
    with store.connect(project.db_path(root)) as conn:
        task = task_library.create_task(conn, "Private work")["id"]
        transcript.record_message(conn, session_id="private", role="system", content="Session started",
                                  source_id="session:private")
        transcript.record_message(conn, session_id="private", role="user", content="Let's use Postgres for the job queue.")
        task_library.bind_session(conn, task, "private")
    assert pending(root) == []


def test_accepting_records_a_linked_decision_that_leads_recall(root, capsys):
    message = say(root, "Don't retry POST requests to the billing service.")
    key = pending(root)[0]["id"]
    assert run(root, "accept", key) == 0
    with store.connect(project.db_path(root)) as conn:
        event = conn.execute("SELECT id, type, payload FROM events").fetchone()
        assert event["type"] == "decision"
        assert json.loads(event["payload"])["message"] == "Don't retry POST requests to the billing service."
        assert [row[0] for row in conn.execute("SELECT transcript_id FROM event_evidence")] == [message]
        found = session_context.search_context(conn, "are POST requests to the billing service retried")
        assert (found[0]["kind"], found[0]["id"]) == ("event", event["id"])
    assert pending(root) == []
    assert run(root, "accept", key) == cli.EXIT_USAGE


def test_rewording_keeps_the_suggestion_from_coming_back(root):
    say(root, "Don't retry POST requests to the billing service.")
    assert run(root, "accept", pending(root)[0]["id"], "--message", "Billing calls are sent once: duplicates charge twice.") == 0
    assert pending(root) == []


def test_a_rejected_suggestion_is_not_shown_or_recorded(root):
    say(root, "Don't retry POST requests to the billing service.")
    assert run(root, "reject", pending(root)[0]["id"]) == 0
    say(root, "Don't retry POST requests to the billing service!", session="later")
    assert pending(root) == []
    with store.connect(project.db_path(root)) as conn:
        assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 0


def test_a_recorded_decision_is_not_suggested_again(root):
    with store.connect(project.db_path(root)) as conn:
        episodic.record_event(conn, type="decision", repo="demo", payload={
            "message": "POST requests to the billing service are never retried."})
    say(root, "Don't retry POST requests to the billing service.")
    assert pending(root) == []


def test_a_message_that_already_backs_a_decision_is_not_suggested(root):
    message = say(root, "Never run that sum on a page load.")
    with store.connect(project.db_path(root)) as conn:
        episodic.record_event(conn, type="decision", repo="demo", payload={"message": "Sales totals are built each night."},
                              evidence=[{"type": "transcript", "message_id": message}])
    assert pending(root) == []


@pytest.mark.parametrize("args", [["accept"], ["reject"], ["list", "abc"], ["accept", "a", "b", "--message", "x"], ["accept", "nope"]])
def test_unclear_commands_change_nothing(root, args, capsys):
    say(root, "Let's use Postgres for the job queue.")
    assert run(root, *args) == cli.EXIT_USAGE
    assert len(pending(root)) == 1
