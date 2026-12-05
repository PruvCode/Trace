"""Run frozen shared code-lookup cases against TRACE and an isolated Scubiee."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
from time import perf_counter
from urllib.parse import urlsplit
from unittest.mock import patch

MANIFEST = Path(__file__).with_name("cases.json")
LIMIT = 3
CHAR_BUDGET = 4200
_SCOOBY_EXACT = re.compile(r"^-- (.+?)::.+?\s+\(lines (\d+)-(\d+)\) --$", re.M)
_SCOOBY_FIND = re.compile(r"^\d+\. (.+?):(\d+)-(\d+)\s+", re.M)
_NATIVE_STOP = set("the with where does can when that while what before from this after of on and a an to".split())


def scubiee_worker():
    package_directory = Path(os.environ["TRACE_SCUBIEE_PACKAGES"]).resolve()
    sys.path.insert(0, str(package_directory))
    from pipeline.map_v3_server import tool_map

    requests = json.load(sys.stdin)
    results = []
    for args in requests:
        t0 = perf_counter()
        text = tool_map(args)
        results.append({"text": text, "ms": (perf_counter() - t0) * 1000})
    print(json.dumps(results))


def _git_head(repo):
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def _fixture(repo, spec):
    cases = []
    for kind in ("exact", "discover"):
        for query, file, marker in spec[kind]:
            path = spec["base"] + file
            lines = (repo / path).read_text(encoding="utf-8").splitlines()
            expected = [i for i, line in enumerate(lines, 1) if marker in line]
            if len(expected) != 1:
                raise ValueError(f"{path}: marker {marker!r} matched {expected}")
            if kind == "exact" and "::" in query:
                query = spec["base"] + query
            cases.append({"kind": kind, "query": query, "file": path, "line": expected[0]})
    return cases


def _score(cases, answers, decode):
    results = []
    for case, answer in zip(cases, answers, strict=True):
        spots = decode(case, answer["text"])[:LIMIT]
        rank = next(
            (
                i
                for i, (path, first, last) in enumerate(spots, 1)
                if path == case["file"] and first <= case["line"] <= last
            ),
            None,
        )
        results.append({**case, **answer, "rank": rank, "result_chars": len(answer["text"]), "locations": spots})
    return results


def _decode_scubiee(case, text):
    pattern = _SCOOBY_EXACT if case["kind"] == "exact" else _SCOOBY_FIND
    return [(path, int(first), int(last)) for path, first, last in pattern.findall(text)]


def _decode_trace(_case, text):
    cards = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    return [(row["file"], *row["lines"]) for row in cards if "file" in row]


def _decode_locations(_case, text):
    return json.loads(text)


def _timed(function, cases):
    results = []
    for case in cases:
        start = perf_counter()
        text = function(case)
        results.append({"ms": (perf_counter() - start) * 1000, "text": text})
    return results


def _prior_trace(conn, case):
    from memory import entity_graph, store

    if case["kind"] == "exact":
        # Use the prior graph's exact ID/name interface and path qualification.
        query = case["query"].replace("::", ".")
        result = entity_graph.callers(conn, query, limit=LIMIT)
        rows = [result["target"]] if result["status"] == "ok" else result.get("matches", [])
        locations = [(row["path"], row["line"], row["line"]) for row in rows]
    else:
        found = store.search_symbols(conn, case["query"], limit=LIMIT)
        locations = [(row["file"], row["line"], row["line"]) for row in found]
    return json.dumps(locations[:LIMIT])


def _native(repo, base, case):
    scope = base
    query = case["query"]
    if case["kind"] == "exact":
        qualified_file, separator, symbol = query.partition("::")
        scope = qualified_file if separator else base
        name = re.escape((symbol if separator else query).split(".")[-1])
        pattern = rf"\b(def|function|const|class)\s+{name}\b"
    else:
        words = set(re.findall(r"[a-zA-Z]{3,}", query.lower())) - _NATIVE_STOP
        pattern = "|".join(sorted(words))
    result = subprocess.run(
        ["rg", "-n", "-i", "--with-filename", "--", pattern, scope], cwd=repo, capture_output=True, text=True
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr)
    hits = [line.split(":", 2) for line in result.stdout.splitlines()]
    if case["kind"] == "discover":
        hits.sort(key=lambda row: -len(set(re.findall(r"[a-zA-Z]{3,}", row[2].lower())) & words))
    return json.dumps([(file, int(line), int(line)) for file, line, _ in hits[:LIMIT]])


def _scubiee(args, repo, cases):
    requests = [
        {"config": "focus", "names": [case["query"]], "budget_chars": CHAR_BUDGET}
        if case["kind"] == "exact"
        else {"config": "find", "query": case["query"], "k": LIMIT, "budget_chars": CHAR_BUDGET}
        for case in cases
    ]
    venv = args.scubiee_venv.resolve()
    platform_packages = "Lib" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}"
    packages = (venv / platform_packages / "site-packages").resolve()
    if not (venv / "pyvenv.cfg").is_file() or not packages.is_relative_to(venv):
        raise ValueError("Pass an isolated Scubiee virtual environment.")
    if not (packages / "pipeline" / "map_v3_server.py").is_file():
        raise ValueError("Install Scubiee into a virtual environment using the same Python version as this runner.")
    env = {
        **os.environ,
        "CTX_REPO": str(repo),
        "MINI_REPO": str(repo),
        "HOME": str(args.scubiee_home),
        "CTX_HOME": str(args.scubiee_home / ".scubiee"),
        "FASTEMBED_CACHE": str(args.scubiee_home / "models"),
        "CTX_ENGINE_URL": args.engine_url,
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "NO_PROXY": "127.0.0.1,localhost",
        "TRACE_SCUBIEE_PACKAGES": str(packages),
    }
    run = subprocess.run(
        [sys.executable, "-I", "-S", str(Path(__file__).resolve()), "--scubiee-worker"],
        cwd=repo,
        env=env,
        input=json.dumps(requests),
        capture_output=True,
        text=True,
        timeout=180,
    )
    if run.returncode:
        raise RuntimeError(run.stderr)
    answers = json.loads(run.stdout)
    for answer in answers:
        if "dense_embed_required" in answer["text"] or "engine /" in answer["text"]:
            raise RuntimeError(f"Scubiee engine failed: {answer['text']}")
    return answers


def benchmark(args):
    from memory import lookup, semantic, store
    from trace_memory import project

    url = urlsplit(args.engine_url)
    if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost", "::1") or url.username:
        raise ValueError("Scubiee engine must be a local HTTP endpoint.")
    semantic._model("code")
    results = {}
    for name, spec in json.loads(args.manifest.read_text()).items():
        root = (args.fixtures / name).resolve()
        other = (args.scubiee_fixtures / name).resolve()
        for repo in (root, other):
            if _git_head(repo) != spec["commit"]:
                raise ValueError(f"{repo} must be checked out at {spec['commit']}")
            if subprocess.check_output(["git", "-C", str(repo), "diff", "--name-only", "HEAD", "--", spec["base"]]):
                raise ValueError(f"{repo} has changes to the fixture source")
        cases = _fixture(root, spec)
        project.init_project(root)
        t0 = perf_counter()
        with closing(store.connect(project.db_path(root))) as conn:
            indexed = semantic.rebuild(conn, root)
            index_ms = (perf_counter() - t0) * 1000

            def trace(case, use_semantic):
                if case["kind"] == "exact":
                    return lookup.lookup(conn, root, symbols=[case["query"]], semantic=use_semantic)
                return lookup.lookup(conn, root, query=case["query"], semantic=use_semantic)

            with patch.object(lookup, "body_nodes", return_value=[]):
                compact = _score(cases, _timed(lambda case: trace(case, False), cases), _decode_trace)
            results[name] = {
                "semantic_index": {**indexed, "ms": index_ms},
                "native_grep": _score(
                    cases, _timed(lambda case: _native(root, spec["base"], case), cases), _decode_locations
                ),
                "prior_trace": _score(cases, _timed(lambda case: _prior_trace(conn, case), cases), _decode_locations),
                "compact_trace": compact,
                "indexed_lexical": _score(cases, _timed(lambda case: trace(case, False), cases), _decode_trace),
                "hybrid_trace": _score(cases, _timed(lambda case: trace(case, True), cases), _decode_trace),
                "scubiee": _score(cases, _scubiee(args, other, cases), _decode_scubiee),
            }
    return results


def summary(results):
    arms = "native_grep", "prior_trace", "compact_trace", "indexed_lexical", "hybrid_trace", "scubiee"
    for arm in arms:
        cases = [case for repo in results.values() for case in repo[arm]]
        exact = [case for case in cases if case["kind"] == "exact"]
        discover = [case for case in cases if case["kind"] == "discover"]
        latencies = sorted(case["ms"] for case in cases)
        print(
            f"{arm:15} pass {sum(case['rank'] is not None for case in cases)}/{len(cases)}"
            f" | exact {sum(case['rank'] is not None for case in exact)}/{len(exact)}"
            f" | discover {sum(case['rank'] is not None for case in discover)}/{len(discover)}"
            f" | top 1 {sum(case['rank'] == 1 for case in cases)}/{len(cases)}"
            f" | p50 {statistics.median(latencies):.1f} ms | median {statistics.median(c['result_chars'] for c in cases):.0f} chars"
        )
    pairs = [
        (trace, other)
        for repo in results.values()
        for trace, other in zip(repo["hybrid_trace"], repo["scubiee"], strict=True)
    ]
    print("TRACE-only passes:", sum(t["rank"] is not None and s["rank"] is None for t, s in pairs))
    print("Scubiee-only passes:", sum(t["rank"] is None and s["rank"] is not None for t, s in pairs))


def main():
    if sys.argv[1:] == ["--scubiee-worker"]:
        scubiee_worker()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--scubiee-fixtures", type=Path, required=True)
    parser.add_argument("--scubiee-venv", type=Path, required=True)
    parser.add_argument("--scubiee-home", type=Path, required=True)
    parser.add_argument("--engine-url", default="http://127.0.0.1:18765")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    results = benchmark(args)
    report = {"manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(), "cases": results}
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary(results)


if __name__ == "__main__":
    main()
