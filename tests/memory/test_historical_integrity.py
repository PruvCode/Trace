"""Historical integrity and module-renaming audit tests (Phase 1: R01-R15).

Tests BOTH native TRACE retrieval behavior (memory.entity_history,
memory.freshness, memory.episodic) AND the read-only visualization projection
resolver (trace_memory.explorer_integrity).
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import subprocess

from memory import entity_history, episodic, freshness, store, structural, transcript
from trace_memory import explorer_integrity, project as project_mod


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=TRACE Test", "-c", "user.email=trace@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _init_repo(tmp_path: Path, name: str = "repo") -> tuple[Path, Path, str]:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "auth.py").write_text(
        "class TokenManager:\n"
        "    def validate_token(self, token):\n"
        "        return bool(token)\n\n"
        "def helper_hash(value):\n"
        "    return hash(value)\n\n"
        "def refresh_token(token):\n"
        "    return TokenManager().validate_token(token)\n",
        encoding="utf-8",
    )
    (repo / "api.py").write_text(
        "from auth import refresh_token\n\n"
        "def handle_request(token):\n"
        "    return refresh_token(token)\n",
        encoding="utf-8",
    )
    _git(repo, "init")
    _git(repo, "add", ".")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "Initial fixture")
    sha = _git(repo, "rev-parse", "HEAD")
    project_mod.init_project(repo)
    return repo, project_mod.db_path(repo), sha


def _record_decision(
    db: Path,
    repo: Path,
    *,
    file: str,
    symbol: str | None = None,
    decision: str,
    status: str = "verified",
    timestamp: str = "2026-01-01T10:00:00+00:00",
    supersedes: int | None = None,
    commit: str | None = None,
    evidence: list[dict] | None = None,
) -> int:
    payload: dict = {"decision": decision, "status": status}
    if supersedes is not None:
        payload["supersedes"] = supersedes
    with closing(store.connect(db)) as conn:
        eid = episodic.record_event(
            conn,
            type="decision",
            repo="fixture",
            file=file,
            symbol=symbol,
            commit=commit,
            timestamp=timestamp,
            payload=payload,
            evidence=evidence,
            project_root=repo,
        )
    return eid


def _resolve(db: Path, repo: Path) -> dict[int, explorer_integrity.HistoricalResolution]:
    structural.ensure_structural_memory(repo)
    with closing(store.connect(db)) as conn:
        return explorer_integrity.resolve_all(conn, repo)


def _native_file_history(db: Path, repo: Path, file_path: str) -> list[dict]:
    structural.ensure_structural_memory(repo)
    with closing(store.connect(db)) as conn:
        row = conn.execute(
            "SELECT id FROM graph_nodes WHERE kind IN ('file', 'module') AND path = ? LIMIT 1",
            (file_path,),
        ).fetchone()
        if row is None:
            return []
        return entity_history.neighborhood(conn, repo, row["id"])


def test_r01_rename_file_without_changing_content(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", decision="Reject empty tokens", commit=sha)
    _git(repo, "mv", "auth.py", "authentication.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R01 rename")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "relocated"
    assert res.original_path == "auth.py"
    assert res.resolved_path == "authentication.py"
    assert res.freshness == "current"
    assert res.relocation_evidence is not None
    assert res.reference_kind == "relocated_entity"

    # Native TRACE entity_history joins strictly on path equality (no rename follow).
    native_new = _native_file_history(db, repo, "authentication.py")
    assert [h["id"] for h in native_new] == []


def test_r02_move_file_to_another_directory(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", decision="Keep token checks pure", commit=sha)
    (repo / "security").mkdir()
    _git(repo, "mv", "auth.py", "security/auth.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R02 move")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "relocated"
    assert res.original_path == "auth.py"
    assert res.resolved_path == "security/auth.py"
    assert res.freshness == "current"


def test_r03_rename_file_and_modify_implementation(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", decision="Use strict token check", commit=sha)
    _git(repo, "mv", "auth.py", "auth_v2.py")
    (repo / "auth_v2.py").write_text(
        "class TokenManager:\n"
        "    def validate_token(self, token):\n"
        "        return isinstance(token, str) and len(token) > 4\n\n"
        "def helper_hash(value):\n"
        "    return hash(value)\n\n"
        "def refresh_token(token):\n"
        "    return TokenManager().validate_token(token)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "auth_v2.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R03 rename and modify")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "relocated"
    assert res.original_path == "auth.py"
    assert res.resolved_path == "auth_v2.py"
    assert res.freshness == "changed"
    # Changed source must NOT claim the decision is semantically invalid.
    assert res.lifecycle == "active"


def test_r04_rename_function_within_same_file(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", symbol="helper_hash", decision="Use deterministic hash")
    text = (repo / "auth.py").read_text(encoding="utf-8").replace("def helper_hash", "def digest_value")
    (repo / "auth.py").write_text(text, encoding="utf-8")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "missing"
    assert res.original_symbol == "helper_hash"
    assert res.freshness == "changed"
    assert res.lifecycle == "active"
    assert res.reference_kind == "deleted_entity"


def test_r05_move_function_into_another_module(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", symbol="helper_hash", decision="Keep helper stateless")
    (repo / "auth.py").write_text(
        "class TokenManager:\n"
        "    def validate_token(self, token):\n"
        "        return bool(token)\n\n"
        "def refresh_token(token):\n"
        "    return TokenManager().validate_token(token)\n",
        encoding="utf-8",
    )
    (repo / "crypto_utils.py").write_text(
        "def helper_hash(value):\n"
        "    return hash(value)\n",
        encoding="utf-8",
    )

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "relocated"
    assert res.original_path == "auth.py"
    assert res.resolved_path == "crypto_utils.py"
    assert res.relocation_evidence == "unique_symbol_match:helper_hash"


def test_r06_split_one_module_into_multiple(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", symbol="TokenManager", decision="Encapsulate validation", commit=sha)
    _git(repo, "rm", "auth.py")
    (repo / "tokens.py").write_text(
        "class TokenManager:\n    def validate_token(self, token):\n        return bool(token)\n",
        encoding="utf-8",
    )
    (repo / "refresh.py").write_text(
        "from tokens import TokenManager\ndef refresh_token(token):\n    return TokenManager().validate_token(token)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R06 split module")

    res = _resolve(db, repo)[eid]
    # Without a full-file rename, a moved symbol alone stays ambiguous rather than fabricating a confirmed file rename.
    assert res.identity_status == "ambiguous"
    assert "tokens.py" in res.candidate_paths
    assert res.reference_kind == "unresolved_reference"


def test_r07_merge_multiple_modules(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="api.py", symbol="handle_request", decision="Delegate to refresh", commit=sha)
    _git(repo, "rm", "api.py")
    (repo / "auth.py").write_text(
        (repo / "auth.py").read_text(encoding="utf-8")
        + "\ndef handle_request(token):\n    return refresh_token(token)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R07 merge api into auth")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "ambiguous"
    assert "auth.py" in res.candidate_paths


def test_r08_delete_file(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="api.py", decision="Keep API thin", commit=sha)
    _git(repo, "rm", "api.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R08 delete api.py")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "missing"
    assert res.resolved_path is None
    assert res.reference_kind == "deleted_entity"

    with closing(store.connect(db)) as conn:
        native_fresh = freshness.check(conn, repo, eid, "api.py")
    assert native_fresh is None or native_fresh[0] == "deleted"


def test_r09_delete_and_recreate_different_file_at_same_path(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="api.py", symbol="handle_request", decision="Return token bool", commit=sha)
    _git(repo, "rm", "api.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R09 delete api.py")
    (repo / "api.py").write_text("def unrelated_endpoint():\n    return {'ok': True}\n", encoding="utf-8")
    _git(repo, "add", "api.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R09 recreate unrelated api.py")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "ambiguous"
    assert res.freshness == "changed"
    assert any("deleted and recreated" in n for n in res.notes)


def test_r10_replace_architectural_decision(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    old = _record_decision(db, repo, file="auth.py", decision="Use HS256", status="hypothesis",
                           timestamp="2026-01-01T10:00:00+00:00")
    new = _record_decision(db, repo, file="auth.py", decision="Use EdDSA", status="verified",
                           timestamp="2026-01-02T10:00:00+00:00", supersedes=old)

    res_map = _resolve(db, repo)
    assert res_map[old].lifecycle == "superseded"
    assert res_map[old].superseded_by == new
    assert res_map[new].lifecycle == "active"
    assert res_map[new].verification == "verified"


def test_r11_retain_old_decision_that_remains_valid(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    old = _record_decision(db, repo, file="auth.py", decision="Reject empty tokens forever",
                           status="verified", timestamp="2020-01-01T00:00:00+00:00")

    res = _resolve(db, repo)[old]
    assert res.lifecycle == "active"
    assert res.identity_status == "resolved"
    assert res.verification == "verified"


def test_r12_conflicting_decisions_without_clear_chronology(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    d1 = _record_decision(db, repo, file="auth.py", decision="Cache tokens for 60s",
                          status="observed", timestamp="2026-01-01T10:00:00+00:00")
    d2 = _record_decision(db, repo, file="auth.py", decision="Never cache tokens",
                          status="observed", timestamp="2026-01-01T10:00:00+00:00")

    res_map = _resolve(db, repo)
    assert res_map[d1].lifecycle == "conflicting"
    assert res_map[d2].lifecycle == "conflicting"
    assert d2 in res_map[d1].conflicts_with
    assert d1 in res_map[d2].conflicts_with


def test_r13_rename_uncommitted_file(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    # Record event WITHOUT commit so freshness.capture snapshots its digest.
    eid = _record_decision(db, repo, file="auth.py", decision="Uncommitted rename check", status="observed")
    orig_content = (repo / "auth.py").read_text(encoding="utf-8")
    (repo / "auth.py").unlink()
    (repo / "auth_renamed.py").write_text(orig_content, encoding="utf-8")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "relocated"
    assert res.original_path == "auth.py"
    assert res.resolved_path == "auth_renamed.py"
    assert res.relocation_evidence is not None
    assert res.relocation_evidence.startswith("content_digest:")
    assert res.freshness == "current"


def test_r14_multiple_ambiguous_rename_candidates(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    eid = _record_decision(db, repo, file="auth.py", decision="Ambiguous copy check", status="observed")
    orig_content = (repo / "auth.py").read_text(encoding="utf-8")
    (repo / "auth.py").unlink()
    (repo / "auth_copy_a.py").write_text(orig_content, encoding="utf-8")
    (repo / "auth_copy_b.py").write_text(orig_content, encoding="utf-8")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "ambiguous"
    assert set(res.candidate_paths) == {"auth_copy_a.py", "auth_copy_b.py"}
    assert res.resolved_path is None
    assert res.reference_kind == "unresolved_reference"


def test_r15_substantial_architectural_rewrite(tmp_path):
    repo, db, sha = _init_repo(tmp_path)
    with closing(store.connect(db)) as conn:
        msg_id = transcript.record_message(
            conn, session_id="s-r15", role="user", content="Should we rewrite auth?",
            timestamp="2026-01-01T09:00:00+00:00",
        )
    eid = _record_decision(
        db, repo, file="auth.py", symbol="validate_token",
        decision="Keep boolean token check", status="verified", commit=sha,
        evidence=[{"type": "transcript", "message_id": msg_id}, {"type": "git", "commit": sha, "path": "auth.py"}],
    )
    (repo / "auth.py").write_text(
        "class PolicyEngine:\n"
        "    def authorize(self, claims, scope):\n"
        "        return scope in claims.get('scopes', ())\n",
        encoding="utf-8",
    )
    _git(repo, "add", "auth.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "R15 full rewrite")

    res = _resolve(db, repo)[eid]
    assert res.identity_status == "missing"
    assert res.freshness == "changed"
    # Even after a rewrite, the visualization never claims semantic invalidation without an explicit superseder.
    assert res.lifecycle == "active"
    assert res.verification == "verified"


def test_renamed_git_file_with_windows_line_endings(tmp_path):
    repo, db, _ = _init_repo(tmp_path)
    _git(repo, "config", "core.autocrlf", "true")
    src = repo / "auth.py"
    src.write_bytes(src.read_text(encoding="utf-8").replace("\n", "\r\n").encode())
    _git(repo, "add", "--renormalize", "auth.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Normalize")
    sha = _git(repo, "rev-parse", "HEAD")
    eid = _record_decision(db, repo, file="auth.py", decision="Keep token checks pure", commit=sha)
    _git(repo, "mv", "auth.py", "renamed.py")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "Rename")
    assert _resolve(db, repo)[eid].freshness == "current"
    dest = repo / "renamed.py"
    dest.write_bytes(dest.read_bytes().replace(b"return bool(token)", b"return False"))
    assert _resolve(db, repo)[eid].freshness == "changed"
