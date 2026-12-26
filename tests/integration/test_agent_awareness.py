"""An agent must know whether TRACE is running, and a chat must stay in the project it started in."""

import json
import os
import subprocess
import sys

import pytest

from memory import dialogue, source_files
from memory.mcp_server import INSTRUCTIONS, server
from tests.integration.test_remediated_native import install, rows
from trace_memory import autonomous as auto, cli, enrollment as en, native

QUESTION = "did you use trace memory for this project?"
FACT = "We decided the invoice retry limit is 7 attempts."


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    # The automatic hook sets these for its own short-lived process. Here they must not reach later tests.
    for name in ("MODEL_ID", "CONTEXT_BUDGET", "RENDERER", "CONTEXT_DELIVERY_MODE", "CODE_MODEL_DIR", "SEMANTIC_MODEL_DIR"):
        monkeypatch.setenv(f"TRACE_{name}", "")
        monkeypatch.delenv(f"TRACE_{name}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setattr(en, "HOME", home)
    monkeypatch.setattr(en, "BASE", home / ".trace-memory")
    monkeypatch.setattr(en, "POLICY", home / ".trace-memory/automation.json")
    monkeypatch.setattr(source_files, "_auto_root", None)
    monkeypatch.setattr(source_files, "auto_exclusions", None)
    original = subprocess.Popen
    monkeypatch.setattr(auto.subprocess, "Popen", lambda args, **kwargs:  # Skip only the background indexer.
                        None if "trace_memory.autonomous" in args else original(args, **kwargs))
    return home


def folder(path, git=True):
    path.mkdir(parents=True, exist_ok=True)
    if git:
        subprocess.run(["git", "init", "-q", path], check=True)
    return path


def send(root, text, cwd=None, start=None, session="s", turn="1", event="UserPromptSubmit"):
    """Run the installed project hook the way Claude Code does."""
    payload = {"hook_event_name": event, "cwd": str(cwd or root), "session_id": session, "prompt": text, "prompt_id": turn}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "CLAUDE_PROJECT_DIR": str(start or root)}
    result = subprocess.run([sys.executable, "-m", "trace_memory.native", "hook", "claude", str(root), event],
                            input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", env=env,
                            timeout=20, check=True)
    return json.loads(result.stdout).get("hookSpecificOutput", {}).get("additionalContext", "")


def messages(root):
    return [text for _, role, text in rows(root) if role == "user"]


def automatic(home, *roots, excluded=()):
    en.BASE.mkdir(exist_ok=True)
    config = dict(hosts=["claude"], roots=[str(r) for r in roots], excluded=[str(p) for p in excluded],
                  semantic=False, python=sys.executable)
    en.install(config)
    return config


def ask(cwd, text, event="UserPromptSubmit", session="s", **extra):
    reply = auto.handle("claude", dict(cwd=str(cwd), session_id=session, hook_event_name=event, prompt=text, **extra))
    return reply.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_the_mcp_server_introduces_itself():
    assert server.instructions == INSTRUCTIONS
    assert "TRACE Memory" in INSTRUCTIONS and len(INSTRUCTIONS) < 1000  # Claude Code cuts at 4,096 characters.


@pytest.mark.parametrize("text,named", [
    (QUESTION, True), ("use trace-memory here", True), ("is trace-recall on?", True), ("read the stack trace", False),
    ("trace the logo from memory", False), ("retrace memory access", False)])
def test_only_the_product_name_counts(text, named):
    assert dialogue.names_trace(text) is named


def test_a_question_about_trace_gets_facts_and_other_requests_do_not(tmp_path, capsys):
    root = folder(tmp_path / "app")
    install(root, "claude", capsys)
    assert send(root, "Add a health check") == dialogue.INTRODUCTION
    assert send(root, "Add another health check", turn="1b") == ""
    told = send(root, QUESTION, turn="2")
    assert "TRACE Memory is active" in told and "has not needed to add" in told
    send(root, FACT, session="old", turn="3")
    assert "MEMORY - STATUS]" not in send(root, "What is the invoice retry limit?", session="new", turn="4")
    assert "has already added saved context" in send(root, QUESTION, session="new", turn="5")
    assert not any("MEMORY - STATUS" in text for text in messages(root))


def test_opencode_gets_the_status_when_a_chat_starts_with_the_question(tmp_path, capsys):
    root = folder(tmp_path / "app")
    install(root, "claude", capsys)
    send(root, FACT)
    for question, expected in ((QUESTION, True), ("Add a health check", False)):
        out = subprocess.run([sys.executable, "-m", "memory.message_context", "--db", str(root / ".agent-memory/memory.db"),
                              "--opencode-db", str(root / "none.db"), "--project-dir", str(root), "--query-stdin"],
                             input=question, capture_output=True, text=True, encoding="utf-8", timeout=20, check=True).stdout
        assert ("TRACE Memory is active" in out) is expected
        assert not out or out.startswith("[TRACE PROJECT MEMORY")  # The OpenCode plugin ignores anything else.


def test_a_paused_project_says_so_without_saving(tmp_path, capsys):
    root = folder(tmp_path / "app")
    install(root, "claude", capsys)
    native.service(root, "claude", "stop")
    assert "paused" in send(root, QUESTION) and send(root, "Add a health check") == ""
    assert messages(root) == []


@pytest.mark.parametrize("where", ["app/clone", "elsewhere"])
def test_a_chat_keeps_its_project_after_changing_folder(tmp_path, capsys, where):
    root, other = folder(tmp_path / "app"), folder(tmp_path / where)
    install(root, "claude", capsys)
    send(root, FACT, cwd=other, start=root)
    assert messages(root) == [FACT]
    # A chat that started in the other folder still belongs there.
    send(root, "Belongs elsewhere", cwd=other, start=other, turn="2")
    assert messages(root) == [FACT]


def test_an_automatic_chat_is_not_filed_under_another_project(isolated, monkeypatch):
    base = isolated / "projects"
    first, second, private = (folder(base / name) for name in ("first", "second", "private"))
    automatic(isolated, base, excluded=[private])
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(first))
    ask(second, FACT)
    assert not (second / ".agent-memory").exists()
    assert messages(first) == [FACT]
    ask(private, "Written inside an excluded folder")
    (second / ".trace-off").touch()
    ask(second, "Written inside a switched-off folder")
    assert messages(first) == [FACT] and not (private / ".agent-memory").exists()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(isolated))  # Started outside the approved folders.
    ask(first, "Moved into an approved project", session="t")
    assert messages(first)[-1] == "Moved into an approved project"


def test_unsafe_folders_from_the_host_are_not_trusted(isolated, monkeypatch):
    base = isolated / "projects"
    app = folder(base / "app")
    automatic(isolated, base)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(app))
    assert auto.session_folder(app.anchor, "claude") == str(app)  # Moving to the disk root keeps the chat's project.
    sideways = f"{app}/../private"
    assert auto.session_folder(sideways, "claude") == sideways and auto.scope(sideways, "claude") is None
    for start in (app.anchor, sideways, "app", ""):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", start)
        assert native.start_folder("claude") is None


def test_claude_desktop_scratch_sessions_never_share_memory(isolated):
    top = en.scratch_folder()
    one, two = (folder(top / "account" / "org" / name, git=False) for name in ("scratch-a", "scratch-b"))
    for root in (top, top / "account", top / "account" / "org"):
        automatic(isolated, root)
        assert [auto.scope(str(p), "claude")[0] for p in (one, two)] == [one, two]
        assert auto.scope(str(top / "account" / "org"), "claude") is None
    (one / "src").mkdir()
    assert auto.scope(str(one / "src"), "claude")[0] == one


@pytest.mark.parametrize("system,offered", [("posix", True), ("nt", False)])
def test_setup_recommends_auto_only_where_it_works_and_never_assumes_consent(isolated, monkeypatch, capsys, system, offered):
    asked = []
    monkeypatch.setattr(en, "os", type("System", (), {"name": system, "environ": os.environ}))
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "")
    with pytest.raises(ValueError, match="explicit consent"):  # Pressing Enter is not consent.
        en.configure(isolated)
    assert ("auto (recommended)" in asked[0]) is offered
    assert ("Recommended: auto" in capsys.readouterr().out) is offered
    assert not en.POLICY.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Automatic setup requires POSIX")
@pytest.mark.parametrize("answer", ["y", ""])
def test_setup_offers_scratch_sessions_and_defaults_to_no(isolated, monkeypatch, answer):
    root = folder(isolated / "projects")
    asked = []

    def reply(prompt):
        asked.append(prompt)
        return answer if "without a folder" in prompt else {"Choose auto": "auto", "Recommended": "n"}.get(
            next((k for k in ("Choose auto", "Recommended") if prompt.startswith(k)), ""), "")

    monkeypatch.setattr("builtins.input", reply)
    assert en.configure(root)["roots"] == [str(root)]
    assert not any("without a folder" in prompt for prompt in asked)
    en.scratch_folder().mkdir(parents=True)
    assert en.configure(root)["roots"] == [str(root)] + ([str(en.scratch_folder())] if answer else [])


def test_automatic_memory_announces_itself_and_explains_uncovered_folders(isolated):
    base = isolated / "projects"
    app, private, outside = folder(base / "app"), folder(base / "private"), folder(isolated / "outside")
    automatic(isolated, base, excluded=[private])
    settings = json.loads((isolated / ".claude/settings.json").read_text())
    assert len(settings["hooks"]["SessionStart"]) == 1
    for source in ("startup", "compact"):
        told = ask(app, "", event="SessionStart", source=source)
        assert "TRACE Memory is active" in told and dialogue.INTRODUCTION in told
    assert not (app / ".agent-memory").exists()  # Announcing it stores nothing.
    assert "TRACE Memory is active" in ask(app, QUESTION)
    assert "outside the folders the user approved" in ask(outside, QUESTION)
    assert "turned it off" in ask(private, QUESTION)
    for quiet in (outside, private):
        assert ask(quiet, "Add a health check") == "" and ask(quiet, "", event="SessionStart") == ""
        assert not (quiet / ".agent-memory").exists()
    en.revoke()
    assert "hooks" not in json.loads((isolated / ".claude/settings.json").read_text())


def test_automatic_codex_chats_learn_about_trace_with_the_first_message(isolated):
    app = folder(isolated / "projects" / "app")
    en.BASE.mkdir(exist_ok=True)
    en.install(dict(hosts=["codex"], roots=[str(app.parent)], excluded=[], semantic=False, python=sys.executable))

    def told(number):
        reply = auto.handle("codex", dict(cwd=str(app), session_id="s", hook_event_name="UserPromptSubmit",
                                          prompt="hello", turn_id=number))
        return reply.get("hookSpecificOutput", {}).get("additionalContext", "")

    assert told("1") == dialogue.INTRODUCTION and told("2") == ""


def doctor(root, capsys):
    capsys.readouterr()
    code = cli.main(["doctor", "--project", str(root), "--agent", "claude"])
    return code, json.loads(capsys.readouterr().out)


def test_doctor_reports_coverage_and_broken_hooks(isolated, capsys):
    base = isolated / "projects"
    app, outside = folder(base / "app"), folder(isolated / "outside")
    code, report = doctor(app, capsys)
    assert code == 0 and report["automatic_claude"]["status"] == "off" and "choose auto" in report["automatic_claude"]["detail"]
    automatic(isolated, base)
    assert doctor(app, capsys)[1]["automatic_claude"] == {"status": "covers-this-folder", "workspace": str(app)}
    assert doctor(outside, capsys)[1]["automatic_claude"]["status"] == "not-covered"
    path = isolated / ".claude/settings.json"
    settings = json.loads(path.read_text())
    del settings["hooks"]["Stop"]
    path.write_text(json.dumps(settings))
    code, report = doctor(app, capsys)
    assert code == 1 and report["automatic_claude"]["missing"] == ["Stop"]


def test_doctor_sees_hooks_turned_off_in_claude_code(isolated, capsys):
    root = folder(isolated / "app")
    install(root, "claude", capsys)
    assert doctor(root, capsys)[1]["claude"]["status"] == "configured"
    path = isolated / ".claude/settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text('{"disableAllHooks": true}')
    code, report = doctor(root, capsys)
    assert code == 1 and report["claude"]["status"] == "hooks-disabled" and "disableAllHooks" in report["claude"]["detail"]
    (root / ".claude/settings.json").write_text('{"disableAllHooks": false}')  # The project overrides the user.
    assert doctor(root, capsys)[1]["claude"]["status"] == "configured"


def test_doctor_explains_a_worktree_without_its_own_setup(isolated, capsys):
    root = folder(isolated / "app")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", str(isolated / "wt"), "-b", "other"], check=True)
    install(root, "claude", capsys)
    assert "linked worktree" in doctor(isolated / "wt", capsys)[1]["claude"]["detail"]


def test_automatic_memory_leaves_a_chat_from_a_configured_project_alone(isolated, monkeypatch, capsys):
    base = isolated / "projects"
    configured, other = folder(base / "configured"), folder(base / "other")
    install(configured, "claude", capsys)
    automatic(isolated, base)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(configured))
    assert ask(other, FACT) == ""
    assert not (other / ".agent-memory").exists()  # The project's own hook saves it.
