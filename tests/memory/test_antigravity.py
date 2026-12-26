"""Antigravity: replies come from its chat log, and each message gets its memory once."""

import json

import pytest

from memory import store, transcript
from trace_memory import integrations, native, project

REASON = "it lacked multi-row transactions"
ASK = "Why did we reject MongoDB for the ledger?"


@pytest.fixture
def chat(tmp_path):
    return Chat(tmp_path.resolve())


class Chat:
    """A project and one Antigravity conversation, with log rows shaped like the ones CLI 1.6.4 writes."""

    def __init__(self, base, name="transcript_full.jsonl"):
        self.root = base / "repo"
        self.root.mkdir()
        project.init_project(self.root)
        with store.connect(project.db_path(self.root)) as conn:
            transcript.record_message(conn, session_id="claude:old", role="user",
                                      content=f"We rejected MongoDB for the ledger because {REASON}.")
        self.log = base / "brain" / "c1" / ".system_generated" / "logs" / name
        self.log.parent.mkdir(parents=True)
        self.steps, self.prompt = 0, ""

    def write(self, kind, **row):
        row = {"step_index": self.steps, "type": kind, "status": "DONE", "created_at": f"2026-12-26T10:00:{self.steps:02}Z", **row}
        with self.log.open("a", encoding="utf-8") as log:
            log.write(json.dumps(row) + "\n")
        self.steps += 1

    def hook(self, event, **extra):
        return native.dispatch("antigravity", event, self.root, {
            "workspacePaths": [str(self.root)], "conversationId": "c1", "rootConversationId": "c1",
            "lastUserInput": self.prompt, "transcriptPath": str(self.log), **extra})

    def ask(self, prompt):
        self.prompt = prompt
        self.write("USER_INPUT", content=f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>")
        return json.dumps(self.hook("PreInvocation", invocationNum=0))

    def saved(self):
        with store.connect(project.db_path(self.root)) as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT role, content FROM transcript_messages WHERE session_id = 'antigravity:c1' AND role <> 'system' ORDER BY id")]


def test_setup_registers_the_hook_that_runs_after_a_reply(tmp_path):
    assert set(integrations._entries("antigravity", tmp_path)["hooks"]) == {"PreInvocation", "Stop"}


def test_the_finished_reply_is_saved_once_without_progress_notes(chat):
    chat.ask("Which gate does the release use?")
    chat.write("PLANNER_RESPONSE", content="Let me check.", tool_calls=[{"name": "run_command"}])
    chat.write("GENERIC", content='a tool that prints "PLANNER_RESPONSE"')
    chat.write("PLANNER_RESPONSE", content="It uses the cobalt gate.")
    assert chat.hook("Stop") == {} == chat.hook("Stop")
    assert chat.saved() == [("user", "Which gate does the release use?"), ("assistant", "It uses the cobalt gate.")]


@pytest.mark.parametrize("last", [
    {"content": "Let me check.", "tool_calls": [{"name": "run_command"}]},
    {"content": "Half a rep", "status": "CANCELED"},
    {"content": "", "status": "ERROR"},
])
def test_an_unfinished_turn_saves_no_reply_and_not_the_previous_one(chat, last):
    chat.ask("First question about the gate")
    chat.write("PLANNER_RESPONSE", content="First answer.")
    chat.hook("Stop")
    chat.ask("Second question about the gate")
    chat.write("PLANNER_RESPONSE", **last)
    chat.hook("Stop", terminationReason="USER_CANCELED")
    assert [text for role, text in chat.saved() if role == "assistant"] == ["First answer."]


def test_the_same_words_sent_twice_are_two_messages(chat):
    for number in range(2):
        chat.ask("Run the release tests again")
        chat.write("PLANNER_RESPONSE", content="All passed.")
        chat.hook("Stop")
    assert [role for role, _ in chat.saved()] == ["user", "assistant"] * 2


def test_memory_is_sent_once_and_again_after_the_chat_is_shortened(chat):
    first = json.loads(chat.ask(ASK))
    assert REASON in first["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert chat.hook("PreInvocation", invocationNum=1) == {}  # The next model call for the same message.
    assert REASON not in chat.ask(ASK)
    chat.write("CHECKPOINT", content="summary")
    assert REASON in chat.ask(ASK)


def test_a_message_sent_while_the_agent_works_is_saved_and_gets_its_memory(chat):
    chat.ask("Run the linter")
    chat.prompt = ASK
    chat.write("USER_INPUT", content=ASK)
    assert REASON in json.dumps(chat.hook("PreInvocation", invocationNum=3))
    assert ("user", ASK) in chat.saved()


def test_a_question_about_trace_is_answered_once_per_message(chat):
    assert "STATUS]" in chat.ask("Is TRACE Memory on?")
    assert chat.hook("PreInvocation", invocationNum=1) == {}
    assert chat.hook("PreInvocation", invocationNum=0) == {}  # A background task woke the agent.
    assert "STATUS]" in chat.ask("Is TRACE Memory on?")


def test_a_subagents_conversation_is_left_alone(chat):
    chat.prompt = ASK
    assert chat.hook("PreInvocation", rootConversationId="parent") == {}
    assert chat.saved() == []


def test_a_secret_in_a_reply_is_removed(chat):
    chat.ask("What is the deploy token?")
    chat.write("PLANNER_RESPONSE", content="It is ghp_" + "z" * 36)
    chat.hook("Stop")
    assert "ghp_" not in chat.saved()[1][1] and "REDACTED" in chat.saved()[1][1]


def test_only_this_chats_own_log_is_read(chat, tmp_path):
    chat.ask("Which gate does the release use?")
    for path in (tmp_path / "transcript.jsonl",
                 tmp_path / "brain" / "c2" / ".system_generated" / "logs" / "transcript_full.jsonl"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"step_index":1,"type":"PLANNER_RESPONSE","status":"DONE","created_at":"x","content":"Not yours"}\n')
        chat.hook("Stop", transcriptPath=str(path))
    assert [role for role, _ in chat.saved()] == ["user"]


def test_without_a_log_the_message_is_still_saved_and_gets_its_memory_once(chat):
    chat.prompt = ASK
    assert REASON in json.dumps(chat.hook("PreInvocation", invocationNum=0, transcriptPath=None))
    assert chat.hook("PreInvocation", invocationNum=1, transcriptPath=None) == {}
    assert chat.hook("Stop", transcriptPath=None) == {}
    assert chat.saved() == [("user", ASK)]


def test_the_full_log_is_preferred_to_the_shortened_one(chat):
    chat.ask("Which gate does the release use?")
    chat.write("PLANNER_RESPONSE", content="The whole reply.")
    short = chat.log.with_name("transcript.jsonl")
    short.write_text(chat.log.read_text().replace("The whole reply.", "The wh"))
    chat.hook("Stop", transcriptPath=str(short))
    assert chat.saved()[-1] == ("assistant", "The whole reply.")
