"""Decisions are saved without asking, with evidence, and the user reviews them before they pile up."""

import json
import os
import subprocess
import sys
from contextlib import closing

import pytest

from memory import decisions, dialogue, engineering_brief, episodic, mcp_server, session_context, store, suggestions, task_library
from trace_memory import cli, native, project

CHOICE = "Let's use Postgres for the job queue."
CHOICES = [CHOICE, "Never log the customer email address.", "Don't retry POST requests to the billing service.",
           "Always store amounts in integer cents.", "Let's use tabs in every Makefile.",
           "Never deploy the website on a Friday."]


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    git(tmp_path, "init", "-q")
    (tmp_path / "queue_store.py").write_text("def connect():\n    return 1\n\n\ndef untouched():\n    return 2\n")
    (tmp_path / "old.py").write_text("x = 1\n")
    git(tmp_path, "add", ".")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-09-13T12:26:40Z")
    git(tmp_path, "commit", "-qm", "start")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    for name in ("queue_store.py", "old.py"):  # Written long before the conversation.
        os.utime(tmp_path / name, (1_600_000_000, 1_600_000_000))
    project.init_project(tmp_path)
    return tmp_path


def hook(root, event, text, session="s", turn="1"):
    key = "prompt" if event == "UserPromptSubmit" else "last_assistant_message"
    reply = native.dispatch("claude", event, root, {"hook_event_name": event, "cwd": str(root), "session_id": session,
                                                    "prompt_id": turn, key: text})
    return reply.get("hookSpecificOutput", {}).get("additionalContext", "")


def turn(root, ask, reply="Done.", *, change=None, session="s", number="1"):
    told = hook(root, "UserPromptSubmit", ask, session, number)
    if change:
        change()
    hook(root, "Stop", reply, session, number)
    return told


def edit(root, value=3):
    (root / "queue_store.py").write_text(f"def connect():\n    return {value}\n\n\ndef untouched():\n    return 2\n")


def waiting(root):
    with closing(store.connect(project.db_path(root))) as conn:
        return decisions.waiting(conn)


def test_a_decision_is_saved_with_its_message_files_and_definitions(root):
    turn(root, CHOICE, change=lambda: edit(root))
    event, = waiting(root)
    assert event.payload["message"] == CHOICE and event.payload["status"] == "observed"
    assert event.payload["changed"] == {"files": ["queue_store.py"], "definitions": ["connect"]}
    with closing(store.connect(project.db_path(root))) as conn:
        linked = conn.execute("SELECT m.content FROM event_evidence e JOIN transcript_messages m ON m.id = e.transcript_id").fetchall()
    assert [row[0] for row in linked] == [CHOICE]


def test_a_commit_made_in_the_turn_is_linked(root):
    def commit():
        edit(root)
        git(root, "commit", "-qam", "Use Postgres")

    turn(root, CHOICE, change=commit)
    event, = waiting(root)
    head = task_library.local_git(root, "rev-parse", "HEAD").decode().strip()
    assert event.payload["changed"]["commits"][0] == head and "connect" in event.payload["changed"]["definitions"]
    assert {"type": "git", "commit": head, "path": "queue_store.py"} in event.evidence


def test_a_new_file_counts_and_private_folders_do_not(root):
    def change():
        (root / "jobs.py").write_text("class Jobs:\n    pass\n")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "x.js").write_text("1")

    turn(root, CHOICE, change=change)
    assert waiting(root)[0].payload["changed"] == {"files": ["jobs.py"], "definitions": ["Jobs"]}


def test_a_decision_is_not_repeated_to_its_own_chat_or_sent_twice_to_another(root):
    turn(root, f"{CHOICE} Then commit")
    assert CHOICE not in turn(root, "Which database runs the job queue?", number="2")
    assert "has not needed to add" in turn(root, "Is trace memory on?", number="3")
    assert turn(root, "Which database runs the job queue?", session="new").count(CHOICE) == 1


def test_a_project_without_a_commit_still_gets_evidence(tmp_path):
    git(tmp_path, "init", "-q")
    project.init_project(tmp_path)
    turn(tmp_path, CHOICE, change=lambda: edit(tmp_path))
    assert waiting(tmp_path)[0].payload["changed"] == {"files": ["queue_store.py"], "definitions": ["connect", "untouched"]}


def test_an_agents_own_decision_needs_a_real_change(root):
    said = "We decided to store amounts in integer cents."
    turn(root, "What do you think about the amounts?", said)
    assert waiting(root) == []
    turn(root, "Then build it", said, change=lambda: edit(root), number="2")
    assert [(e.payload["said_by"], e.payload["message"]) for e in waiting(root)] == [("assistant", said)]


def test_what_an_agent_merely_said_is_not_a_constraint_until_confirmed(root):
    said = "We decided to store amounts in integer cents."
    turn(root, "Build the ledger", said, change=lambda: edit(root))
    number = waiting(root)[0].id
    assert f"decision #{number}" not in recall(root, "store amounts in integer cents")
    with closing(store.connect(project.db_path(root))) as conn:
        kept = decisions.review(conn, root, [number], reply="yes")[0]["id"]
    assert f"[decision #{kept}] {said}" in recall(root, "store amounts in integer cents")


def test_ordinary_talk_older_chats_and_private_tasks_are_not_saved(root, monkeypatch):
    turn(root, "Run the billing tests again", change=lambda: edit(root))
    assert waiting(root) == []
    with monkeypatch.context() as off:
        off.setenv("TRACE_AUTO_DECISIONS", "0")
        turn(root, CHOICE, session="old")
    turn(root, "Now tidy the readme", session="old", number="2")
    assert waiting(root) == []
    hook(root, "UserPromptSubmit", "Start private work", "private")
    with closing(store.connect(project.db_path(root))) as conn:
        task = task_library.create_task(conn, "Private")["id"]
        task_library.bind_session(conn, task, "claude:private")
    turn(root, CHOICE, session="private", number="2")
    assert waiting(root) == []


@pytest.mark.parametrize(("tasks", "allowed"), [(0, 5), (1, 5), (2, 4), (3, 3), (4, 2), (5, 1), (50, 1)])
def test_more_finished_tasks_bring_the_review_forward(tasks, allowed):
    assert decisions.review_after(tasks) == allowed


def test_the_agent_is_told_to_ask_once_five_wait_and_no_sixth_is_saved(root):
    for number, choice in enumerate(CHOICES):
        told = turn(root, choice, number=str(number))
        assert ("DECISION REVIEW" in told) is (number == 5)
    assert len(waiting(root)) == 5 and CHOICES[4] in told
    assert CHOICES[5] not in told[told.index("DECISION REVIEW"):]
    assert "review_decisions" in told and "Never answer for them" in told
    assert "DECISION REVIEW" not in turn(root, "Tidy the readme", number="7")  # Once per chat,
    assert "DECISION REVIEW" in turn(root, "Tidy the readme", session="new")  # but a new chat hears it too.


def test_three_finished_tasks_call_for_a_review_of_three(root):
    for number in range(3):
        assert "DECISION REVIEW" not in turn(root, CHOICES[number], number=str(number), change=lambda n=number: edit(root, 10 + n))
    assert "3 decisions" in hook(root, "UserPromptSubmit", "What next?", turn="9")


def recall(root, query):
    with closing(store.connect(project.db_path(root))) as conn:
        return engineering_brief.build_brief(conn, query=query, project_root=root).text


def test_a_review_keeps_rewords_and_drops(root):
    for number in range(3):
        turn(root, CHOICES[number], number=str(number))
    keep, reword, drop = [event.id for event in waiting(root)]
    assert "[unconfirmed decision #" in recall(root, CHOICES[2])
    with closing(store.connect(project.db_path(root))) as conn:
        done = decisions.review(conn, root, [keep], [drop], {reword: "Customer emails stay out of the logs."}, reply="keep 1, drop 3")
        assert [row["result"] for row in done] == ["confirmed", "confirmed", "dropped"]
        assert decisions.waiting(conn) == [] and suggestions.pending(conn) == []
        active = {e.payload["message"]: e.payload for e in episodic.search_events(conn, type="decision", active_only=True)}
        assert set(active) == {CHOICE, "Customer emails stay out of the logs."}
        assert {p["status"] for p in active.values()} == {"observed"}  # An agent's report of a yes is not proof of one.
        assert active[CHOICE]["user_reply"] == "keep 1, drop 3"
        assert conn.execute("SELECT count(*) FROM events WHERE id = ?", (drop,)).fetchone()[0] == 1  # Nothing is deleted.
        found = session_context.search_context(conn, "retry POST requests to the billing service")
    assert not any(row["kind"] == "event" for row in found)
    assert f"decision #{done[0]['id']}] {CHOICE}" in recall(root, CHOICE) and "unconfirmed" not in recall(root, CHOICE)
    turn(root, CHOICES[2], session="later")
    assert waiting(root) == []  # The user already said no.


@pytest.mark.parametrize("answer", [
    {}, {"keep": [99]}, {"keep": [1], "drop": [1]}, {"reword": {1: " "}}, {"keep": [1], "drop": [99]}])
def test_an_unclear_review_changes_nothing(root, answer):
    turn(root, CHOICE)
    with closing(store.connect(project.db_path(root))) as conn:
        with pytest.raises(ValueError):
            decisions.review(conn, root, **answer)
        assert len(decisions.waiting(conn)) == 1 and conn.execute("SELECT count(*) FROM events").fetchone()[0] == 1


@pytest.fixture
def tools(root, monkeypatch):
    for name, value in (("_DB_PATH", project.db_path(root)), ("_ROOT_PATH", root), ("_REPO_PATH", root),
                        ("_INTEGRATION_MARKER", None), ("_CHECK_INTEGRATION", None)):
        monkeypatch.setattr(mcp_server, name, value)
    return mcp_server


def test_the_agents_tool_adds_evidence_and_stops_at_five(root, tools):
    hook(root, "UserPromptSubmit", "Make the queue faster")
    edit(root)
    first = tools.record_event(type="decision", message="The queue reads in batches because single reads were slow.",
                               payload={"review": "confirmed"})
    event, = waiting(root)
    assert event.id == first["id"] and event.payload["changed"]["definitions"] == ["connect"]
    assert [link["type"] for link in event.evidence] == ["transcript"]
    results = [tools.record_event(type="decision", message=choice) for choice in CHOICES[:4]]
    assert ["review_due" in result for result in results] == [False, False, False, True]
    with pytest.raises(Exception, match="already wait for the user's review"):
        tools.record_event(type="decision", message=CHOICES[5])
    tools.record_event(type="observation", message="The queue holds 40 rows.")  # Only decisions are limited.
    ids = [event.id for event in waiting(root)]
    assert len(ids) == 5
    tools.review_decisions(user_reply="keep all but the last", keep=ids[:4], drop=ids[4:])
    assert "review_due" not in tools.record_event(type="decision", message=CHOICES[5])


def test_a_change_is_not_credited_when_two_chats_could_have_made_it(root, tools):
    hook(root, "UserPromptSubmit", "Make the queue faster", "one")
    hook(root, "UserPromptSubmit", "Rename the invoice page", "two")
    edit(root)
    tools.record_event(type="decision", message="Icons come from one sprite sheet.")
    assert "changed" not in waiting(root)[0].payload and not waiting(root)[0].evidence


def test_the_command_reviews_saved_decisions(root, capsys):
    for number in range(3):
        turn(root, CHOICES[number], number=str(number))
    first, second, third = [str(event.id) for event in waiting(root)]
    run = lambda *args: cli.main(["decisions", *args, "--project", str(root)])  # noqa: E731
    capsys.readouterr()
    assert run() == 0 and "unconfirmed" in capsys.readouterr().out
    assert run("accept", first) == run("accept", second, "--reply", "yes") == run("reject", third) == 0
    assert run("accept", first) == cli.EXIT_USAGE and waiting(root) == []
    with closing(store.connect(project.db_path(root))) as conn:
        kept = {e.payload["message"]: e.payload["status"] for e in episodic.search_events(conn, type="decision", active_only=True)}
    assert kept == {CHOICE: "verified", CHOICES[1]: "observed"}


def opencode(root, session, query, *extra):
    out = subprocess.run([sys.executable, "-m", "memory.message_context", "--db", str(project.db_path(root)), "--opencode-db",
                          str(root / "none.db"), "--project-dir", str(root), "--session-id", session, "--query-stdin", *extra],
                         input=query, capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    return out.stdout


def test_opencode_learns_about_trace_and_saves_its_earlier_chats(root):
    from memory import transcript

    # OpenCode drops added text between requests, so a second reading must not come back without it.
    assert dialogue.INTRODUCTION in opencode(root, "ses_1", "hello") == opencode(root, "ses_1", "hello")
    with closing(store.connect(project.db_path(root))) as conn:
        for choice in CHOICES[:5]:
            transcript.record_message(conn, session_id="ses_1", role="user", content=choice)
            transcript.record_message(conn, session_id="ses_1", role="assistant", content="Done.")
    told = opencode(root, "ses_2", "hello")
    assert told.startswith("[TRACE PROJECT MEMORY") and "DECISION REVIEW] 5 decisions" in told
    assert len(waiting(root)) == 5


def test_the_introduction_returns_after_the_host_shortens_the_chat(root, tmp_path):
    log = tmp_path / "s.jsonl"
    log.write_text("{}\n")

    def ask(number):
        payload = {"hook_event_name": "UserPromptSubmit", "cwd": str(root), "session_id": "s", "prompt_id": number,
                   "prompt": "Tidy the readme", "transcript_path": str(log)}
        return json.dumps(native.dispatch("claude", "UserPromptSubmit", root, payload))

    assert "INTRODUCTION]" in ask("1") and "INTRODUCTION]" not in ask("2")
    with log.open("a") as file:
        file.write('{"type":"system","subtype":"compact_boundary"}\n')
    assert "INTRODUCTION]" in ask("3")


FOUR = "\n\n".join(f"{q}\n1. {a}\n2. {b}" for q, a, b in (
    ("Which database?", "SQLite", "Postgres"), ("Which login method?", "Sessions", "JWT"),
    ("Which host?", "AWS", "Fly.io"), ("Which cache?", "Redis", "No cache")))


def texts(root):
    return [event.payload["message"] for event in waiting(root)]


def test_the_same_short_answer_is_saved_as_four_different_choices(root):
    turn(root, "Plan the service", FOUR)
    assert "ANSWER]" not in turn(root, "option 2, option 2, option 2, option 1", number="2", change=lambda: edit(root))
    assert texts(root) == ["Which database? → Postgres", "Which login method? → JWT", "Which host? → Fly.io", "Which cache? → Redis"]
    login = waiting(root)[1]
    assert (login.payload["choice"], login.payload["not_chosen"]) == ("JWT", ["Sessions"])
    assert login.payload["changed"]["files"] == ["queue_store.py"]
    with closing(store.connect(project.db_path(root))) as conn:  # Both the question and the answer are the evidence.
        said = [conn.execute("SELECT content FROM transcript_messages WHERE id = ?", (link["message_id"],)).fetchone()[0]
                for link in login.evidence if link["type"] == "transcript"]
    assert said == [FOUR, "option 2, option 2, option 2, option 1"]


def test_what_happened_next_tells_which_questions_a_short_answer_meant(root):
    turn(root, "Plan the service", FOUR)
    asked = turn(root, "option 2, option 2, option 2", "I set up Postgres, JWT and Fly.io. Which cache do you want?", number="2")
    assert "It could be any of these:" in asked and "- Which cache? → No cache" in asked
    assert texts(root) == ["Which database? → Postgres", "Which login method? → JWT", "Which host? → Fly.io"]


def test_an_answer_can_belong_to_an_earlier_message(root):
    turn(root, "Database?", "Which database?\n1. SQLite\n2. Postgres")
    turn(root, "Is the build green?", "Yes, every test passes.", number="2")
    turn(root, "then use option 2", "Moved to Postgres.", number="3")
    assert texts(root) == ["Which database? → Postgres"]


def test_a_choice_the_agent_recorded_itself_is_not_saved_twice(root, tools):
    turn(root, "Database?", "Which database?\n1. SQLite\n2. Postgres")
    turn(root, "option 2", "Moved to Postgres.", number="2",
         change=lambda: tools.record_event(type="decision", message="Jobs are stored in Postgres."))
    assert len(waiting(root)) == 1


def test_permission_to_do_a_step_takes_no_place_in_the_review(root):
    turn(root, "Finish it", "All tests pass. Should I push the branch and merge it?")
    turn(root, "Merge it", "Merged.", number="2")
    assert waiting(root) == []


@pytest.mark.parametrize("reply", ["Let's use option 2", "option 2, option 2, option 2"])
def test_an_unclear_answer_is_left_to_the_agent_that_asked(root, reply):
    turn(root, "Plan the service", FOUR)
    told = turn(root, reply, number="2")
    assert "ANSWER]" in told and "record_event" in told and "ask the user before you act" in told
    assert waiting(root) == [] and "ANSWER]" not in turn(root, "Tidy the readme", number="3")


def test_the_same_reply_in_another_chat_means_another_thing(root):
    turn(root, "Database?", "Which database?\n1. SQLite\n2. Postgres", session="one")
    turn(root, "Host?", "Which host?\n1. AWS\n2. Fly.io", session="two")
    turn(root, "option 2", session="one", number="2")
    turn(root, "option 2", session="two", number="2")
    assert texts(root) == ["Which database? → Postgres", "Which host? → Fly.io"]


def test_a_changed_answer_replaces_the_old_one_and_a_rule_beside_it_is_kept(root):
    ask = "Which database?\n1. SQLite\n2. Postgres"
    turn(root, "Database?", ask)
    turn(root, "Option 2. Never log the customer email address.", ask, number="2")
    assert len(texts(root)) == 1 and "→ Postgres" in texts(root)[0] and "Never log the customer email" in texts(root)[0]
    turn(root, "1", number="3")
    assert texts(root) == ["Which database? → SQLite"]


def test_four_answers_with_little_room_are_finished_after_the_review(root):
    for number in range(3):
        turn(root, CHOICES[number], number=str(number))
    turn(root, "Plan the service", FOUR, number="7")
    turn(root, "2 2 2 1", number="8")
    assert len(waiting(root)) == 5
    with closing(store.connect(project.db_path(root))) as conn:
        decisions.review(conn, root, [event.id for event in waiting(root)], reply="keep all")
    turn(root, "Tidy the readme", number="9")
    assert texts(root) == ["Which host? → Fly.io", "Which cache? → Redis"]


def test_answers_in_claude_codes_question_window_are_saved(root, tmp_path):
    log = tmp_path / "s.jsonl"
    log.write_text("{}\n")
    common = {"cwd": str(root), "session_id": "s", "prompt_id": "1", "transcript_path": str(log)}
    native.dispatch("claude", "UserPromptSubmit", root, {**common, "hook_event_name": "UserPromptSubmit", "prompt": "Plan it"})
    asked = [{"question": "Which database?", "options": [{"label": "SQLite"}, {"label": "Postgres"}]},
             {"question": "Shall I run the tests?", "options": [{"label": "Yes"}, {"label": "No"}]}]
    row = {"type": "user", "uuid": "u1", "timestamp": "2030-01-01T00:00:00Z", "isSidechain": False,
           "toolUseResult": {"questions": asked, "answers": {"Which database?": "Postgres", "Shall I run the tests?": "Yes"}}}
    with log.open("a") as file:
        file.write(json.dumps(row) + "\n" + json.dumps({**row, "uuid": "u2", "isSidechain": True}) + "\n")
    native.dispatch("claude", "Stop", root, {**common, "hook_event_name": "Stop", "last_assistant_message": "Done."})
    assert texts(root) == ["Which database? → Postgres"]  # Permission to run the tests is not a design decision.


def test_the_agent_must_write_out_what_was_chosen(root, tools):
    with pytest.raises(Exception, match="write out what was chosen"):
        tools.record_event(type="decision", message="The user picked option 2")
    tools.record_event(type="decision", message="Which database? Postgres (option 2), because many workers write at the same time.")


def test_nothing_is_saved_when_automatic_decisions_are_off(root, monkeypatch):
    monkeypatch.setenv("TRACE_AUTO_DECISIONS", "0")
    turn(root, CHOICE, change=lambda: edit(root))
    assert waiting(root) == []
    with closing(store.connect(project.db_path(root))) as conn:
        assert [row["text"] for row in suggestions.pending(conn)] == [CHOICE]
