"""Messages sent while Claude Code is still working reach its log, never a prompt hook."""

import json

import pytest

from memory import store, transcript
from trace_memory import native, project


@pytest.fixture
def root(tmp_path):
    (tmp_path / "repo").mkdir()
    project.init_project(tmp_path / "repo")
    return tmp_path / "repo"


def fire(root, event, text, turn="t1", log="s.jsonl"):
    key = "last_assistant_message" if event == "Stop" else "prompt"
    native.dispatch("claude", event, root, {
        "hook_event_name": event, "session_id": "s", "cwd": str(root), "prompt_id": turn, key: text,
        "transcript_path": str(root.parent / log)})


def queue(root, text, uuid="u1", mode="prompt", kind="human", log="s.jsonl", **row):
    with (root.parent / log).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "type": "attachment", "uuid": uuid, "timestamp": "2026-12-22T17:15:53.787Z", "isSidechain": False,
            "attachment": {"type": "queued_command", "prompt": text, "commandMode": mode, "origin": {"kind": kind}},
            **row}) + "\n")


def saved(root):
    with store.connect(project.db_path(root)) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT role, content FROM transcript_messages WHERE role <> 'system' ORDER BY id")]


@pytest.fixture
def log(root):
    path = root.parent / "s.jsonl"
    path.write_text("", encoding="utf-8")
    return path


def test_a_message_sent_mid_turn_is_saved_once_and_in_order(root, log):
    fire(root, "UserPromptSubmit", "Record the demo.")
    queue(root, "Use a larger data set.")
    queue(root, [{"type": "text", "text": "Match this logo."}, {"type": "image", "source": {}}], "u2")
    fire(root, "Stop", "Recorded.")
    fire(root, "Stop", "Recorded.")
    assert saved(root) == [("user", "Record the demo."), ("user", "Use a larger data set."),
                           ("user", "Match this logo."), ("assistant", "Recorded.")]
    with store.connect(project.db_path(root)) as conn:
        assert conn.execute("SELECT timestamp FROM transcript_messages WHERE content LIKE 'Use a%'").fetchone()[0] \
            == "2026-12-22T17:15:53+00:00"


def test_only_the_users_own_messages_are_taken_from_the_log(root, log):
    fire(root, "UserPromptSubmit", "Go.")
    queue(root, "<task-notification>done</task-notification>", "u1", "task-notification", "task-notification")
    queue(root, "From another session.", "u2", kind="peer")
    queue(root, "From a subagent.", "u3", isSidechain=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write('{"type": "assistant", "text": "about \\"queued_command\\""}\n"queued_command"\n{"queued_command"')
    fire(root, "Stop", "Done.")
    assert saved(root) == [("user", "Go."), ("assistant", "Done.")]


def test_secrets_are_removed(root, log):
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    fire(root, "UserPromptSubmit", "Go.")
    queue(root, f"The key is {secret}.")
    fire(root, "Stop", "Done.")
    assert len(saved(root)) == 3 and secret not in str(saved(root))


def test_nothing_from_before_the_turn_or_from_a_paused_turn_is_read(root, log):
    queue(root, "Sent before TRACE saw this chat.", "u1")
    fire(root, "UserPromptSubmit", "First.", "t1")
    fire(root, "Stop", "One.", "t1")
    queue(root, "Sent while paused.", "u2")
    fire(root, "Stop", "Two.", "t2")  # Resumed mid-turn: no hook saw this turn start.
    assert saved(root) == [("user", "First."), ("assistant", "One."), ("assistant", "Two.")]


def test_only_this_sessions_log_is_read(root):
    (root.parent / "other.jsonl").write_text("", encoding="utf-8")
    fire(root, "UserPromptSubmit", "Go.", log="other.jsonl")
    queue(root, "Someone else's words.", log="other.jsonl")
    fire(root, "Stop", "Done.", log="other.jsonl")
    assert saved(root) == [("user", "Go."), ("assistant", "Done.")]


def test_the_question_keeps_its_answer(root, log):
    fire(root, "UserPromptSubmit", "Which database stores the invoices?")
    queue(root, "Also tidy the changelog.")
    fire(root, "Stop", "Postgres, because two servers write at once.")
    with store.connect(project.db_path(root)) as conn:
        turn, = transcript.search_turns(conn, "Which database stores the invoices?")
        assert [m.content for m in turn.messages] == [
            "Which database stores the invoices?", "Also tidy the changelog.",
            "Postgres, because two servers write at once."]
        found, = transcript.search_turns(conn, "tidy changelog")
        assert found.messages[0].content == "Which database stores the invoices?"


def test_a_message_during_a_turn_the_user_did_not_start_stands_alone(root, log):
    fire(root, "UserPromptSubmit", "Which database stores the invoices?", "t1")
    fire(root, "Stop", "Postgres.", "t1")
    fire(root, "UserPromptSubmit", "<task-notification>build finished</task-notification>", "t2")
    queue(root, "Rename the export button.")
    fire(root, "Stop", "Renamed.", "t2")
    with store.connect(project.db_path(root)) as conn:
        turn, = transcript.search_turns(conn, "Rename the export button")
    assert [m.content for m in turn.messages] == ["Rename the export button.", "Renamed."]
