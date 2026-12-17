"""Regression tests for strict serialized token_budget compliance (Defect 4)."""
from __future__ import annotations

import json
from pathlib import Path

from memory import context_optimizer
from trace_memory import project


def _make_big_repo(tmp_path: Path):
    for i in range(6):
        body = "\n".join(
            f"def worker_step_{i}_{j}(payload, timeout=30):\n"
            f"    \"\"\"Handle retryable dispatch worker step {i} {j} with backoff.\"\"\"\n"
            f"    value = payload.get('key_{j}', timeout)\n"
            f"    return value * {j + 1}\n"
            for j in range(10)
        )
        (tmp_path / f"worker_{i}.py").write_text(body, encoding="utf-8")
    project.init_project(tmp_path)


def test_lookup_never_overflows_serialized_token_budget(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TRACE_SEMANTIC_MODEL_DIR", raising=False)
    _make_big_repo(tmp_path)
    query = "Find how `worker_step_0_1` handles `retryable dispatch` timeout across modules"
    for budget in (64, 128, 256, 512, 1024, 2048, 4096):
        out = project.lookup_code(tmp_path, query, scope="all", token_budget=budget)
        tokens = context_optimizer.estimate_tokens(out)
        assert tokens <= budget, f"Overflow for budget={budget}: got {tokens} tokens"
        cards = [json.loads(ln) for ln in out.splitlines() if ln.startswith("{")]
        assert cards, f"Expected at least one identity stub at budget={budget}"


def test_enforce_serialized_budget_honest_incomplete_coverage_and_no_overflow():
    headers = ["Search mode: hybrid.", "Evidence: supported."]
    cards = [
        {
            "symbol": f"fn_{i}",
            "id": f"id_{i}",
            "file": f"mod_{i}.py",
            "lines": [1, 40],
            "code": "\n".join(f"x_{k} = {k} * 2  # payload line {k}" for k in range(30)),
            "related": [{"symbol": "dep", "file": "dep.py", "lines": [1, 5]}],
        }
        for i in range(5)
    ]
    for budget in (64, 128, 256, 512):
        lines, rendered, truncated = context_optimizer.enforce_serialized_budget(
            headers, cards, token_budget=budget
        )
        joined = "\n".join(lines)
        assert context_optimizer.estimate_tokens(joined) <= budget
        assert rendered
        if budget <= 256:
            assert truncated is True
