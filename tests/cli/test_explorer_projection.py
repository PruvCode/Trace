"""Graph correctness, compatibility, and safe-upgrade tests for TRACE Memory Explorer (Phase 2 & 9.1)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import subprocess

from memory import episodic, store, transcript
from trace_memory import cli, obsidian_graph, project as project_mod


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=TRACE Test", "-c", "user.email=trace@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _manifest(entry: Path) -> dict:
    return json.loads(entry.read_text(encoding="utf-8").split("\n", 1)[1])


def _load_all_nodes(gen: Path, meta: dict) -> dict[str, dict]:
    nodes: dict[str, dict] = {}
    for sk in meta["nodeShards"]:
        nodes.update(json.loads((gen / f"explorer-nodes-{sk}.json").read_text(encoding="utf-8")))
    return nodes


def _load_all_edges(gen: Path, meta: dict) -> dict[str, dict]:
    edges: dict[str, dict] = {}
    for sk in meta["edgeShards"]:
        shard = json.loads((gen / f"explorer-edges-{sk}.json").read_text(encoding="utf-8"))
        for incident in shard.values():
            for edge in incident:
                clean = {k: v for k, v in edge.items() if k != "dir"}
                edges[clean["id"]] = clean
    return edges


def _build_rich_project(tmp_path: Path, name: str = "alpha") -> tuple[Path, str, str]:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "auth.py").write_text(
        "def validate_token(tok):\n    return bool(tok)\n\n"
        "def refresh_token(tok):\n    return validate_token(tok)\n",
        encoding="utf-8",
    )
    (repo / "api.py").write_text(
        "from auth import refresh_token\n\n"
        "def handle(req):\n    return refresh_token(req)\n",
        encoding="utf-8",
    )
    (repo / "legacy.py").write_text("def old_fn():\n    return 1\n", encoding="utf-8")
    _git(repo, "init")
    _git(repo, "add", ".")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "Initial alpha commit")
    sha1 = _git(repo, "rev-parse", "HEAD")
    project_mod.init_project(repo)
    db = project_mod.db_path(repo)

    raw_canary = "TOP_SECRET_RAW_TRANSCRIPT_BODY_CANARY"
    with closing(store.connect(db)) as conn:
        m_linked = transcript.record_message(
            conn, session_id="sess-linked", role="user",
            content=raw_canary, timestamp="2026-01-01T10:00:00+00:00",
        )
        transcript.record_message(
            conn, session_id="sess-unassigned", role="assistant",
            content="UNASSIGNED_SESSION_BODY_CANARY", timestamp="2026-01-02T10:00:00+00:00",
        )
        old_dec = episodic.record_event(
            conn, type="decision", repo=name, file="auth.py", symbol="validate_token",
            timestamp="2026-01-01T10:05:00+00:00",
            payload={"decision": "Allow empty dev tokens", "status": "hypothesis"},
            commit=sha1, project_root=repo,
        )
        new_dec = episodic.record_event(
            conn, type="decision", repo=name, file="auth.py", symbol="validate_token",
            timestamp="2026-01-01T10:10:00+00:00",
            payload={"decision": "Reject empty tokens always", "status": "verified", "supersedes": old_dec},
            commit=sha1,
            evidence=[{"type": "transcript", "message_id": m_linked}, {"type": "git", "commit": sha1, "path": "auth.py"}],
            project_root=repo,
        )
        # Conflicting decisions on api.py without supersession.
        episodic.record_event(
            conn, type="decision", repo=name, file="api.py",
            timestamp="2026-01-01T11:00:00+00:00",
            payload={"decision": "Cache API responses", "status": "observed"},
            project_root=repo,
        )
        episodic.record_event(
            conn, type="decision", repo=name, file="api.py",
            timestamp="2026-01-01T11:01:00+00:00",
            payload={"decision": "Never cache API responses", "status": "observed"},
            project_root=repo,
        )
        # Unassigned event with no file link.
        episodic.record_event(
            conn, type="investigation", repo=name,
            timestamp="2026-01-01T12:00:00+00:00",
            payload={"summary": "General latency review"},
            project_root=repo,
        )
        # Event targeting a file that will be renamed.
        episodic.record_event(
            conn, type="observation", repo=name, file="legacy.py",
            timestamp="2026-01-01T12:30:00+00:00",
            payload={"summary": "Keep legacy helper pure", "status": "observed"},
            commit=sha1, project_root=repo,
        )
        # Test that new_dec exists.
        assert new_dec > old_dec

    _git(repo, "mv", "legacy.py", "legacy_renamed.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "Rename legacy module")
    return repo, sha1, raw_canary


def test_unified_projection_layers_provenance_and_compatibility(tmp_path, capsys):
    repo, sha1, raw_canary = _build_rich_project(tmp_path, "alpha")
    vault = tmp_path / "vault"
    vault.mkdir()

    args = ["obsidian", "--project", str(repo), "--vault", str(vault), "--graph", "--include-history"]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "Privacy note:" in out
    assert "obsidian" in out.lower()

    entry, = vault.glob(".trace-graphs/*/current.json")
    cur = _manifest(entry)
    assert cur["version"] == 1
    assert cur["explorerVersion"] == 2
    assert cur["explorerMeta"] == "explorer-meta.json"
    gen = entry.parent / cur["generation"]

    # v1 files preserved for backward compatibility.
    assert (gen / "catalog.json").is_file()
    assert (gen / "history.json").is_file()
    assert list(gen.glob("nodes-*.json"))

    # v2 explorer files present.
    meta = json.loads((gen / "explorer-meta.json").read_text(encoding="utf-8"))
    assert meta["schemaVersion"] == 2
    assert meta["includeHistory"] is True
    assert set(meta["layerCounts"]) >= {"structural", "episodic", "transcript", "git", "historical"}
    assert meta["unassignedEventCount"] == 1
    assert meta["unassignedSessionCount"] == 1

    # No raw transcript body anywhere in exported bundle.
    for path in gen.iterdir():
        text = path.read_text(encoding="utf-8")
        assert raw_canary not in text
        assert "UNASSIGNED_SESSION_BODY_CANARY" not in text

    nodes = _load_all_nodes(gen, meta)
    edges = _load_all_edges(gen, meta)
    assert nodes and edges

    # Zero dangling edges & every edge has provenance.
    for edge in edges.values():
        assert edge["source"] in nodes, f"dangling source {edge}"
        assert edge["target"] in nodes, f"dangling target {edge}"
        assert edge["evidenceRef"], f"missing evidenceRef {edge}"

    # Verify supersession, conflicts, and relocation edges exist.
    edge_kinds = {e["kind"] for e in edges.values()}
    assert {"CONTAINS", "CALLS", "SUPERSEDES", "CONFLICTS_WITH", "SUPPORTED_BY", "BELONGS_TO_SESSION", "RELOCATED_TO"} <= edge_kinds

    # Verify unassigned events & sessions isolated without fabricated structural edges.
    unassigned = json.loads((gen / "explorer-unassigned.json").read_text(encoding="utf-8"))
    assert len(unassigned["events"]) == 1
    assert len(unassigned["sessions"]) == 1
    ev_un = unassigned["events"][0]
    assert not any(
        (e["source"] == ev_un or e["target"] == ev_un) and nodes[e["target"]]["layer"] == "structural"
        for e in edges.values()
    )

    # Verify renamed file keeps both originalPath and resolvedPath.
    relocated_nodes = [n for n in nodes.values() if n["layer"] == "historical" and n["kind"] == "relocated_entity"]
    assert relocated_nodes
    assert relocated_nodes[0]["originalPath"] == "legacy.py"
    assert relocated_nodes[0]["resolvedPath"] == "legacy_renamed.py"

    # Deterministic re-export yields identical manifest & generation.
    assert cli.main(args) == 0
    assert _manifest(entry) == cur


def test_project_isolation_in_single_vault(tmp_path):
    repo_a, _, _ = _build_rich_project(tmp_path, "proj-a")
    repo_b = tmp_path / "proj-b"
    repo_b.mkdir()
    (repo_b / "only_b.py").write_text("def b_func():\n    return 2\n", encoding="utf-8")
    project_mod.init_project(repo_b)
    vault = tmp_path / "shared-vault"
    vault.mkdir()

    assert cli.main(["obsidian", "--project", str(repo_a), "--vault", str(vault), "--graph", "--include-history"]) == 0
    assert cli.main(["obsidian", "--project", str(repo_b), "--vault", str(vault), "--graph", "--include-history"]) == 0
    entries = sorted(vault.glob(".trace-graphs/*/current.json"))
    assert len(entries) == 2

    m_a, m_b = _manifest(entries[0]), _manifest(entries[1])
    g_a, g_b = entries[0].parent / m_a["generation"], entries[1].parent / m_b["generation"]
    assert "only_b.py" not in (g_a / "explorer-search.json").read_text(encoding="utf-8")
    assert "validate_token" not in (g_b / "explorer-search.json").read_text(encoding="utf-8")


def test_safe_plugin_upgrade_preserves_settings_and_rejects_user_edits(tmp_path):
    vault = tmp_path / "vault"
    plugin = vault / ".obsidian" / "plugins" / obsidian_graph.PLUGIN_ID
    plugin.mkdir(parents=True)
    user_data = plugin / "data.json"
    user_data.write_text('{"roots":{"demo":"/tmp/demo"}}', encoding="utf-8")

    # Simulate unmodified v0.1.0 installation matching known hashes -> must reject random bytes first.
    (plugin / "main.js").write_text("user customized main.js", encoding="utf-8")
    try:
        obsidian_graph.install(vault)
        raise AssertionError("expected FileExistsError for customized main.js")
    except FileExistsError:
        pass
    assert (plugin / "main.js").read_text(encoding="utf-8") == "user customized main.js"
    assert not (plugin / obsidian_graph.INSTALL_STAMP).exists()

    # Clean install + repeated install (idempotent) + simulated TRACE-owned upgrade.
    vault2 = tmp_path / "vault2"
    vault2.mkdir()
    target = obsidian_graph.install(vault2)
    assert (target / obsidian_graph.INSTALL_STAMP).is_file()
    (target / "data.json").write_text('{"roots":{"p":"/repo"}}', encoding="utf-8")

    # Fake an older TRACE-owned install stamp hash to verify safe upgrade path.
    old_bytes = b"// old trace release"
    (target / "main.js").write_bytes(old_bytes)
    stamp = json.loads((target / obsidian_graph.INSTALL_STAMP).read_text(encoding="utf-8"))
    stamp["hashes"]["main.js"] = obsidian_graph._sha256(old_bytes)
    (target / obsidian_graph.INSTALL_STAMP).write_text(json.dumps(stamp), encoding="utf-8")

    obsidian_graph.install(vault2)
    assert (target / "main.js").read_bytes() != old_bytes
    assert (target / "data.json").read_text(encoding="utf-8") == '{"roots":{"p":"/repo"}}'


def test_empty_project_memory_no_git(tmp_path):
    repo = tmp_path / "empty-proj"
    repo.mkdir()
    (repo / "only.py").write_text("def alone():\n    return 0\n", encoding="utf-8")
    project_mod.init_project(repo)
    vault = tmp_path / "vault"
    vault.mkdir()

    assert cli.main(["obsidian", "--project", str(repo), "--vault", str(vault), "--graph", "--include-history"]) == 0
    entry, = vault.glob(".trace-graphs/*/current.json")
    cur = _manifest(entry)
    gen = entry.parent / cur["generation"]
    meta = json.loads((gen / "explorer-meta.json").read_text(encoding="utf-8"))
    assert meta["layerCounts"]["structural"] >= 2
    assert meta["layerCounts"].get("episodic", 0) == 0
    assert meta["layerCounts"].get("transcript", 0) == 0
    assert meta["layerCounts"].get("git", 0) == 0
    assert meta["exportedGitCommits"] == 0
    assert meta["totalReachableCommits"] == 0


def test_git_history_without_events_or_transcripts_and_privacy(tmp_path):
    repo = tmp_path / "git-only"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (repo / "old_name.py").write_text("def helper():\n    return 42\n", encoding="utf-8")
    _git(repo, "init")
    _git(repo, "add", ".")
    secret = "ghp_" + "Xy7Z" * 9
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", f"Initial commit {secret}")
    (repo / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    _git(repo, "mv", "old_name.py", "new_name.py")
    _git(repo, "add", "app.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "Update app and rename helper")

    project_mod.init_project(repo)
    vault = tmp_path / "vault"
    vault.mkdir()

    assert cli.main(["obsidian", "--project", str(repo), "--vault", str(vault), "--graph", "--include-history"]) == 0
    entry, = vault.glob(".trace-graphs/*/current.json")
    gen = entry.parent / _manifest(entry)["generation"]
    meta = json.loads((gen / "explorer-meta.json").read_text(encoding="utf-8"))
    gh = json.loads((gen / "explorer-git-history.json").read_text(encoding="utf-8"))

    # Zero SQLite events/transcripts, yet full Git history & rename links exist!
    assert meta["layerCounts"].get("episodic", 0) == 0
    assert meta["layerCounts"].get("transcript", 0) == 0
    assert meta["totalReachableCommits"] == 2
    assert meta["exportedGitCommits"] == 2
    assert meta["layerCounts"]["git"] == 2
    assert meta["layerCounts"]["historical"] == 1
    assert gh["totalReachableCommits"] == 2
    assert len(gh["commits"]) == 2
    assert gh["commits"][0]["renameCount"] == 1

    # Verify PARENT_OF, MODIFIED_BY, and RELOCATED_TO edges exist with zero dangling refs.
    nodes = _load_all_nodes(gen, meta)
    edges = _load_all_edges(gen, meta)
    kinds = {e["kind"] for e in edges.values()}
    assert {"PARENT_OF", "MODIFIED_BY", "RELOCATED_TO"} <= kinds
    for e in edges.values():
        assert e["source"] in nodes and e["target"] in nodes

    # Verify secret redacted and author email never exported.
    for path in gen.iterdir():
        text = path.read_text(encoding="utf-8")
        assert secret not in text, f"secret leaked in {path.name}"
        assert "trace@example.invalid" not in text, f"author email leaked in {path.name}"

    # Verify global graph deduplicated file+module pairs and includes repository anchor.
    gdata = json.loads((gen / "explorer-global.json").read_text(encoding="utf-8"))
    file_paths = [n["path"] for n in gdata["nodes"] if n["kind"] in ("file", "module")]
    assert len(file_paths) == len(set(file_paths)), "duplicate file/module nodes in explorer-global.json"
    assert any(n["id"] == "repository" for n in gdata["nodes"])
