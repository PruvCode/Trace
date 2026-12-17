"""Regression tests for lazy round-robin document emission in memory.file_index."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from memory import file_index, store
from trace_memory import project


def test_lazy_documents_matches_round_robin_and_bounds_work(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alpha_lines = [f"alpha_line_{i} = 'substantial_token_{i}'" for i in range(40)]
    alpha_lines.extend(["", "x", ""])
    alpha_lines.extend([f"alpha_tail_{i} = 'substantial_tail_{i}'" for i in range(40)])
    (repo / "alpha.py").write_text("\n".join(alpha_lines), encoding="utf-8")

    beta_lines = [f"beta_line_{i} = 'beta_payload_value_{i}'" for i in range(100)]
    (repo / "beta.py").write_text("\n".join(beta_lines), encoding="utf-8")

    project.init_project(repo)
    project.index_lookup(repo)

    with closing(store.connect(project.db_path(repo))) as conn:
        calls = []
        orig_enclosing = file_index._enclosing

        def tracked_enclosing(c, path, line):
            calls.append((path, line))
            return orig_enclosing(c, path, line)

        monkeypatch.setattr(file_index, "_enclosing", tracked_enclosing)
        monkeypatch.setattr(file_index, "MAX_SPAN_DOCUMENTS", 2)

        docs = list(file_index._documents(conn, repo, reusable=set()))

    files = [d for d in docs if d[1] == "file"]
    spans = [d for d in docs if d[1] == "span"]
    assert [d[0] for d in files] == ["alpha.py", "beta.py"]
    assert len(spans) == 2
    assert [d[0] for d in spans] == ["alpha.py", "beta.py"]
    assert spans[0][4] == 1 and spans[1][4] == 1
    assert calls == [("alpha.py", 1), ("beta.py", 1)]
