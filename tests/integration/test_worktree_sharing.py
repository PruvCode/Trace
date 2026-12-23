"""Agents in different Git worktrees share conversations only after the main checkout opts in."""
import io
import json
import subprocess
from contextlib import closing

import pytest

from memory import dialogue, message_context, semantic, store, task_library, worktrees
from trace_memory import integrations, native, project
from trace_memory.cli import main as cli

QUESTION = "Which queue did we pick for background jobs?"


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACE_CONTEXT_DELIVERY_MODE", raising=False)  # Other tests can leave it set.
    tmp_path = tmp_path.resolve()
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q")
    (main / "app.py").write_text("def main():\n    return 1\n")
    git(main, "add", "app.py")
    git(main, "commit", "-qm", "start")
    for name in ("one", "two"):
        git(main, "worktree", "add", "-q", str(tmp_path / name), "-b", name)
    for name in ("main", "one", "two"):
        project.init_project(tmp_path / name)
    return tmp_path


def say(root, session, prompt, reply=None, host="claude"):
    """One turn through the real hook entry point. Returns what the agent would be told."""
    payload = dict(session_id=session, cwd=str(root), prompt=prompt, last_assistant_message=reply)
    key = "turn_id" if host == "codex" else "prompt_id"
    payload[key] = prompt[:20].encode().hex()
    told = native.dispatch(host, "UserPromptSubmit", root, {**payload, "hook_event_name": "UserPromptSubmit"})
    if reply:
        native.dispatch(host, "Stop", root, {**payload, "hook_event_name": "Stop"})
    return json.dumps(told)


def decide(root, session="a", host="claude"):
    say(root, session, "Pick a queue for background jobs.", "We picked Redis streams for background jobs.", host)


def messages(root):
    with closing(store.connect(project.db_path(root))) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT session_id, content FROM transcript_messages WHERE role <> 'system' ORDER BY id")]


def test_worktrees_stay_separate_until_sharing_is_on(repo):
    decide(repo / "one")
    assert "Redis" not in say(repo / "two", "b", QUESTION)
    assert not messages(repo / "main")


def test_every_checkout_recalls_what_another_agent_decided(repo):
    assert cli(["worktrees", "on", "--project", str(repo / "two")]) == 0  # Any worktree can switch it on.
    decide(repo / "one")
    told = say(repo / "two", "b", QUESTION, host="codex")
    assert "Redis" in told and r'\"worktree\":\"one\"' in told
    assert "Redis" in say(repo / "main", "c", QUESTION)
    assert len(messages(repo / "main")) == 4  # Repeated sharing adds nothing twice.
    assert len(messages(repo / "two")) == 1  # Nothing is copied into the other worktrees.


def test_shared_memory_outlives_a_removed_worktree(repo):
    worktrees.set_sharing(repo / "main", True)
    decide(repo / "one")
    git(repo / "main", "worktree", "remove", "--force", str(repo / "one"))
    assert "Redis" in say(repo / "two", "b", QUESTION)


def test_task_sessions_stay_private(repo):
    worktrees.set_sharing(repo / "main", True)
    decide(repo / "one")
    decide(repo / "main", "m")
    with closing(store.connect(project.db_path(repo / "one"))) as conn, conn:
        task = task_library.create_task(conn, "Secret work")["id"]
        task_library.bind_session(conn, task, "claude:a")
    assert "Redis" not in say(repo / "one", "a", "Which queue did the main checkout pick for background jobs?")
    say(repo / "one", "a", "Private follow-up.", "Private answer.")
    assert {session for session, _ in messages(repo / "main")} == {"claude:m"}


def test_secrets_are_removed_from_shared_copies(repo):
    worktrees.set_sharing(repo / "main", True)
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    say(repo / "one", "a", "Remember the key.", f"The key is {secret}.")
    assert len(messages(repo / "main")) == 2 and secret not in str(messages(repo / "main"))


def test_pausing_or_switching_off_stops_sharing(repo):
    worktrees.set_sharing(repo / "main", True)
    pause = native._pause_path(repo / "main", "claude")
    pause.parent.mkdir(exist_ok=True)
    pause.write_text("paused")
    decide(repo / "one")
    assert not messages(repo / "main")
    pause.unlink()
    assert cli(["worktrees", "off", "--project", str(repo / "main")]) == 0
    decide(repo / "one", "b")
    assert not messages(repo / "main")


def test_resets_delete_shared_copies_and_never_recreate_memory(repo):
    worktrees.set_sharing(repo / "main", True)
    decide(repo / "one")
    decide(repo / "two", "b")
    decide(repo / "main", "m")
    project.reset_project(repo / "one")
    assert {session for session, _ in messages(repo / "main")} == {"claude:b", "claude:m"}
    project.reset_project(repo / "main")
    decide(repo / "two", "c")
    assert not project.db_path(repo / "main").exists()


def test_a_folder_that_only_claims_to_be_a_worktree_gets_nothing(repo):
    worktrees.set_sharing(repo / "main", True)
    decide(repo / "main")
    fake = repo / "fake"
    fake.mkdir()
    (fake / ".git").write_text((repo / "one" / ".git").read_text())
    project.init_project(fake)
    assert worktrees.shared_db(fake) is None
    assert "Redis" not in say(fake, "x", QUESTION)


def test_open_ended_follow_ups_prefer_this_worktree(repo):
    worktrees.set_sharing(repo / "main", True)
    say(repo / "one", "a", "Rename the login page.", "Renamed the login page.")
    say(repo / "two", "b", "Tune the search index.", "Tuned the search index.")
    told = dialogue.recall(project.db_path(repo / "one"), "claude:new", "continue")
    assert "login page" in told and "search index" not in told


def test_opencode_shares_and_recalls(repo):
    from memory import opencode_service

    worktrees.set_sharing(repo / "main", True)
    dialogue.capture(project.db_path(repo / "one"), "opencode", "ses_a", "user", "Pick a queue for background jobs.", "1")
    dialogue.capture(project.db_path(repo / "one"), "opencode", "ses_a", "assistant",
                     "We picked Redis streams for background jobs.", "1")
    assert opencode_service.get_service(repo / "one")._share() == project.db_path(repo / "main")
    result = message_context.get_message_start_context(
        project.db_path(repo / "two"), opencode_db_path=repo / "none.db", project_dir=repo / "two",
        session_id="ses_b", query=QUESTION)
    assert "Redis" in result["text"]


def test_new_messages_are_embedded_where_they_are_recalled(repo, monkeypatch):
    started = []
    monkeypatch.setattr(semantic, "index_conversations_later", started.append)
    decide(repo / "one")
    worktrees.set_sharing(repo / "main", True)
    decide(repo / "one", "b")
    assert started == [project.db_path(repo / "one"), project.db_path(repo / "main")]


def test_automatic_setup_keeps_branches_separate(repo):
    (repo / "main" / ".agent-memory" / "initial-scope").write_text("key")
    with pytest.raises(project.TraceUserError, match="automatic setup"):
        worktrees.set_sharing(repo / "main", True)


def test_codex_hooks_of_the_main_checkout_serve_an_enrolled_worktree(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    main, tree, plain = tmp_path / "main", tmp_path / "tree", tmp_path / "plain"
    main.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=main, check=True)
    subprocess.run([*git, "commit", "-qm", "x", "--allow-empty"], cwd=main, check=True)
    for path in (tree, plain):
        subprocess.run([*git, "worktree", "add", "-q", "-b", path.name, str(path)], cwd=main, check=True)
    for path in (main, tree):
        project.init_project(path)
        receipt = integrations.receipt_path(path, "codex")
        receipt.parent.mkdir(exist_ok=True)
        receipt.write_text(json.dumps({"host": "codex", "project": str(path), "phase": "installed"}))
    project.init_project(plain)

    def prompt(cwd, text):
        raw = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s", "turn_id": text[:9],
                          "cwd": str(cwd), "prompt": text}).encode()
        stdin = type("In", (), {"buffer": io.BytesIO(raw)})()
        monkeypatch.setattr("sys.stdin", stdin)
        native._hook("codex", main, "UserPromptSubmit")

    def saved(path):
        with store.connect(project.db_path(path)) as conn:
            return [row[0] for row in conn.execute("SELECT content FROM transcript_messages WHERE role = 'user'")]

    prompt(tree, "Work in the tree.")
    prompt(plain, "Nobody enrolled this worktree.")
    prompt(main, "Work in main.")
    native.service(main, "codex", "stop")
    prompt(tree, "Main is paused.")
    native.service(tree, "codex", "stop")
    prompt(tree, "The tree is paused.")
    assert saved(tree) == ["Work in the tree.", "Main is paused."]
    assert saved(main) == ["Work in main."] and saved(plain) == []
