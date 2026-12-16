"""Phase 5 contextual reranker: availability gating, fallback, fusion, and
production-path integration with a fake local model."""

from contextlib import closing
import json

import pytest

from memory import contextual_reranker, lookup, store
from trace_memory import project


STACK_QUERY = (
    "Our session refresh broke after the expiry change. "
    "Traceback (most recent call last):\n"
    '  File "/home/dev/app/auth_service.py", line 2, in validate_session_token\n'
    "ValueError: session token has expired\n"
    "Also check routes.py and the tests."
)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "auth_service.py").write_text(
        "def validate_session_token(token):\n    return token.startswith('sess_')\n")
    (tmp_path / "decoy.py").write_text(
        "def validate_coupon_token(token):\n    return token.startswith('coupon_')\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def test_unavailable_without_assets(monkeypatch):
    monkeypatch.delenv("TRACE_CROSS_ENCODER_DIR", raising=False)
    assert contextual_reranker.available() is False
    monkeypatch.setenv("TRACE_CROSS_ENCODER_DIR", "/nonexistent-model-dir")
    assert contextual_reranker.available() is False


def test_digest_mismatch_is_unavailable(tmp_path, monkeypatch):
    onnx_dir = tmp_path / "onnx"
    onnx_dir.mkdir()
    (onnx_dir / "model_quint8_avx2.onnx").write_bytes(b"not the pinned model")
    (tmp_path / "tokenizer.json").write_bytes(b"{}")
    monkeypatch.setenv("TRACE_CROSS_ENCODER_DIR", str(tmp_path))
    assert contextual_reranker.available() is False


def test_fuse_orders_by_combined_rank():
    det = ["a.py", "b.py", "c.py", "d.py"]
    cross = {"c.py": 10.0, "a.py": 5.0, "d.py": 1.0, "b.py": 0.0}
    fused = contextual_reranker.fuse(det, cross, 0.5, depth=4)
    assert fused[0] == "a.py"  # det #1 + cross #2 beats cross #1 alone at w=0.5
    assert set(fused) == set(det)


def test_bogus_model_never_breaks_lookup(repo, monkeypatch):
    monkeypatch.setenv("TRACE_CROSS_ENCODER_DIR", "/nonexistent-model-dir")
    out = project.lookup_code(repo, STACK_QUERY, scope="all")
    assert "auth_service.py" in out


def test_fake_cross_scorer_reorders_and_records_scores(repo, monkeypatch):
    monkeypatch.setattr(contextual_reranker, "available", lambda: True)
    monkeypatch.setattr(contextual_reranker, "depth_and_weight", lambda: (20, 0.8))

    def fake_score_pairs(pairs):
        return [10.0 if "validate_session_token" in doc else -5.0 for _q, doc in pairs]

    monkeypatch.setattr(contextual_reranker, "score_pairs", fake_score_pairs)
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, _conf = lookup.ranked_file_candidates(conn, repo, STACK_QUERY, scope="all")
    paths = [r["path"] for r in rows]
    assert paths[0] == "auth_service.py"
    top = rows[0]
    assert top["features"].get("cross_score") == 10.0
    decoy = next(r for r in rows if r["path"] == "decoy.py")
    assert decoy["features"].get("cross_score") == -5.0


def test_legacy_empty_long_query_falls_back_to_unified(repo, monkeypatch):
    from memory import search_routing

    monkeypatch.setattr(lookup, "_discover_legacy",
                        lambda *a, **kw: ([], "lexical (insufficient evidence)"))
    long_query = ("validate_session_token " + "session expiry refresh handling behaviour " * 12).strip()
    with closing(store.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        nodes, used = lookup.discover(
            conn, search_routing.Query(long_query, None, False), "all", "auto", project=repo)
    assert nodes and nodes[0]["path"] == "auth_service.py"


def test_exact_lookup_bypasses_contextual(repo, monkeypatch):
    monkeypatch.setattr(contextual_reranker, "available", lambda: True)

    def boom(*a, **kw):
        raise AssertionError("cross-encoder must not run for exact lookups")

    monkeypatch.setattr(contextual_reranker, "score_pairs", boom)
    out = project.lookup_code(repo, "validate_session_token")
    card = json.loads([l for l in out.splitlines() if l.startswith("{")][0])
    assert card["symbol"] == "validate_session_token"
