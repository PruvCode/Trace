"""A continuing chat gets memory that is new to it, once."""

import json

import pytest

from memory import store, transcript
from trace_memory import native, project

REASON = "it lacked multi-row transactions"
ASK = "Why did we reject MongoDB for the ledger?"


@pytest.fixture
def root(tmp_path):
    root = tmp_path.resolve() / "repo"
    root.mkdir()
    project.init_project(root)
    (tmp_path / "s.jsonl").write_text("", encoding="utf-8")
    remember(root, "old", f"We rejected MongoDB for the ledger because {REASON}.")
    return root


def remember(root, session, text):
    with store.connect(project.db_path(root)) as conn:
        transcript.record_message(conn, session_id=f"claude:{session}", role="user", content=text)


def turn(root, prompt, number, reply="Done."):
    payload = {"session_id": "s", "cwd": str(root), "prompt_id": f"t{number}", "prompt": prompt,
               "last_assistant_message": reply, "transcript_path": str(root.parent / "s.jsonl")}
    told = native.dispatch("claude", "UserPromptSubmit", root, {**payload, "hook_event_name": "UserPromptSubmit"})
    native.dispatch("claude", "Stop", root, {**payload, "hook_event_name": "Stop"})
    return json.dumps(told)


def test_a_question_later_in_a_chat_still_gets_its_answer_once(root):
    remember(root, "older", "Use tabs in the Makefile.")
    turn(root, "Does the Makefile use tabs?", 1)
    assert turn(root, ASK, 2).count(REASON) == 1
    assert REASON not in turn(root, ASK, 3)


def test_another_chat_saving_something_does_not_repeat_old_memory(root):
    assert REASON in turn(root, ASK, 1)
    remember(root, "parallel", "Use tabs in the Makefile.")
    assert REASON not in turn(root, ASK, 2)
    assert "Use tabs" in turn(root, "Does the Makefile use tabs?", 3)


def test_a_later_unrelated_request_gets_nothing(root):
    turn(root, ASK, 1)
    assert turn(root, "Run the linter", 2) == "{}"


def test_memory_is_sent_again_after_the_host_compacts_the_chat(root):
    assert REASON in turn(root, ASK, 1)
    assert REASON not in turn(root, ASK, 2)
    with (root.parent / "s.jsonl").open("a", encoding="utf-8") as log:
        log.write('{"type":"system","subtype":"compact_boundary"}\n')
    assert REASON in turn(root, ASK, 3)
