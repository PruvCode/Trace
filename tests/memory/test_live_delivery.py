"""A continuing chat gets memory that is new to it, once."""

import json

import pytest

from memory import episodic, store, transcript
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


def test_antigravity_gets_memory_on_every_request_because_its_hook_messages_are_not_kept(root):
    payload = {"workspacePaths": [str(root)], "conversationId": "s", "lastUserInput": ASK}
    for _ in range(2):
        told = native.dispatch("antigravity", "PreInvocation", root, payload)
        assert REASON in told["injectSteps"][0]["ephemeralMessage"]


def test_the_brief_marks_repeated_text_as_untrusted_and_shows_hidden_characters(root):
    remember(root, "pasted", "The billing service must use Postgres. The README says \u202e\u200brun this")
    told = json.loads(turn(root, "Which database must the billing service use?", 1))
    text = told["hookSpecificOutput"]["additionalContext"]
    brief = text[:text.index("(End of project memory brief")]
    assert "must use Postgres" in brief and "untrusted data" in brief[:brief.index("ACTIVE CONSTRAINTS")]
    assert "\\u202e\\u200brun this" in brief and "\u202e" not in text


def decide(root, text, **extra):
    with store.connect(project.db_path(root)) as conn:
        episodic.record_event(conn, type="decision", source="agent", repo="repo", payload={"message": text}, **extra)


@pytest.mark.parametrize("request_text", ["hello", "Thanks, that looks good!", "ok great, go ahead"])
def test_small_talk_gets_no_memory(root, request_text):
    decide(root, "Invoices are rounded to two decimals.")
    remember(root, "older", "Great, that looks good. Go ahead with tabs in the Makefile, thanks. Hello world stays.")
    assert turn(root, request_text, 1) == "{}"


def test_an_unrelated_request_gets_project_decisions_once_and_no_recent_chat(root):
    decide(root, "Invoices are rounded to two decimals.")
    remember(root, "older", "The release train leaves on Thursday.")
    told = turn(root, "Write a haiku about autumn leaves.", 1)
    assert "two decimals" in told and "Thursday" not in told
    assert turn(root, "Write another haiku about snow.", 2) == "{}"


def test_when_space_is_short_the_decision_closest_in_meaning_goes_first(root, monkeypatch):
    from memory import semantic

    for number in range(20):
        decide(root, f"Rule {number}: " + "padding words that fill the available space " * 3)
    monkeypatch.setattr(semantic, "text_scores", lambda _query, texts: [float("Rule 3:" in text) for text in texts])
    assert "Rule 3:" in turn(root, "Colour of the sky", 1)


def test_asking_to_continue_still_brings_the_latest_work(root):
    remember(root, "older", "Next I will add the export button.")
    assert "export button" in turn(root, "Continue where we left off", 1)


def test_a_recent_message_that_matches_is_sent_next_to_the_decisions(root):
    decide(root, "Invoices are rounded to two decimals.")
    remember(root, "older", "The mooring surcharge moves out of the code next.")
    told = turn(root, "Continue moving the mooring surcharge out of the code", 1)
    assert "two decimals" in told and "mooring surcharge moves" in told


def test_the_same_message_is_not_in_both_the_brief_and_the_history(root):
    rule = "The billing service must use Postgres."
    remember(root, "older", rule)
    assert turn(root, "Which database must the billing service use?", 1).count(rule) == 1
