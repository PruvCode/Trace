"""Structural arms: definitions and callers on two real packages and one small trap repository."""

import argparse
import ast
from collections import Counter
import json
from pathlib import Path
import random
import re
import shutil
import subprocess
from time import perf_counter

import tiktoken

from common import HERE, Trace, load, percentile, wilson

BUILTIN = {name for kind in (str, list, dict, set, bytes) for name in dir(kind)}
ENCODER = tiktoken.get_encoding("o200k_base")


def python_truth(root):
    """Name-based truth from ast: definitions, and the line range of every call that names the function."""
    definitions, calls = {}, {}
    for path in sorted(root.rglob("*.py")):
        name = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                definitions.setdefault(node.name, []).append((name, node.lineno))
            elif isinstance(node, ast.Call):
                target = getattr(node.func, "attr", getattr(node.func, "id", None))
                if target:
                    calls.setdefault(target, set()).add((name, node.lineno, node.func.end_lineno))
    return definitions, calls


def cases(data, roots):
    spec, out = data["structural"], []
    for row in spec["mini_callers"]:
        gold = []
        for file, snippet in row["gold"]:
            lines = (roots["mini"] / file).read_text(encoding="utf-8").splitlines()
            line = next(i for i, text in enumerate(lines, 1) if snippet in text)
            gold.append((file, line, line))
        out.append({"id": row["id"], "repo": "mini", "kind": "callers", "symbol": row["symbol"], "file": row.get("file"), "gold": gold})
    auto = spec["auto"]
    rng = random.Random(auto["seed"])
    for package in auto["packages"]:
        definitions, calls = python_truth(roots[package])
        unique = sorted(n for n, where in definitions.items()
                        if len(where) == 1 and len(n) >= 8 and not n.startswith("__") and n not in BUILTIN)
        called = [n for n in unique if 2 <= len(calls.get(n, ())) <= 15]
        for kind, names in (("callers", rng.sample(called, auto["callers_per_package"])),
                            ("definition", rng.sample(unique, auto["definitions_per_package"]))):
            for name in names:
                gold = sorted(calls[name]) if kind == "callers" else [(f, n, n) for f, n in definitions[name]]
                out.append({"id": f"{package}-{kind}-{name}", "repo": package, "kind": kind, "symbol": name, "file": None, "gold": gold})
    return out


def compare(case, reported):
    hit = [any(f == file and low <= n <= high for f, n in reported) for file, low, high in case["gold"]]
    good = [any(f == file and low <= n <= high for file, low, high in case["gold"]) for f, n in reported]
    return {"gold": len(hit), "found": sum(hit), "reported": len(good), "wrong": len(good) - sum(good), "exact": all(hit) and all(good)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-python", type=Path, required=True)
    parser.add_argument("--graphify", type=Path, required=True)
    parser.add_argument("--packages", type=Path, required=True, help="site-packages with starlette and click")
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    data, digest = load()
    work = args.work.resolve()
    shutil.rmtree(work, ignore_errors=True)
    (work / "home").mkdir(parents=True)
    trace = Trace(args.static_python, work / "home", work)
    roots, setup = {}, {}
    sources = {"mini": HERE / "mini_repo", **{name: args.packages / name for name in data["structural"]["auto"]["packages"]}}
    for name, source in sources.items():
        for tool in ("trace", "graphify"):
            target = work / tool / name
            shutil.copytree(source, target if name == "mini" else target / "src" / name, ignore=shutil.ignore_patterns("__pycache__"))
            start = perf_counter()
            if tool == "trace":
                trace.cli(target, "init")
                trace.cli(target, "index")
            else:
                trace.run([str(args.graphify), "update", "."], target)
            setup[f"{tool}_{name}_ms"] = round((perf_counter() - start) * 1000)
        roots[name] = work / "trace" / name

    def run_trace(case):
        if case["kind"] == "definition":
            text, ms = trace.cli(roots[case["repo"]], "find", case["symbol"], check=False)
        else:
            text, ms = trace.cli(roots[case["repo"]], "callers", case["symbol"], "--limit", "50", check=False)
            if text.startswith("Several") and case["file"]:  # the tool asks for a second call with an ID
                chosen = next(line.split()[-1] for line in text.splitlines() if f"({case['file']}:" in line)
                more, extra = trace.cli(roots[case["repo"]], "callers", chosen, "--limit", "50", check=False)
                text, ms = text + more, ms + extra
        rows = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
        sure = {(row["file"], row["line"]) for row in rows}
        maybe = {(f, int(n)) for f, n in re.findall(r"^  (\S+?):(\d+)  ", text, re.M)} if case["kind"] == "callers" else set()
        return text, ms, sure, sure | maybe

    def run_graphify(case):
        root = work / "graphify" / case["repo"]
        symbol = f"{case['file']}:{case['symbol']}" if case["file"] else case["symbol"]
        verb = "def" if case["kind"] == "definition" else "callers"
        start = perf_counter()
        done = subprocess.run([str(args.graphify), verb, symbol], cwd=root, env=trace.env, capture_output=True, text=True)
        text = done.stdout + done.stderr
        ms = (perf_counter() - start) * 1000
        rows = {(f, int(n)) for f, n in re.findall(r"^(\S+?):(\d+)  ", text, re.M)}
        return text, ms, rows, rows

    def run_grep(case):
        name = case["symbol"].split(".")[-1]
        pattern = rf"(def|class|function) +{name}\b" if case["kind"] == "definition" else rf"\b{name}\b"
        start = perf_counter()
        text = subprocess.run(["/usr/bin/grep", "-rnE", "--include=*.py", "--include=*.ts", pattern, "."], cwd=roots[case["repo"]],
                              capture_output=True, text=True).stdout.replace("./", "")
        ms = (perf_counter() - start) * 1000
        rows = {(f, int(n)) for f, n in re.findall(r"^(\S+?):(\d+):", text, re.M)}
        return text, ms, rows, rows

    rows = []
    for case in cases(data, roots):
        for arm, run in (("trace", run_trace), ("graphify", run_graphify), ("grep", run_grep)):
            text, ms, sure, wide = run(case)
            row = {"id": case["id"], "kind": case["kind"], "arm": arm, **compare(case, sure), "tokens": len(ENCODER.encode(text)), "ms": round(ms)}
            row["found_with_possible_matches"] = compare(case, wide)["found"]
            row["missed"] = [f"{f}:{n}" for f, n, high in case["gold"] if not any(f == g and n <= m <= high for g, m in sure)]
            rows.append(row)
    summary = {}
    for arm in ("trace", "graphify", "grep"):
        for kind in ("callers", "definition"):
            mine = [row for row in rows if row["arm"] == arm and row["kind"] == kind]
            total = Counter()
            for row in mine:
                total.update({k: row[k] for k in ("gold", "found", "reported", "wrong", "exact", "found_with_possible_matches", "tokens")})
            summary[f"{arm}_{kind}"] = {
                "cases": len(mine), **total, "exact_ci95": wilson(total["exact"], len(mine)),
                "site_recall_ci95": wilson(total["found"], total["gold"]),
                "median_ms": percentile([row["ms"] for row in mine], 0.5), "p95_ms": percentile([row["ms"] for row in mine], 0.95),
            }
    result = {"scenarios_sha256": digest, "setup_ms": setup, "summary": summary, "rows": rows}
    (HERE / "results" / "structural.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"setup": setup, "summary": summary}, indent=1))


if __name__ == "__main__":
    main()
