"""Phase 3/4: engineering-aware reranking, hard negatives, production
context optimization through CLI/MCP, and token-budget compliance."""

import asyncio
import json
import os
from contextlib import closing
from pathlib import Path

import pytest

from memory import (
    context_optimizer,
    engineering_ranker,
    lookup,
    query_intelligence,
    retrieval_candidates,
)
from trace_memory import cli, project

STACK_QUERY = (
    "Our session refresh broke after the expiry change. "
    "Traceback (most recent call last):\n"
    '  File "/home/dev/app/auth_service.py", line 2, in validate_session_token\n'
    "ValueError: session token has expired\n"
    "Also check routes.py and the tests, and session_config.toml for the ttl setting."
)


def _cand(path, score, channels, *, semantic_max=0.0, graph_depth=None, graph_relation="", name="f"):
    cand = retrieval_candidates.RetrievalCandidate(path=path)
    cand.score = score
    cand.node = {"id": path + ":" + name, "name": name, "path": path, "kind": "function",
                 "line": 1, "end_line": 3}
    for i, channel in enumerate(channels, 1):
        cand.channel_ranks[channel] = i
        cand.channels[channel] = 0.1
    cand.semantic_max = semantic_max
    cand.graph_depth = graph_depth
    cand.graph_relation = graph_relation
    return cand


def test_exact_anchor_outranks_lone_semantic_similarity():
    eng = query_intelligence.analyze("validate_session_token expired session token handling failure in refresh flow")
    semantic_only = _cand("elsewhere.py", 0.10, ["semantic"], semantic_max=0.9, name="validate_coupon_token")
    anchored = _cand("auth_service.py", 0.08, ["exact", "lexical_def"], semantic_max=0.3, name="validate_session_token")
    ranked = engineering_ranker.rerank([semantic_only, anchored], eng)
    assert ranked[0].path == "auth_service.py"
    assert ranked[0].features["exact_anchor"] == 1.0
    assert ranked[0].final_score > ranked[1].final_score


def test_stack_and_error_evidence_boost_failure_localization():
    eng = query_intelligence.analyze(STACK_QUERY)
    plain = _cand("decoy.py", 0.10, ["semantic", "lexical_def"], semantic_max=0.8, name="validate_coupon_token")
    stacked = _cand("auth_service.py", 0.09, ["stack", "semantic"], semantic_max=0.5, name="validate_session_token")
    ranked = engineering_ranker.rerank([plain, stacked], eng)
    assert ranked[0].path == "auth_service.py"
    assert ranked[0].features["stack_evidence"] == 1.0
    assert ranked[0].features["error_match"] > 0


def test_test_relation_and_role_win_for_test_discovery():
    eng = query_intelligence.analyze("Find the tests for validate_session_token expiry handling regression")
    impl = _cand("auth_service.py", 0.10, ["exact", "semantic"], semantic_max=0.7, name="validate_session_token")
    test = _cand("test_auth_service.py", 0.09, ["graph", "lexical_file"], graph_depth=1, graph_relation="TESTS",
                 name="test_validate")
    ranked = engineering_ranker.rerank([impl, test], eng)
    assert ranked[0].path == "test_auth_service.py"
    assert ranked[0].role == "regression_test"
    assert ranked[0].features["tests_relation"] == 1.0


def test_rerank_is_deterministic_with_stable_ties():
    eng = query_intelligence.analyze("conceptual lookup for session handling functions in the service module")
    cands = [_cand("b.py", 0.1, ["lexical_def"]), _cand("a.py", 0.1, ["lexical_def"])]
    first = [c.path for c in engineering_ranker.rerank(list(cands), eng)]
    second = [c.path for c in engineering_ranker.rerank(list(cands), eng)]
    assert first == second


@pytest.fixture
def repo(tmp_path):
    files = {
        "auth_service.py": (
            "def validate_session_token(token):\n    return token.startswith('sess_')\n\n"
            "def refresh_session(token):\n    return validate_session_token(token)\n"
        ),
        "routes.py": "from auth_service import refresh_session\ndef handle_refresh(r):\n    return refresh_session(r)\n",
        "session_config.toml": "[session]\nttl_seconds = 1800\n",
        "test_auth_service.py": (
            "from auth_service import validate_session_token\n"
            "def test_validate_session_token_rejects_expired():\n    assert validate_session_token('x')\n"
        ),
        "decoy.py": "def validate_coupon_token(token):\n    return token.startswith('coupon_')\n",
    }
    for name, content in files.items():
        (tmp_path / name).write_text(content)
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def cards(text):
    assert len(text) <= lookup.MAX_CHARS
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def test_hard_negative_decoy_ranks_below_anchored_auth(repo):
    with closing(project.store_mod.connect(project.db_path(repo))) as conn:
        conn.execute("BEGIN")
        rows, _ = lookup.ranked_file_candidates(conn, repo, STACK_QUERY, scope="all")
    paths = [row["path"] for row in rows]
    assert paths[0] == "auth_service.py"
    assert "decoy.py" not in paths[:3]
    auth = rows[0]
    assert auth["role"] == "implementation"
    assert auth["final_score"] >= auth["score"]  # reranker score exposed
    assert auth["features"]["stack_evidence"] == 1.0


def test_cli_complex_lookup_uses_ranker_and_optimizer(repo, capsys):
    assert cli.main(["lookup", STACK_QUERY, "--project", str(repo), "--scope", "all"]) == 0
    out = capsys.readouterr().out
    assert "Evidence:" in out
    assert cards(out)[0]["file"] == "auth_service.py"


def test_mcp_complex_lookup_uses_production_path(repo):
    async def check():
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        command, *args = project.mcp_server_command(repo)
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        async with stdio_client(StdioServerParameters(command=command, args=args, env=env)) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                response = await session.call_tool(
                    "lookup_code", {"query": STACK_QUERY, "scope": "all"})
                assert not response.is_error
                text = response.content[0].text
                assert "Evidence:" in text
                assert cards(text)[0]["file"] == "auth_service.py"

    asyncio.run(check())


def test_token_budget_bounds_serialized_output(repo):
    full = project.lookup_code(repo, STACK_QUERY, scope="all")
    limited = project.lookup_code(repo, STACK_QUERY, scope="all", token_budget=48)
    assert len(limited) <= lookup.MAX_CHARS
    assert context_optimizer.estimate_tokens(limited) < context_optimizer.estimate_tokens(full)
    assert cards(limited)[0]["file"] == "auth_service.py"  # identity survives trimming


def test_optimizer_line_aligned_trimming_and_token_selection():
    cards_in = [{"file": "a.py", "symbol": "f", "lines": [1, 9],
                 "code": "\n".join(f"line {i} payload" for i in range(50))}]
    out = context_optimizer.optimize_cards_by_tokens(cards_in, token_budget=40)
    assert out[0]["code_truncated"] is True
    assert out[0]["code"] == "\n".join(out[0]["code"].splitlines())  # whole lines only
    assert all(line for line in out[0]["code"].splitlines())
