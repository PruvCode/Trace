"""Fault injection and lifecycle checks. Never use real user settings or model APIs."""
import json
from pathlib import Path
import sys

import pytest

from memory import store
from trace_memory import bootstrap, integrations, project
from trace_memory.cli import main
from trace_memory.native import active


def test_INS_005_and_INS_006_interrupted_then_retry(tmp_path, monkeypatch):
    target = tmp_path / ".mcp.json"
    target.write_text('{"mcpServers":{"mine":{"command":"my-app"}}}')
    old = target.read_bytes()
    original = integrations.atomic_write_text

    def fail(path, text):
        if path == target:
            raise OSError("simulated disk full")
        original(path, text)

    report = {}
    monkeypatch.setattr(integrations, "atomic_write_text", fail)
    with pytest.raises(OSError, match="disk full"):
        bootstrap._configure(tmp_path, ["codex", "claude"], report)
    assert report["stage"] == "configure claude"
    assert report["recovery"] == "previous configuration restored"
    assert not active(tmp_path, "codex") and not active(tmp_path, "claude")
    assert not (tmp_path / ".codex/config.toml").exists()
    assert not (tmp_path / ".claude/settings.local.json").exists()
    assert target.read_bytes() == old
    monkeypatch.setattr(integrations, "atomic_write_text", original)
    bootstrap._configure(tmp_path, ["codex", "claude"], {})
    assert all(active(tmp_path, h) for h in ("codex", "claude"))


def test_INS_007_python_floor():
    with pytest.raises(ValueError, match="3.11"):
        bootstrap.check_environment((3, 10))


def test_INS_008_missing_host(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations, "agent_binary", lambda host: None)
    report = {}
    bootstrap._configure(tmp_path, None, report)
    assert all(a["status"] == "not-detected" for a in report["agents"].values())
    assert project.db_path(tmp_path).is_file() and not (tmp_path / ".codex").exists()


def test_INS_013_failed_upgrade_restores_working_registration(tmp_path, monkeypatch):
    bootstrap._configure(tmp_path, ["claude"], {})
    paths = [tmp_path / p for p in integrations._paths("claude")]
    old = [p.read_bytes() for p in paths]
    original = integrations._command
    monkeypatch.setattr(integrations, "_command", lambda *args: [sys.executable, "-B", *original(*args)[1:]])
    monkeypatch.setattr(integrations, "_doctor", lambda *args: {"status": "drift"})
    report = {}
    with pytest.raises(ValueError, match="verification"):
        bootstrap._configure(tmp_path, ["claude"], report)
    assert [p.read_bytes() for p in paths] == old
    assert active(tmp_path, "claude") and Path(report["backup"]).is_file()


@pytest.mark.parametrize("bad", ['{"mcpServers":{"trace-memory":{"command":"mine"}}}', '{"a":0,"a":1}', '[1]', '{'])
def test_INS_018_conflict_before_first_write(tmp_path, bad):
    path = tmp_path / ".mcp.json"
    path.write_text(bad)
    with pytest.raises(ValueError):
        bootstrap._configure(tmp_path, ["codex", "claude"], {})
    assert path.read_text() == bad and not (tmp_path / ".codex").exists()


def test_INS_021_future_schema_untouched(tmp_path):
    db = project.db_path(tmp_path)
    with store.connect(db) as conn:
        conn.execute("PRAGMA user_version=99")
        with pytest.raises(ValueError, match="Newer"):
            store.init_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 99
        assert not conn.execute("SELECT name FROM sqlite_master").fetchall()
    conn.close()
    with pytest.raises(ValueError, match="Newer"):
        bootstrap._configure(tmp_path, ["claude"], {})
    assert not (tmp_path / ".mcp.json").exists()


def test_INS_022_refuse_transient_registration(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "archive-v0" / "scratch"))
    assert main(["install", "--project", str(tmp_path), "--agent", "codex"]) == 1
    assert not (tmp_path / ".codex").exists()


def test_INS_023_preview_cancel_and_no_model_claim(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bootstrap, "check_environment", lambda: None)
    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR", raising=False)
    args = ["bootstrap", "--project", str(tmp_path), "--agent", "claude", "--json"]
    assert main([*args, "--preview"]) == 0
    assert json.loads(capsys.readouterr().out)["stage"] == "preview"
    monkeypatch.setattr("builtins.input", lambda: "n")
    assert main([*args, "--interactive"]) == 1
    assert not list(tmp_path.iterdir())
    assert integrations._semantic_status()["minilm"] == "assets-missing"


def test_INS_024_open_code_failure_unwinds_plugins(tmp_path, monkeypatch):
    from memory import opencode_transparent as adapter, opencode_plugin as plugin

    (tmp_path / "opencode.json").write_text('{"theme":"custom"}')
    monkeypatch.setattr(integrations, "_opencode_major", lambda p: 2)

    def fail(*args):
        raise OSError("interrupted after plugin write")

    monkeypatch.setattr(adapter, "_atomic_write_json", fail)
    with pytest.raises(OSError, match="plugin write"):
        bootstrap._configure(tmp_path, ["opencode"], {})
    assert not plugin.plugin_path(tmp_path).exists()
    assert not (plugin.plugin_v2_dir(tmp_path) / "index.js").exists()
    assert json.loads((tmp_path / "opencode.json").read_text()) == {"theme": "custom"}


def test_INS_025_no_dead_rollback(tmp_path, monkeypatch):
    with integrations._lock(tmp_path), monkeypatch.context() as m:
        m.setattr(sys, "executable", str(tmp_path / "missing"))
        integrations._reconcile(tmp_path, "claude", "install")
    integrations._reconcile(tmp_path, "claude", "update")
    with pytest.raises(ValueError, match="missing"):
        integrations._reconcile(tmp_path, "claude", "rollback")
    assert integrations.integration_status(tmp_path, "claude")["runtime_current"]


def test_INS_026_concurrent_edit(tmp_path, monkeypatch):
    path = tmp_path / ".mcp.json"
    original = integrations.atomic_write_text

    def edited(p, text):
        if p == path:
            path.write_text('{"custom":true}')
        original(p, text)

    monkeypatch.setattr(integrations, "atomic_write_text", edited)
    with pytest.raises(ValueError, match="Concurrent edit"):
        bootstrap._configure(tmp_path, ["claude"], {})
    assert json.loads(path.read_text()) == {"custom": True}
    assert not active(tmp_path, "claude")


def test_INS_027_legacy_setup_cannot_register_uvx(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "archive-v0" / "scratch"))
    monkeypatch.chdir(tmp_path)
    assert main(["setup", "opencode", "--transparent"]) != 0
    assert not list(tmp_path.iterdir())


def test_INS_028_detach_orphaned_plugin(tmp_path):
    from memory import opencode_plugin

    integrations._initialize(tmp_path)
    opencode_plugin.install_plugin(tmp_path)
    assert integrations._opencode_installed(tmp_path)
    assert main(["uninstall", "--all", "--project", str(tmp_path)]) == 0
    assert not opencode_plugin.plugin_path(tmp_path).exists()
    assert not integrations._opencode_installed(tmp_path)


@pytest.mark.parametrize("major", [1, 2])
def test_INS_030_plugin_only_registration(tmp_path, major):
    from memory import opencode_plugin as plugin

    integrations._initialize(tmp_path)
    plugin.install_plugin(tmp_path)
    key, value = ("plugin", plugin.plugin_uri(tmp_path)) if major == 1 else ("plugins", plugin.plugin_v2_entry())
    (tmp_path / "opencode.json").write_text(json.dumps({key: [value]}))
    info = integrations.integration_status(tmp_path, "opencode")
    assert info["status"] == "configured" and info["runtime_current"]
    assert main(["uninstall", "--all", "--project", str(tmp_path)]) == 0


@pytest.mark.parametrize("mode", ["core", "minimal", "none"])
def test_INS_031_bootstrap_catalog(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(integrations, "_opencode_major", lambda project: 2)
    if mode == "core":
        monkeypatch.delenv("TRACE_OPENCODE_TOOL_CATALOG", raising=False)
    else:
        monkeypatch.setenv("TRACE_OPENCODE_TOOL_CATALOG", mode)
    for _ in range(2):
        bootstrap._configure(tmp_path, ["opencode"], {})
        cfg = json.loads((tmp_path / "opencode.json").read_text())
        assert len(cfg["plugins"]) == 1
        if mode == "none":
            assert "mcp" not in cfg
        else:
            cmd = cfg["mcp"]["servers"]["trace-memory"]["command"]
            assert mode in cmd
        assert integrations.integration_status(tmp_path, "opencode")["runtime_current"]
    assert main(["uninstall", "--all", "--project", str(tmp_path)]) == 0
    assert project.db_path(tmp_path).is_file()


def test_bootstrap_worker_uses_current_project(tmp_path, monkeypatch, capsys):
    from io import StringIO

    other = tmp_path / "unrelated"
    other.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps({"project": str(other), "agents": ["codex"]})))
    bootstrap.main()
    assert json.loads(capsys.readouterr().out)["stage"] == "complete"
    assert active(tmp_path, "codex")
    assert not list(other.iterdir())


def test_invalid_runtime_paths(tmp_path, monkeypatch):
    from trace_memory.native import _diagnostic_path

    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / ".."))
    assert integrations.temporary_runtime()
    with pytest.raises(ValueError):
        _diagnostic_path(tmp_path, "../other", "saved")
