"""Paired, local evaluation of TRACE's explicit search routes."""

from contextlib import closing
import argparse
import json
import math
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from memory import (
    episodic,
    lookup,
    search_routing,
    semantic,
    session_context,
    store,
    structural,
    task_library,
    transcript,
)
from research.scubiee_comparison.memory_eval import CASES, NEGATIVES
from research.scubiee_comparison.run import _fixture, _git_head

MODES = ("lexical", "semantic", "hybrid", "auto")
REPEATS = 5
COLD_REPEATS = 5
HOLDOUT = Path(__file__).with_name("scubiee_comparison") / "holdout.json"
EXTRA_CASES = Path(__file__).with_name("search_routing_cases.json")


def _db_size(connection):
    return math.prod(connection.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "page_size"))


def _peak_rss():
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def _p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def _code(conn, case, mode):
    matched = lookup.exact_nodes(conn, case["query"])
    if matched:
        rows = matched
    else:
        rows, _ = lookup.discover(conn, search_routing.parse(case["query"]), "code", mode)
    return rows[:5]


def _memory(conn, case, mode):
    return session_context.search_context(conn, case["query"], limit=5, mode=mode)


def _seed_memory(conn, root, extra):
    other_task = task_library.create_task(conn, "Unrelated task")["id"]
    cases = []
    seeds = [(None, finding, query) for finding, query in CASES] + [tuple(row) for row in extra]
    for index, (file, finding, query) in enumerate(seeds, 1):
        old = episodic.record_event(conn, type="decision", repo="fixture", file=file, payload={"message": query})
        hidden = episodic.record_event(
            conn, type="decision", repo="fixture", file=file, task_id=other_task, payload={"message": query}
        )
        message = transcript.record_message(
            conn, session_id=f"evidence-{index}", role="user", content=finding, metadata={"incomplete": True}
        )
        current = episodic.record_event(
            conn,
            type="decision",
            repo="fixture",
            file=file,
            payload={"message": finding, "supersedes": old},
            evidence=[{"type": "transcript", "message_id": message}],
            project_root=root,
        )
        forbidden = [old, hidden]
        if file and search_routing.parse(query).file:
            forbidden.append(
                episodic.record_event(
                    conn,
                    type="decision",
                    repo="fixture",
                    file=f"sibling/{Path(file).name}",
                    payload={"message": query},
                )
            )
        cases.append(
            {
                "query": query,
                "id": current,
                "kind": "paraphrase" if index <= len(CASES) else "scoped_or_literal",
                "forbidden": forbidden,
            }
        )
    return cases + [{"query": query, "id": None, "kind": "negative", "forbidden": []} for query in NEGATIVES]


def _trial(conn, cases, domain):
    results = {mode: [] for mode in MODES}
    find = _code if domain == "code" else _memory
    trials = [(mode, index) for mode in MODES for index in range(len(cases))]
    rng = random.Random(4061)
    calls = 0
    model = semantic._model

    def count(kind):
        nonlocal calls
        calls += 1
        return model(kind)

    with patch.object(semantic, "_model", count):
        for repeat in range(REPEATS):
            rng.shuffle(trials)
            for mode, index in trials:
                case = cases[index]
                before = calls
                start = perf_counter()
                rows = find(conn, case, mode)
                latency = (perf_counter() - start) * 1000
                if domain == "code":
                    rank = next(
                        (
                            i
                            for i, row in enumerate(rows, 1)
                            if row["path"] == case["file"] and row["line"] <= case["line"] <= row["end_line"]
                        ),
                        None,
                    )
                    scope = search_routing.parse(case["query"]).file if case["kind"] != "exact" else None
                    leak = bool(scope and any(row["path"] != scope for row in rows))
                else:
                    rank = next(
                        (
                            i
                            for i, row in enumerate(rows, 1)
                            if row["kind"] == "event" and row["id"] == case["id"] and row["evidence_refs"]
                        ),
                        None,
                    )
                    scope = search_routing.parse(case["query"]).file
                    leak = any(row["id"] in case["forbidden"] or (scope and row.get("file") != scope) for row in rows)
                results[mode].append(
                    {
                        "index": index,
                        "repeat": repeat,
                        "rank": rank,
                        "ms": latency,
                        "model_calls": calls - before,
                        "scope_leak": leak,
                        "false_positive": case["kind"] == "negative" and bool(rows),
                    }
                )
    return results


def _summarize(rows, cases):
    unique = [row for row in rows if row["repeat"] == 0]
    positive = [row for row in unique if cases[row["index"]]["kind"] != "negative"]
    return {
        "hits": sum(row["rank"] is not None for row in positive),
        "hits_at_3": sum(row["rank"] is not None and row["rank"] <= 3 for row in positive),
        "positives": len(positive),
        "recall_at_5": sum(row["rank"] is not None for row in positive) / len(positive),
        "mrr_at_5": sum(1 / row["rank"] for row in positive if row["rank"]) / len(positive),
        "by_kind": {
            kind: [
                sum(row["rank"] is not None for row in positive if cases[row["index"]]["kind"] == kind),
                sum(cases[row["index"]]["kind"] == kind for row in positive),
            ]
            for kind in sorted({cases[row["index"]]["kind"] for row in positive})
        },
        "warm_p95_ms": _p95([row["ms"] for row in rows]),
        "model_calls": sum(row["model_calls"] for row in unique),
        "negatives": len(unique) - len(positive),
        "negative_false_positives": sum(row["false_positive"] for row in unique),
        "scope_leaks": sum(row["scope_leak"] for row in unique),
    }


def _cold_worker(path, domain, query, mode):
    find = _code if domain == "code" else _memory
    with closing(store.connect(Path(path))) as conn:
        start = perf_counter()
        find(conn, {"query": query}, mode)
        print(json.dumps({"search_ms": (perf_counter() - start) * 1000, "peak_rss_bytes": _peak_rss()}))


def _cold(path, domain, cases):
    samples = {mode: [] for mode in MODES}
    queries = [case["query"] for case in cases if case["kind"] in ("discover", "path", "paraphrase")][:COLD_REPEATS]
    for query in queries:
        for mode in MODES:
            start = perf_counter()
            result = subprocess.check_output(
                [sys.executable, "-m", "research.search_routing_eval", "--cold-worker", str(path), domain, query, mode],
                text=True,
                timeout=60,
            )
            samples[mode].append({**json.loads(result), "process_ms": (perf_counter() - start) * 1000})
    return {
        mode: {
            "first_search_p95_ms": _p95([row["search_ms"] for row in rows]),
            "process_p95_ms": _p95([row["process_ms"] for row in rows]),
            "peak_rss_bytes": max((row["peak_rss_bytes"] or 0 for row in rows)) or None,
        }
        for mode, rows in samples.items()
    }


def evaluate(fixtures, scratch):
    specs = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    extra = json.loads(EXTRA_CASES.read_text(encoding="utf-8"))
    code_cases, code_trials = [], {mode: [] for mode in MODES}
    disk = {}
    cold_case = None
    for repo, spec in specs.items():
        root = (fixtures / repo).resolve()
        if _git_head(root) != spec["commit"] or subprocess.check_output(
            ["git", "-C", str(root), "diff", "--name-only", "HEAD", "--", spec["base"]]
        ):
            raise ValueError(f"Use the unchanged {repo} fixture at {spec['commit']}.")
        cases = _fixture(root, spec)
        for file, marker, query, kind in extra[repo]:
            path = spec["base"] + file
            source = (root / path).read_text(encoding="utf-8").splitlines()
            (line,) = (index for index, text in enumerate(source, 1) if marker in text)
            cases.append({"query": query, "file": path, "line": line, "kind": kind})
        cases.extend(
            {"query": query, "file": "", "line": 0, "kind": "negative"}
            for name, query in extra["negative_code"]
            if name == repo
        )
        path = scratch / f"{repo}.db"
        structural.index_workspace(root, path)
        with closing(store.connect(path)) as conn:
            lookup.rebuild_terms(conn, root)
            before = _db_size(conn)
            semantic.rebuild(conn, root)
            disk[repo] = {"lexical_db_bytes": before, "hybrid_db_bytes": _db_size(conn)}
            for mode, rows in _trial(conn, cases, "code").items():
                code_trials[mode].extend({**row, "index": row["index"] + len(code_cases)} for row in rows)
        code_cases.extend(cases)
        if cold_case is None:
            cold_case = (path, cases)
    path = scratch / "memory.db"
    with closing(store.connect(path)) as conn:
        store.init_schema(conn)
        memory = _seed_memory(conn, scratch, extra["scoped_memory"])
        before = _db_size(conn)
        semantic.rebuild(conn, scratch)
        disk["memory"] = {"lexical_db_bytes": before, "hybrid_db_bytes": _db_size(conn)}
        memory_trials = _trial(conn, memory, "memory")
    models = {}
    for kind in ("code", "event"):
        spec, directory = semantic._spec(kind)
        models[spec.version] = sum(
            (Path(directory) / name).stat().st_size for name in (spec.model_path, "tokenizer.json")
        )
    return {
        "code": {mode: _summarize(rows, code_cases) for mode, rows in code_trials.items()},
        "memory": {mode: _summarize(rows, memory) for mode, rows in memory_trials.items()},
        "cold_code": _cold(cold_case[0], "code", cold_case[1]),
        "cold_memory": _cold(path, "memory", memory),
        "disk": disk,
        "model_bytes": models,
        "cases": {"code": code_cases, "memory": memory},
        "trials": {"code": code_trials, "memory": memory_trials},
    }


def main():
    if len(sys.argv) == 6 and sys.argv[1] == "--cold-worker":
        _cold_worker(*sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="trace-routing-") as directory:
        result = evaluate(args.fixtures, Path(directory).resolve())
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key not in ("cases", "trials")}, indent=2))


if __name__ == "__main__":
    main()
