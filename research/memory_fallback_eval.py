"""Compare explicit memory fallback against a saved pre-change retrieval module."""

import argparse
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from memory import episodic, search_fallback, semantic, session_context, store, transcript
from research.scubiee_comparison.memory_eval import CASES
from research.search_routing_eval import REPEATS, _p95, _peak_rss, _seed_memory, _summarize


CONFIGURED = (
    (None, "Encrypt nightly backups using the recovery key.", "What does the orange envelope do?",
     ("nightly backup encryption", "recovery key")),
    ("src/worker.py", "Abort jobs after reaching the retry ceiling.", "Where do runners give up in src/worker.py?",
     ("runner exit code", "retry ceiling")),
    (None, "Rotate signing certificates on the first Monday of each month.", "When is lighthouse day?",
     ("signing certificates", "credential maintenance")),
    (None, "Return a fixed maintenance response while the search service rebuilds its index.",
     "What is the blue curtain for?", ("maintenance response",)),
)
DIRECT = (
    (None, "Keep heartbeat timers to detect a paused stream.", "Would you explain heartbeat timers?"),
    (None, "Rotate the redaction salt every month.", "How often do we rotate the redaction salt?"),
)
EXTRA_NEGATIVES = (
    "Why do jobs abort at the theater during an opera rehearsal?",
    "When should we rotate old tires on a camping trailer?",
    "What was the verdict for the amethyst greenhouse?",
)


def _prepare(conn, root):
    fresh = [row[:3] for row in CONFIGURED] + list(DIRECT)
    for file, _, _ in fresh:
        if file:
            source = root / file
            source.parent.mkdir(parents=True, exist_ok=True)
            source.touch()
    paper = root / search_fallback.PATH
    paper.parent.mkdir()
    paper.write_text("[variants]\n" + "".join(
        f"{json.dumps(query)} = {json.dumps(variants)}\n"
        for _, _, query, variants in CONFIGURED
    ), encoding="utf-8")
    cases = _seed_memory(conn, root, fresh)
    for case in cases[len(CASES):len(CASES) + len(CONFIGURED)]:
        case["kind"] = "configured"
    for case in cases[len(CASES) + len(CONFIGURED):len(CASES) + len(fresh)]:
        case["kind"] = "direct"
    scoped = cases[len(CASES) + 1]
    scoped["file"] = CONFIGURED[1][0]
    decoy = episodic.record_event(conn, type="decision", repo="fixture", file="tests/worker.py",
                                  payload={"message": "Set the retry ceiling at nine."})
    scoped["forbidden"].append(decoy)
    transcript.record_message(conn, session_id="echo", role="user", content=EXTRA_NEGATIVES[-1])
    cases.extend({"query": query, "kind": "negative", "forbidden": []} for query in EXTRA_NEGATIVES)
    semantic.rebuild(conn, root)
    return cases


def _baseline(path):
    spec = importlib.util.spec_from_file_location("trace_fallback_baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.search_context


def _cold_worker(path, query, baseline):
    search = _baseline(baseline) if baseline else session_context.search_context
    with closing(store.connect(Path(path))) as conn:
        start = perf_counter()
        search(conn, query, limit=5, project_root=Path(path).parent)
        print(json.dumps({"search_ms": (perf_counter() - start) * 1000, "peak_rss_bytes": _peak_rss()}))


def _cold(path, baseline):
    return {
        kind: {
            mode: json.loads(subprocess.check_output(
                [sys.executable, "-m", "research.memory_fallback_eval", "--cold-worker", str(path), query, source],
                text=True,
                timeout=60,
            )) for mode, source in (("baseline", str(baseline.resolve())), ("fallback", ""))
        } for kind, query in (("configured", CONFIGURED[0][2]), ("unlisted", CASES[2][1]))
    }


def evaluate(baseline, root):
    searches = {"baseline": _baseline(baseline), "fallback": session_context.search_context}
    with closing(store.connect(root / "memory.db")) as conn:
        store.init_schema(conn)
        cases = _prepare(conn, root)
        results = {name: [] for name in searches}
        model = semantic._model
        calls = 0

        def count(kind):
            nonlocal calls
            calls += 1
            return model(kind)

        order = [(name, i) for name in searches for i in range(len(cases))]
        rng = random.Random(4061)
        with patch.object(semantic, "_model", count):
            for repeat in range(REPEATS):
                rng.shuffle(order)
                for name, index in order:
                    case = cases[index]
                    before = calls
                    started = perf_counter()
                    rows = searches[name](conn, case["query"], limit=5, project_root=root)
                    elapsed = (perf_counter() - started) * 1000
                    rank = next((i for i, row in enumerate(rows, 1)
                                 if row["kind"] == "event" and row["id"] == case.get("id") and row["evidence_refs"]), None)
                    results[name].append({
                        "index": index, "repeat": repeat, "rank": rank, "ms": elapsed, "model_calls": calls - before,
                        "scope_leak": any(
                            (row["kind"] == "event" and row["id"] in case["forbidden"])
                            or (case.get("file") and row.get("file") != case["file"]) for row in rows
                        ),
                        "false_positive": case["kind"] == "negative" and bool(rows),
                    })
    summary = {name: _summarize(rows, cases) for name, rows in results.items()}
    for name, rows in results.items():
        summary[name]["latency_by_kind_ms"] = {
            kind: _p95([row["ms"] for row in rows if cases[row["index"]]["kind"] == kind])
            for kind in sorted({case["kind"] for case in cases})
        }
    return {"summary": summary, "cold_samples": _cold(root / "memory.db", baseline),
            "cases": cases, "trials": results}


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--cold-worker":
        _cold_worker(*sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-context", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="trace-memory-fallback-") as scratch:
        result = evaluate(args.baseline_context, Path(scratch).resolve())
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
