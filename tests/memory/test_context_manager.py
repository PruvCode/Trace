"""Phase 8: context necessity assessment, session ledger, delta delivery."""

from contextlib import closing
import json

import pytest

from memory import context_manager, lookup, query_intelligence, store
from trace_memory import cli, project


def _eng(text, **kw):
    return query_intelligence.analyze(text, **kw)


def test_necessity_routes():
    assert context_manager.assess(_eng("fix typo now"), explicit=False)[0] == "BYPASS"
    assert context_manager.assess(_eng("fix typo now"), explicit=True)[0] != "BYPASS"
    # A short query with a distinctive token can match prior memory: no bypass.
    assert context_manager.assess(_eng("Orchid café"), explicit=False)[0] != "BYPASS"
    assert context_manager.assess(_eng("why did we choose sessions over cookies previously?"))[0] == "MEMORY_ONLY"
    assert context_manager.assess(_eng("validate_session_token"))[0] == "EXACT_LOOKUP"
    trace = _eng('Traceback (most recent call last):\n  File "a/b.py", line 3, in boom\nValueError: broken')
    assert context_manager.assess(trace)[0] == "DEEP_RETRIEVAL"
    assert context_manager.assess(_eng("resume the session work from before"))[0] == "HANDOFF_RECOVERY"
    assert context_manager.budget_for("BYPASS") == 0
    assert context_manager.budget_for("DEEP_RETRIEVAL") == 2048


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "auth_service.py").write_text(
        "def validate_session_token(token):\n    return token.startswith('sess_')\n")
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def test_ledger_delta_and_epoch_reset(repo):
    # Phase 11 utility-aware delta (D-P11-12/DEL-002): only repeats larger
    # than MIN_SUPPRESS_REF_TOKENS are suppressed; the original tiny card
    # here would now be resent in full by design.
    big_code = "def validate_session_token(token):\n    return token.startswith('sess_')\n" + "\n".join(
        f"    # padding line {i} for a large evidence span" for i in range(60))
    with closing(store.connect(project.db_path(repo))) as conn:
        card = {"file": "auth_service.py", "symbol": "validate_session_token",
                "lines": [1, 63], "code": big_code}
        assert context_manager.card_ref_tokens(card) > context_manager.MIN_SUPPRESS_REF_TOKENS
        assert context_manager.record_delivered(conn, repo, "s1", "e1", [card]) == 1
        conn.commit()
        fresh, suppressed = context_manager.filter_delta(conn, repo, "s1", "e1", [card])
        assert fresh == [] and suppressed == 1
        fresh2, suppressed2 = context_manager.filter_delta(conn, repo, "s1", "e2", [card])
        assert len(fresh2) == 1 and suppressed2 == 0  # new epoch resends
        changed = dict(card, code=big_code.replace("sess_", "tok_"))
        fresh3, _ = context_manager.filter_delta(conn, repo, "s1", "e1", [changed])
        assert len(fresh3) == 1  # changed content is fresh evidence


def test_lookup_session_delta_via_cli(repo, capsys):
    # Phase 11 (DEL-002): this fixture's card is small, so utility-aware
    # delta resends it in full instead of suppressing (D-P11-12). Large-card
    # suppression is covered by test_ledger_delta_and_epoch_reset above.
    assert cli.main(["lookup", "validate_session_token", "--project", str(repo),
                     "--session", "sess-A"]) == 0
    first = capsys.readouterr().out
    assert "validate_session_token" in first
    assert cli.main(["lookup", "validate_session_token", "--project", str(repo),
                     "--session", "sess-A"]) == 0
    second = capsys.readouterr().out
    assert "validate_session_token" in second
    assert "No new evidence" not in second
    # A different session is not suppressed.
    assert cli.main(["lookup", "validate_session_token", "--project", str(repo),
                     "--session", "sess-B"]) == 0
    third = capsys.readouterr().out
    assert "validate_session_token" in third


def test_reference_tokenizer_when_configured(monkeypatch, tmp_path):
    from memory import context_optimizer

    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR", raising=False)
    context_optimizer._REFERENCE_TRIED = False
    context_optimizer._REFERENCE_TOKENIZER = None
    assert context_optimizer.tokenizer_identity() == "chars4-estimate"
    assert context_optimizer.estimate_tokens("abcd" * 10) == 10
    # Point at a minimal real tokenizer file if the pinned MiniLM assets exist.
    model_dir = context_optimizer.os.environ.get("HOME", "")
    candidate = None
    from pathlib import Path as _P
    for base in (_P.home() / ".gemini/antigravity/scratch/trace-arb-eval/models/minilm",
                 _P.home() / ".cache/trace-cross-encoder/ms-marco-MiniLM-L-6-v2"):
        if (base / "tokenizer.json").is_file():
            candidate = base
            break
    if candidate is None:
        pytest.skip("no local reference tokenizer assets")
    monkeypatch.setenv("TRACE_SEMANTIC_MODEL_DIR", str(candidate))
    context_optimizer._REFERENCE_TRIED = False
    context_optimizer._REFERENCE_TOKENIZER = None
    assert context_optimizer.tokenizer_identity() == "minilm-reference"
    n = context_optimizer.estimate_tokens("def f(x): return x + 1")
    assert 5 <= n <= 40


def test_lookup_without_session_unchanged(repo):
    out = project.lookup_code(repo, "validate_session_token")
    card = json.loads([l for l in out.splitlines() if l.startswith("{")][0])
    assert card["symbol"] == "validate_session_token"
    assert len(out) <= lookup.MAX_CHARS
