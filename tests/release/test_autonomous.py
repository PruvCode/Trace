import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from memory import source_files
from trace_memory import autonomous as auto, enrollment as en


@pytest.fixture
def setup(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    base = home / ".trace-memory"
    base.mkdir()
    root = home / "projects"
    root.mkdir()
    monkeypatch.setattr(en, "HOME", home)
    monkeypatch.setattr(en, "BASE", base)
    monkeypatch.setattr(en, "POLICY", base / "automation.json")
    monkeypatch.setattr(source_files, "_auto_root", None)
    monkeypatch.setattr(source_files, "auto_exclusions", None)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    config = dict(
        hosts=["codex", "claude"],
        roots=[str(root)],
        excluded=[str(root / "private")],
        semantic=False,
        python=sys.executable,
    )
    en.POLICY.write_text(json.dumps(config))
    return root, config


def test_policy_and_boundaries(setup):
    root, cfg = setup
    for name in ("a/sub", "private", "b", "a/nested/.git", "a/.git"):
        (root / name).mkdir(parents=True, exist_ok=True)
    for p in [root / "a", root / "a/nested"]:
        subprocess.run(["git", "init", "-q", p], check=True)
    assert auto.scope(str(root / "a/sub"), "codex")[0] == root / "a"
    assert auto.scope(str(root / "a/nested"), "codex")[0] == root / "a/nested"
    for p in [root, root.parent, root / "private"]:
        assert auto.scope(str(p), "claude") is None
    assert auto.scope(str(root / "b"), "other") is None
    (root / "b/.trace-off").touch()
    assert auto.scope(str(root / "b"), "claude") is None
    en.POLICY.unlink()
    assert auto.scope(str(root / "a"), "codex") is None


def test_rename_copy_recreation_and_branch(setup):
    root, _ = setup
    p = root / "project"
    p.mkdir()
    subprocess.run(["git", "init", "-q", p], check=True)
    key = auto.identity(p)
    db = auto.database(p, key)
    assert db.is_file()
    new = p.rename(root / "new")
    assert auto.identity(new) == key
    shutil.copytree(new, p)
    assert auto.identity(p) != key
    assert auto.database(p, auto.identity(p)).name != db.name
    subprocess.run(["git", "switch", "-q", "-c", "another"], cwd=new, check=True)
    assert auto.identity(new) != key


def test_global_config_preserves_other_hooks(setup):
    root, cfg = setup
    path = root.parent / ".claude/settings.json"
    path.parent.mkdir()
    other = {"hooks": [{"type": "command", "command": "echo hello"}]}
    path.write_text(json.dumps({"hooks": {"Stop": [other]}, "theme": "dark"}))
    en.install(cfg)
    en.install(cfg)
    data = json.loads(path.read_text())
    assert data["theme"] == "dark"
    assert data["hooks"]["Stop"][0] == other
    assert len(data["hooks"]["Stop"]) == 2


def test_turning_automatic_memory_off_removes_only_its_own_hooks(setup, monkeypatch):
    root, cfg = setup
    path = root.parent / ".claude/settings.json"
    path.parent.mkdir()
    before = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo hello"}]}]}, "theme": "dark"}
    path.write_text(json.dumps(before))
    en.install(cfg)
    assert json.loads(path.read_text()) != before
    monkeypatch.setattr("builtins.input", lambda _prompt: "off")
    assert en.configure(root) == {"off": True}
    assert json.loads(path.read_text()) == before
    assert not en.POLICY.exists()
    en.install(cfg)
    repo = root / "plain"
    repo.mkdir()
    auto.handle("claude", dict(cwd=str(repo), session_id="s", hook_event_name="UserPromptSubmit",
                               prompt="Disable TRACE automatic memory"))
    assert json.loads(path.read_text()) == before


@pytest.mark.skipif(sys.platform == "win32", reason="Automatic worker requires POSIX")
def test_incremental_worker_and_recovery(setup, monkeypatch):
    root, cfg = setup
    p = root / "plain"
    p.mkdir()
    key = auto.identity(p)
    db = auto.database(p, key)
    if hasattr(auto.os, "nice"):
        monkeypatch.setattr(auto.os, "nice", lambda _: None)
    f = p / "one.py"
    f.write_text("def first(): pass")
    for name in ("vendor", "secret", "nested"):
        folder = p / name
        folder.mkdir()
        (folder / "x.py").write_text("def hidden(): pass")
    (p / "nested/.git").mkdir()
    cfg["excluded"].append(str(p / "secret"))
    (p / "private.py").write_text("def private(): pass")
    cfg["excluded"].append(str(p / "private.py"))
    state = db.with_suffix(".index.json")
    for expected in [["one.py"], ["two.py"], []]:
        state.write_text('{"status":"indexing","pid":999999}')
        auto.refresh(p, db, cfg, key)
        assert json.loads(state.read_text())["status"] == "ready"
        with sqlite3.connect(db) as conn:
            assert [r[0] for r in conn.execute("select distinct file from symbols")] == expected
        if expected == ["one.py"]:
            f = f.rename(p / "two.py")
        elif expected:
            f.unlink()


def test_revocation_before_capture(setup):
    root, _ = setup
    p = root / "repo"
    p.mkdir()
    event = dict(
        cwd=str(p), session_id="s", hook_event_name="UserPromptSubmit", prompt="Disable TRACE automatic memory"
    )
    assert auto.handle("codex", event) == {}
    assert not en.POLICY.exists()
    assert auto.handle("codex", dict(event, prompt="private")) == {}
    assert not (p / ".agent-memory").exists()


def test_cli_and_mcp_do_not_reopen_another_branch(setup, monkeypatch):
    from memory import mcp_server
    from trace_memory import project

    root, _ = setup
    repo = root / "app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", repo], check=True)
    original = auto.database(repo, auto.identity(repo))
    monkeypatch.setattr(mcp_server, "_DB_PATH", original)
    monkeypatch.setattr(mcp_server, "_ROOT_PATH", repo)
    monkeypatch.setattr(mcp_server, "_CHECK_INTEGRATION", None)
    assert project.require_db(repo) == original
    subprocess.run(["git", "switch", "-qc", "alternate"], cwd=repo, check=True)
    with pytest.raises(mcp_server.ToolError, match="workspace changed"):
        mcp_server._connect(refresh=False)
    new = project.db_path(repo)
    assert new != original and not new.exists()
    (repo / "fresh.py").write_text("def new_branch(): pass")
    project.ensure_structural_memory(repo)
    monkeypatch.setattr(mcp_server, "_DB_PATH", new)
    with mcp_server._connect() as conn:
        assert conn.execute("select distinct file from symbols").fetchone()[0] == "fresh.py"


def test_exclusions_apply_to_cli_refresh(setup):
    from trace_memory import project

    root, cfg = setup
    repo = root / "plain"
    repo.mkdir()
    auto.database(repo, auto.identity(repo))
    private = repo / "private.py"
    private.write_text("def secret(): pass")
    cfg["excluded"].append(str(private))
    en.POLICY.write_text(json.dumps(cfg))
    project.ensure_structural_memory(repo)
    with sqlite3.connect(project.db_path(repo)) as conn:
        assert conn.execute("select count(*) from symbols").fetchone()[0] == 0


@pytest.mark.parametrize("model,budget,renderer", [("opencode/muse-ember-1.1-free", 384, "r1"), ("unknown", 256, "r2")])
def test_identity_and_budget(setup, monkeypatch, model, budget, renderer):
    root, _ = setup
    repo = root / "app"
    repo.mkdir()
    for key in (
        "TRACE_MODEL_ID",
        "TRACE_CONTEXT_BUDGET",
        "TRACE_RENDERER",
        "TRACE_CONTEXT_DELIVERY_MODE",
        "TRACE_CODE_MODEL_DIR",
        "TRACE_SEMANTIC_MODEL_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    def check(*args):
        cfg = auto.context_engine.ContextDeliveryConfig.from_env(repo)
        assert (cfg.model_id, cfg.budget_tokens, cfg.renderer) == (model, budget, renderer)
        return ""

    monkeypatch.setattr(auto, "evidence", check)
    original = auto.subprocess.Popen

    def launch(args, **kwargs):
        if "trace_memory.autonomous" not in args:
            return original(args, **kwargs)

    monkeypatch.setattr(auto.subprocess, "Popen", launch)
    auto.handle(
        "codex",
        dict(session_id="id", cwd=str(repo), model={"id": model}, prompt="hello", hook_event_name="UserPromptSubmit"),
    )
    assert (repo / ".agent-memory/memory.recall.json").exists()


@pytest.mark.parametrize("help_text,flags", [(b"--no-daemon", ["--no-daemon"]), (b"older client", [])])
def test_codex_review_uses_normal_host_trust(setup, monkeypatch, help_text, flags):
    import argparse
    from types import SimpleNamespace
    from trace_memory import bootstrap

    root, cfg = setup
    parser = argparse.ArgumentParser()
    bootstrap.register(parser.add_subparsers())
    args = parser.parse_args(["bootstrap", "--project", str(root)])
    monkeypatch.setattr(bootstrap, "check_environment", lambda: None)
    monkeypatch.setattr(bootstrap, "_wheel", lambda: (None, "test"))
    monkeypatch.setattr(bootstrap, "_runtime", lambda *a, **kw: ("trace", sys.executable))
    monkeypatch.setattr(en, "configure", lambda project: cfg)
    monkeypatch.setattr(bootstrap.shutil, "which", lambda _: "codex")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    calls = []

    def launch(cmd, **kw):
        if cmd == ["codex", "--help"]:
            return SimpleNamespace(stdout=help_text)
        assert cmd[-1] == "trace_memory.bootstrap"
        return SimpleNamespace(stdout=b'{"stage":"complete"}')

    monkeypatch.setattr(subprocess, "run", launch)
    monkeypatch.setattr(subprocess, "call", lambda cmd, cwd: calls.append((cmd, cwd)) or 0)
    assert bootstrap.cli(args) == 0
    assert calls == [(["codex", *flags], root)]


def test_worker_bound_to_approved_working_directory(setup, monkeypatch):
    root, cfg = setup
    repo = root / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    assert auto.scope(str(repo / ".." / "repo"), "claude") is None
    if not hasattr(auto.signal, "alarm"):
        return
    monkeypatch.setattr(auto.signal, "alarm", lambda seconds: None)
    called = []
    monkeypatch.setattr(auto, "refresh", lambda *args: called.append(args[0]))
    monkeypatch.setattr(sys, "argv", ["trace", "worker", "claude", auto.identity(repo)])
    auto.main()
    assert called == [repo]
    other = root / "another"
    other.mkdir()
    monkeypatch.chdir(other)
    auto.main()
    assert called == [repo]
    assert not (other / ".agent-memory").exists()


def test_reject_redirected_host_settings_before_write(setup, monkeypatch):
    root, cfg = setup
    monkeypatch.setenv("CODEX_HOME", str(root / ".." / "other"))
    with pytest.raises(ValueError, match="CODEX_HOME"):
        en.install(cfg)
    assert not (root.parent / "other").exists()


def test_unknown_hook_client_cannot_select_receipt_path(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["trace", "../other"])
    auto.main()
    assert json.loads(capsys.readouterr().out) == {}


def test_a_message_sent_mid_turn_is_saved(setup, monkeypatch):
    root, _ = setup
    repo = root / "repo"
    repo.mkdir()
    log = root.parent / "s.jsonl"
    log.write_text("", encoding="utf-8")
    monkeypatch.setattr(auto, "evidence", lambda *a, **k: "")
    original = auto.subprocess.Popen
    monkeypatch.setattr(auto.subprocess, "Popen", lambda args, **kwargs:
                        None if "trace_memory.autonomous" in args else original(args, **kwargs))
    event = dict(cwd=str(repo), session_id="s", prompt_id="t1", transcript_path=str(log))
    auto.handle("claude", dict(event, hook_event_name="UserPromptSubmit", prompt="Record the demo."))
    log.write_text(json.dumps({
        "uuid": "u1", "timestamp": "2026-12-22T17:15:53.787Z",
        "attachment": {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": "human"},
                       "prompt": "Use a larger data set."}}) + "\n", encoding="utf-8")
    auto.handle("claude", dict(event, hook_event_name="Stop", last_assistant_message="Recorded."))
    with closing(sqlite3.connect(auto.database(repo, auto.identity(repo)))) as conn:
        assert [row[0] for row in conn.execute(
            "SELECT content FROM transcript_messages WHERE role <> 'system' ORDER BY id")] == [
                "Record the demo.", "Use a larger data set.", "Recorded."]
