"""Replay a local code-location corpus against fresh, disposable TRACE indexes."""
import argparse
import hashlib
import json
import re
import shutil
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from memory import change_impact, lookup, semantic, store
from trace_memory.project import init_project


def distinct(rows):
    seen = {}
    result = []
    for row in rows:
        key = row["repo"], " ".join(row["query"].split())
        expected = row["file"], row["line"]
        if key not in seen:
            seen[key] = expected
            result.append(row)
        elif seen[key] != expected:
            raise ValueError(f"Conflicting labels for {key}")
    return result


def holdout(corpus, references):
    """Keep held-out questions separate from tuning inputs and exact lookups."""
    def key(row):
        return tuple(re.findall(r"\w+", row["query"].casefold()))

    previous = {key(row) for ref in references for section in ("code", "negative") for row in ref.get(section, [])}
    if not corpus["code"] or any(row["kind"] != "discover" for row in corpus["code"]):
        raise ValueError("Held-out sets require discovery questions only")
    repos = {row["repo"] for row in corpus["code"]}
    seen = set()
    for row in corpus["code"] + corpus.get("negative", []):
        words = key(row)
        if len(words) < 2 or "::" in row["query"] or row["repo"] not in repos:
            raise ValueError("Expected a question for an evaluated repository")
        if words in previous or (row["repo"], words) in seen:
            raise ValueError("Reused question in held-out evaluation")
        seen.add((row["repo"], words))
    return hashlib.sha256(json.dumps(corpus, sort_keys=True).encode()).hexdigest()


def score(rows):
    cases = distinct(rows)
    ranks = [next((i for i, (file, start, end) in enumerate(row["hits"][:3], 1)
                   if file == row["file"] and start <= row["line"] <= end), None) for row in cases]
    return dict(n=len(cases), first=ranks.count(1), top3=sum(bool(r) for r in ranks),
                mrr3=round(sum(1 / r for r in ranks if r) / len(cases), 4))


def rating(*, patches, clean, checks, first, top3, rejection, impact, cycles, recall, freshness, isolation,
           languages, performance):
    """All inputs are fractions on the same frozen evaluation set. Missing data must stay missing."""
    if any(v is None for v in locals().values()):
        return None
    if any(not 0 <= v <= 1 for v in locals().values()):
        raise ValueError("Expected fractions between zero and one")
    return round(1.5 * patches + clean + checks + first + top3 + .5 * rejection +
                 impact + .5 * cycles + .75 * recall + .5 * freshness + .25 * isolation +
                 .5 * languages + .5 * performance, 3)


def run(corpus, fixtures, vectors=False, allow_unindexed=False):
    result = dict(code=[], impact=[], negative=[], index={})
    with TemporaryDirectory() as directory:
        for name in sorted({x["repo"] for x in corpus["code"]}):
            if Path(name).name != name or name in (".", ".."):
                raise ValueError("Invalid fixture name")
            src = fixtures / name
            if not src.exists():
                src = fixtures / "oss" / name
            root = Path(directory).resolve() / name
            shutil.copytree(src, root, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".agent-memory"))
            start = perf_counter()
            init_project(root)
            with closing(store.connect(root / ".agent-memory/memory.db")) as conn:
                stats = (semantic.rebuild if vectors else lookup.rebuild_terms)(conn, root)
                if not stats["code"] and not allow_unindexed:
                    raise RuntimeError(f"Missing code index for {name}")
                result["index"][name] = {**stats, "seconds": perf_counter() - start}
                conn.execute("BEGIN")
                for row in corpus["code"] + corpus.get("negative", []):
                    if row["repo"] != name:
                        continue
                    query = row["query"]
                    args = {"symbols": [query]} if row.get("kind") == "exact" else {"query": query}
                    start = perf_counter()
                    text = lookup.lookup(conn, root, **args, mode="auto" if vectors else "lexical")
                    ms = 1000 * (perf_counter() - start)
                    cards = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
                    hits = [[c["file"], *c["lines"]] for c in cards if "lines" in c][:3]
                    if "line" in row:
                        result["code"].append({k: row[k] for k in ("repo", "query", "file", "line", "kind")}
                                              | {"hits": hits, "ms": ms})
                    else:
                        clean = bool(cards) and all(c.get("status") == "not_found" for c in cards)
                        result["negative"].append(dict(repo=name, query=query, clean_reject=clean))
                for row in corpus.get("impact", []):
                    if row["repo"] != name:
                        continue
                    target = row["target"]
                    if target.startswith("CYCLE:"):
                        groups = getattr(change_impact, "cycles", lambda _: {"groups": []})(conn)["groups"]
                        paths = next((g for g in groups if target[6:] in g), [])
                    else:
                        data = change_impact.query(conn, target, depth=3, limit=15)
                        paths = [r["path"] for r in data["affected"]]
                    result["impact"].append(dict(repo=name, target=target, paths=paths,
                                                 passed=set(row["expected"]) <= set(paths)))
    result["score"] = score(result["code"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--allow-unindexed", action="store_true", help="count unsupported repositories as misses")
    parser.add_argument("--vectors", action="store_true")
    parser.add_argument("--held-out-from", action="append", type=Path, help="prior question set (repeatable)")
    args = parser.parse_args()
    corpus = json.loads(args.cases.read_text())
    digest = holdout(corpus, [json.loads(p.read_text()) for p in args.held_out_from]) if args.held_out_from else None
    result = run(corpus, args.fixtures, args.vectors, args.allow_unindexed)
    if digest:
        result["held_out_sha256"] = digest
    args.output.write_text(json.dumps(result, indent=2))
    print(result["score"], sum(x["passed"] for x in result["impact"]),
          sum(x["clean_reject"] for x in result["negative"]))
