"""Verify a complete fixed trial matrix before computing any live scores."""
from collections import Counter
import json
from pathlib import Path
from statistics import median

from research.audit.controls import ARMS
from research.audit.replay import rating, score


def clean(row):
    return bool(row["passed"] and row["exit"] == 0 and row["stop"] and not row["errors"] and not row["timed_out"])


def used(row):
    prefix = row["arm"].split("_")[0] + "_"
    return any(name.startswith(prefix) and status == "completed" for name, status, _ in row["calls"])


def verify(plan, trials):
    def key(row):
        return row["task"], row["repetition"], row["arm"]

    expected = {(c["task"], i, arm) for c in plan["controls"] if c["expected_failure"]
                for i in range(1, 4) for arm in ARMS}
    size = 264
    if plan.get("suite") == "contracts":
        from research.audit import contracts

        if plan != contracts.plan():
            raise ValueError("Unexpected contract plan")
        size = len(plan["planned"])
    if len(expected) != size or Counter(map(key, trials)) != Counter(expected):
        raise ValueError("Missing, duplicate or unexpected run")
    if [key(row) for row in trials] != [key(row) for row in plan["planned"]]:
        raise ValueError("Unexpected run order")
    sessions = [s for r in trials for s in r["sessions"]]
    if len(set(sessions)) != len(sessions) or len({r["model"] for r in trials}) != 1:
        raise ValueError("Repeated session or inconsistent model")
    limits = {r.get("max_files", 1) for r in trials}
    if len(limits) != 1 or not limits <= {1, 2, 3} or (size != 264 and 1 in limits):
        raise ValueError("Inconsistent file budget")
    limit = limits.pop()
    if limit > 1 and len({r.get("edit_protocol", "combined-v1") for r in trials}) != 1:
        raise ValueError("Mixed edit protocols")
    versions = {c["task"]: c.get("version") for c in plan["controls"]}
    prompts, shared_queries = {}, {}
    for row in trials:
        if limit > 1:
            chosen = row.get("selected")
            if (not isinstance(chosen, list) or len(set(chosen)) != len(chosen) or len(chosen) > limit
                    or not set(row["files"]) <= set(chosen) or row.get("task_version") != versions[row["task"]]
                    or "query" not in row or (size != 264 and row["passed"] and len(row["files"]) < 2)):
                raise ValueError("Invalid multi-file evidence")
        group = row["arm"], row["task"]
        if "query" in row:
            # Local runs share a prompt and sampled search within a repetition.
            group = row["task"]
            if len(row["sessions"]) != 1 or shared_queries.setdefault(
                (group, row["repetition"]), row["query"]
            ) != row["query"]:
                raise ValueError("Missing trial ID or inconsistent local query")
        if prompts.setdefault(group, row["prompt_hash"]) != row["prompt_hash"]:
            raise ValueError("Inconsistent prompts")
        if row["passed"] and (not row["files"] or row["grader"] != 0 or not row["sessions"]):
            raise ValueError("Missing evidence for passing edit")
        hits, total = row["checks"]
        if not 0 <= hits <= total or total == 0:
            raise ValueError("Invalid check counts")


def arm_metrics(trials):
    n = len(trials)
    passed = Counter(r["task"] for r in trials if r["passed"])
    return dict(n=n, max_files=trials[0].get("max_files", 1),
                multi_selected=sum(isinstance(r.get("selected"), list) and len(r["selected"]) > 1 for r in trials),
                multi_changed=sum(len(r["files"]) > 1 for r in trials),
                multi_passed=sum(len(r["files"]) > 1 and r["passed"] for r in trials),
                passes=sum(passed.values()), clean=sum(map(clean, trials)),
                all_three=sum(k == 3 for k in passed.values()),
                majority=sum(k >= 2 for k in passed.values()),
                checks=sum(r["checks"][0] for r in trials), total=sum(r["checks"][1] for r in trials),
                tool_runs=sum(map(used, trials)), timeouts=sum(r["timed_out"] for r in trials),
                errors=sum(bool(r["errors"]) for r in trials), sessions=sum(bool(r["sessions"]) for r in trials),
                median_s=median(r["seconds"] for r in trials), setup_s=median(r["setup_s"] for r in trials),
                tokens=sum(sum(r["tokens"].values()) for r in trials))


def evaluate(folder):
    def data_file(name):
        path = (folder / name).resolve(strict=True)
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError("Expected a file inside the results directory")
        return path

    folder = folder.resolve(strict=True)

    def read(name):
        return json.loads(data_file(name + ".json").read_text())

    rows = [json.loads(line) for line in data_file("graded.jsonl").read_text().splitlines()]
    verify(read("controls"), rows)
    arms = {a: arm_metrics([r for r in rows if r["arm"] == a]) for a in ARMS}
    if rows[0].get("max_files", 1) > 1:
        return dict(arms=arms, score=None, suite=read("controls").get("suite", "controls"))
    tr = arms["trace_minilm"]
    retrieval = read("balanced-after-mini")
    locations = score(retrieval["code"])
    negatives = retrieval["negative"]
    graph = read("base2")["impact"]
    memory = read("memory")["trace_minilm"]
    positive = memory["decisions"] + memory["attempts"] + memory["superseded"]
    stress = read("stress")
    languages = read("language-results")
    speed = [read("08-threads4-" + model) for model in ("minilm", "coderank")]
    if (locations["n"], len(negatives), len(graph), len(positive), len(memory["decisions"]),
            len(stress), len(languages)) != (42, 21, 8, 16, 8, 20, 10):
        raise ValueError("Incomplete non-agent evaluation")
    metrics = dict(
        patches=tr["passes"] / tr["n"], clean=tr["clean"] / tr["n"], checks=tr["checks"] / tr["total"],
        first=locations["first"] / 42, top3=locations["top3"] / 42,
        rejection=sum(r["clean_reject"] for r in negatives) / 21,
        impact=sum(r["passed"] for r in graph if not r["target"].startswith("CYCLE:")) / 7,
        cycles=sum(r["passed"] for r in graph if r["target"].startswith("CYCLE:")),
        recall=sum(bool(r["rank"]) for r in positive) / 16,
        freshness=sum(r["memory"][k] for r in stress for k in ("rapid", "unrelated")) / 40,
        isolation=sum(not r["leak"] for r in memory["decisions"]) / 8,
        languages=sum(languages.values()) / 10,
        performance=sum([speed[0]["cold"]["seconds"] < 10, speed[1]["cold"]["seconds"] < 30,
                         *(row["edit"]["seconds"] < 1 for row in speed)]) / 4,
    )
    return dict(arms=arms, inputs=metrics, score=rating(**metrics))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    directory = parser.parse_args().folder.resolve(strict=True)
    if not directory.is_relative_to(Path.cwd()) or not directory.is_dir():
        parser.error("Choose a results directory under the working directory")
    print(json.dumps(evaluate(directory), indent=2))
