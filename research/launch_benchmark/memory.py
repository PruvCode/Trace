"""Memory arms: what each one puts in front of the model for every frozen question."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
import subprocess
import time

import tiktoken

from common import HERE, SCENARIOS, MiniLM, Trace, bm25, documents, fill, found, load, percentile, wilson

NEGATIVE = ("negative_offtopic", "negative_near")


def plain_arms(spec, question, model):
    decisions, turns = documents(spec)
    docs = decisions + turns
    ranked, near = bm25(docs, question), model.search(docs, question)
    return {
        "no_memory": "",
        "notes_decisions": "\n".join(decisions),
        "full_history_file": "\n\n".join(docs),
        "bm25": fill(ranked),
        "bm25_top3": fill(ranked, 3),
        "minilm_only": fill(near),
        "minilm_only_top3": fill(near, 3),
    }


def score(row, text, earlier=""):
    result = {
        "id": row["id"],
        "project": row["project"],
        "category": row["category"],
        "chars": len(text),
        "tokens": len(ENCODER.encode(text, disallowed_special=())),
    }
    if row["category"] in NEGATIVE:
        return {**result, "injected": bool(text.strip())}
    result["hit"] = found(text, row["gold"])
    if earlier:
        result["hit_in_chat"] = found(earlier + text, row["gold"])
    if row["stale"]:
        result["stale_shown"] = any(s.lower() in text.lower() for s in row["stale"])
    return result


def summary(rows):
    out = {}
    for category in dict.fromkeys(row["category"] for row in rows):
        group = [row for row in rows if row["category"] == category]
        key = "injected" if category in NEGATIVE else "hit"
        hits = sum(row[key] for row in group)
        out[category] = {key: hits, "n": len(group), "ci95": wilson(hits, len(group))}
        if "hit_in_chat" in group[0]:
            out[category]["hit_in_chat"] = sum(row["hit_in_chat"] for row in group)
        if "stale_shown" in group[0]:
            out[category]["stale_shown"] = sum(row["stale_shown"] for row in group)
    asked = [row for row in rows if row["category"] not in NEGATIVE]
    hits = sum(row["hit"] for row in asked)
    out["all_positive"] = {"hit": hits, "n": len(asked), "ci95": wilson(hits, len(asked))}
    out["tokens_per_positive_question"] = {
        "median": statistics.median(row["tokens"] for row in asked),
        "p95": percentile([row["tokens"] for row in asked], 0.95),
        "max_chars": max(row["chars"] for row in rows),
    }
    return out


def settle(folder):
    """MiniLM embeds new messages in the background after each reply. Wait for those runs before copying."""
    while subprocess.run(["pgrep", "-f", f"memory.semantic {folder}"], capture_output=True).returncode == 0:
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-python", type=Path, required=True)
    parser.add_argument("--minilm-python", type=Path, required=True, help="Python of a runtime laid out by bootstrap --minilm")
    parser.add_argument("--keyword-python", type=Path, required=True, help="TRACE without word vectors or a model")
    parser.add_argument("--minilm-model", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--minilm-home", type=Path, required=True, help="scratch HOME whose .trace-memory holds the model")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS)
    parser.add_argument("--out", type=Path, default=HERE / "results" / "memory.json", help="must not exist yet")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out.name} exists. Choose another --out so earlier results are kept.")
    data, digest = load(args.scenarios)
    work = args.work.resolve()
    specs = {spec["name"]: spec for spec in data["projects"]}
    (work / "home-static").mkdir(parents=True, exist_ok=True)
    installs = {
        "trace_static": Trace(args.static_python, work / "home-static", work / "static"),
        "trace_minilm": Trace(args.minilm_python, args.minilm_home.resolve(), work / "minilm"),
        "trace_keyword": Trace(args.keyword_python, work / "home-static", work / "keyword"),
    }
    pool = ThreadPoolExecutor(args.jobs)
    list(pool.map(lambda job: job[1].seed(specs[job[2]], job[1].work / "base" / job[2]),
                  [(name, trace, spec) for name, trace in installs.items() for spec in specs]))
    settle(installs["trace_minilm"].work / "base")

    def ask(name, row, project):
        trace = installs[name]
        folder = trace.copy(trace.work / "base" / project, trace.work / "ask" / row["id"])
        session = "fresh-chat"
        earlier = "".join(
            trace.turn(folder, session, i, user, reply) + "\n" for i, (user, reply) in enumerate(row.get("prior_turns", []))
        )
        text, _ = trace.hook(folder, "UserPromptSubmit", session, "question", row["question"])
        return text, earlier

    contexts, rows = {}, {}
    model = MiniLM(args.minilm_model)
    for name in installs:
        answers = list(pool.map(lambda row, name=name: ask(name, row, row["project"]), data["questions"]))
        rows[name] = [score(row, *answer) for row, answer in zip(data["questions"], answers, strict=True)]
        contexts[name] = {row["id"]: "\n".join(answer[::-1]) for row, answer in zip(data["questions"], answers, strict=True)}
    # Diagnostic: the search an agent can call itself, on the same store as trace_static.
    search = installs["trace_static"]
    found_by_search = pool.map(
        lambda row: search.cli(search.work / "base" / row["project"], "context", row["question"], "--limit", "4")[0], data["questions"]
    )
    for row, text in zip(data["questions"], found_by_search, strict=True):
        text = "" if "No relevant memory found" in text else text
        rows.setdefault("trace_static_explicit_search", []).append(score(row, text))
        contexts.setdefault("trace_static_explicit_search", {})[row["id"]] = text
    for row in data["questions"]:
        for name, text in plain_arms(specs[row["project"]], row["question"], model).items():
            rows.setdefault(name, []).append(score(row, text))
            contexts.setdefault(name, {})[row["id"]] = text

    isolation = {}
    texts = {n: [*s["decisions"], *(t for chat in s["sessions"] for pair in chat for t in pair if len(t) > 40)] for n, s in specs.items()}
    for name in installs:
        asked = list(pool.map(lambda row, name=name: ask(name, row, row["asked_in"])[0], data["isolation"]))
        leaks = [r["id"] for r, text in zip(data["isolation"], asked, strict=True)
                 if found(text, r["forbidden"]) or any(t in text for t in texts[r["owner"]])]
        other = [r["id"] for r in data["questions"]
                 if any(t in contexts[name][r["id"]] for n in specs if n != r["project"] for t in texts[n])]
        isolation[name] = {"n": len(asked), "leaks": leaks, "leaks_in_other_questions": other, "other_n": len(data["questions"])}

    latency = {}
    for name, trace in installs.items():  # one at a time, nothing else running from this script
        values = []
        for row in data["questions"][::2]:
            folder = trace.copy(trace.work / "base" / row["project"], trace.work / "time" / row["id"])
            values.append(trace.hook(folder, "UserPromptSubmit", "timing", "q", row["question"])[1])
        latency[name] = {"n": len(values), "median_ms": round(statistics.median(values)), "p95_ms": round(percentile(values, 0.95)),
                         "max_ms": round(max(values))}
    result = {
        "scenarios_sha256": digest,
        "tokenizer": "tiktoken o200k_base (reference count, not the tokens a provider bills)",
        "summary": {name: summary(group) for name, group in rows.items()},
        "isolation": isolation,
        "hook_latency_including_process_start": latency,
        "rows": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1).replace(str(work), "<work>") + "\n", encoding="utf-8")
    (work / "contexts.json").write_text(json.dumps(contexts, indent=1), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("summary", "isolation", "hook_latency_including_process_start")}, indent=1))


ENCODER = tiktoken.get_encoding("o200k_base")
if __name__ == "__main__":
    main()
