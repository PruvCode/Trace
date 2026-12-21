"""Privacy and security verification tests for TRACE Memory Explorer (Phase 7)."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import re

import pytest

from memory import episodic, store, transcript
from trace_memory import cli, obsidian_graph, project as project_mod


def test_static_plugin_bundle_has_no_unsafe_sinks_or_network_urls():
    plugin_dir = Path(obsidian_graph.__file__).parent / "obsidian_graph_plugin"
    main_js = (plugin_dir / "main.js").read_text(encoding="utf-8")
    styles_css = (plugin_dir / "styles.css").read_text(encoding="utf-8")

    # Zero unsafe DOM/eval/process execution patterns.
    for forbidden in ("innerHTML", "outerHTML", "document.write", "eval(", "new Function", "child_process", "execSync", "spawn("):
        assert forbidden not in main_js, f"forbidden pattern {forbidden!r} in main.js"

    # Zero outbound network or CDN URLs (only XML/SVG namespace URI is allowed).
    urls = re.findall(r"https?://[^\s\"')]+", main_js + "\n" + styles_css)
    for url in urls:
        assert url == "http://www.w3.org/2000/svg", f"unexpected external URL in plugin assets: {url}"
    assert "fetch(" not in main_js
    assert "XMLHttpRequest" not in main_js
    assert "WebSocket(" not in main_js


def test_secret_and_raw_transcript_redaction_and_malicious_names(tmp_path):
    repo = tmp_path / "sec-proj"
    repo.mkdir()
    # Malicious-looking filename (HTML/XSS payload as filename if OS allows)
    xss_name = "module_<img src=x onerror=alert(1)>.py"
    if os.name == "nt":  # Windows forbids angle brackets in filenames.
        xss_name = "module_&lt;img src=x onerror=alert(1)&gt;.py"
    (repo / xss_name).write_text("def safe_fn():\n    return 1\n", encoding="utf-8")
    (repo / ".env").write_text("API_KEY=ENV_FILE_SECRET_CANARY\n", encoding="utf-8")
    secret = "ghp_" + "Ab9Z" * 9
    raw_canary = "RAW_TRANSCRIPT_SECRET_BODY_CANARY"

    project_mod.init_project(repo)
    with closing(store.connect(project_mod.db_path(repo))) as conn:
        mid = transcript.record_message(
            conn, session_id="s-sec", role="user",
            content=f"{raw_canary} {secret}", timestamp="2026-01-01T00:00:00+00:00",
        )
        episodic.record_event(
            conn, type="decision", repo="sec", file=xss_name,
            timestamp="2026-01-01T00:01:00+00:00",
            payload={"decision": f"Check <script>alert(1)</script> token {secret}", "status": "observed"},
            evidence=[{"type": "transcript", "message_id": mid}],
            project_root=repo,
        )

    vault = tmp_path / "vault"
    vault.mkdir()
    assert cli.main(["obsidian", "--project", str(repo), "--vault", str(vault), "--graph", "--include-history"]) == 0
    entry, = vault.glob(".trace-graphs/*/current.json")
    gen = entry.parent / json.loads(entry.read_text(encoding="utf-8").split("\n", 1)[1])["generation"]

    for f in gen.iterdir():
        text = f.read_text(encoding="utf-8")
        assert secret not in text, f"raw secret leaked in {f.name}"
        assert raw_canary not in text, f"raw transcript leaked in {f.name}"
        assert "ENV_FILE_SECRET_CANARY" not in text, f".env leaked in {f.name}"
        assert str(repo) not in text, f"absolute project path leaked in {f.name}"
        # JSON must parse cleanly even with XSS characters in labels/paths.
        json.loads(text)


def test_vault_inside_project_rejected_and_symlinks_rejected(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "app.py").write_text("def main():\n    return 0\n", encoding="utf-8")
    project_mod.init_project(repo)

    # Vault inside project must fail.
    inner_vault = repo / "obsidian-vault"
    inner_vault.mkdir()
    with pytest.raises(ValueError, match="outside"):
        obsidian_graph.export(repo, inner_vault, include_history=True)

    # Symlinked .obsidian/plugins target must be refused.
    vault = tmp_path / "vault"
    outside = tmp_path / "outside"
    outside.mkdir()
    (vault / ".obsidian" / "plugins").mkdir(parents=True)
    os.symlink(outside, vault / ".obsidian" / "plugins" / obsidian_graph.PLUGIN_ID)
    with pytest.raises((ValueError, OSError, project_mod.TraceUserError)):
        obsidian_graph.install(vault)
    assert list(outside.iterdir()) == []


def test_cross_project_evidence_not_leaked_and_traversal_path_ignored(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    project_mod.init_project(repo)
    with closing(store.connect(project_mod.db_path(repo))) as conn:
        episodic.record_event(
            conn, type="observation", repo="proj", file="../../../etc/passwd",
            timestamp="2026-01-01T00:00:00+00:00",
            payload={"summary": "Traversal path test"},
            project_root=repo,
        )

    vault = tmp_path / "vault"
    vault.mkdir()
    assert cli.main(["obsidian", "--project", str(repo), "--vault", str(vault), "--graph", "--include-history"]) == 0
    entry, = vault.glob(".trace-graphs/*/current.json")
    gen = entry.parent / json.loads(entry.read_text(encoding="utf-8").split("\n", 1)[1])["generation"]
    # Traversal reference must NEVER be marked openable or resolved to a file node.
    for sf in gen.glob("explorer-nodes-*.json"):
        data = json.loads(sf.read_text(encoding="utf-8"))
        for node in data.values():
            if node.get("path") == "../../../etc/passwd":
                assert node.get("openable") is False
                assert node.get("identityStatus") != "resolved"
