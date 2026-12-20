"""Reproducible performance benchmark for TRACE Memory Explorer exports (Phase 8)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import tempfile
import time

from memory import episodic, store, transcript
from trace_memory import obsidian_graph, project as project_mod


def _generate_repo(root: Path, file_count: int) -> None:
    src = root / "pkg"
    src.mkdir(parents=True, exist_ok=True)
    (src / "__init__.py").write_text("", encoding="utf-8")
    for i in range(file_count):
        imp = f"from pkg.mod_{i - 1} import fn_{i - 1}\n" if i > 0 else ""
        call = f"    return fn_{i - 1}(x) + {i}\n" if i > 0 else f"    return x + {i}\n"
        (src / f"mod_{i}.py").write_text(
            f"{imp}def fn_{i}(x):\n{call}",
            encoding="utf-8",
        )


def _seed_history(repo: Path, count: int) -> None:
    with closing(store.connect(project_mod.db_path(repo))) as conn:
        for i in range(count):
            mid = transcript.record_message(
                conn, session_id=f"sess-{i % 5}", role="user",
                content=f"Synthetic message {i}", timestamp=f"2026-01-{(i % 28) + 1:02d}T10:00:00+00:00",
            )
            episodic.record_event(
                conn, type="decision" if i % 2 == 0 else "observation",
                repo="perf", file=f"pkg/mod_{i}.py",
                timestamp=f"2026-01-{(i % 28) + 1:02d}T10:05:00+00:00",
                payload={"summary": f"Perf event {i}", "status": "verified" if i % 4 == 0 else "observed"},
                evidence=[{"type": "transcript", "message_id": mid}],
                project_root=repo,
            )


def run_case(target_nodes: int) -> dict:
    # Each Python file generates ~2 structural nodes (file/module + fn_i); add ~15% episodic/transcript.
    file_count = max(10, target_nodes // 3)
    event_count = min(200, max(5, file_count // 10))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        repo = base / "repo"
        vault = base / "vault"
        vault.mkdir()
        _generate_repo(repo, file_count)
        project_mod.init_project(repo)
        _seed_history(repo, event_count)

        t0 = time.perf_counter()
        entry = obsidian_graph.export(repo, vault, include_history=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        manifest = json.loads(entry.read_text(encoding="utf-8").split("\n", 1)[1])
        gen_dir = entry.parent / manifest["generation"]
        meta = json.loads((gen_dir / "explorer-meta.json").read_text(encoding="utf-8"))
        total_bytes = sum(p.stat().st_size for p in gen_dir.iterdir() if p.is_file())
        max_file_bytes = max(p.stat().st_size for p in gen_dir.iterdir() if p.is_file())
        return {
            "targetNodes": target_nodes,
            "fileCount": file_count,
            "actualNodes": meta["nodeCount"],
            "actualEdges": meta["edgeCount"],
            "globalNodes": meta["globalNodeCount"],
            "exportMs": round(elapsed_ms, 1),
            "bundleKB": round(total_bytes / 1024, 1),
            "maxFileKB": round(max_file_bytes / 1024, 1),
            "nodeShards": len(meta["nodeShards"]),
            "edgeShards": len(meta["edgeShards"]),
        }


if __name__ == "__main__":
    results = [run_case(n) for n in (100, 1000, 5000, 10000)]
    print(json.dumps(results, indent=2))
