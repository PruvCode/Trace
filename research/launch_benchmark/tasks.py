"""Downstream pilot: one-shot coding tasks for a local model, graded by hidden executable checks.

Run memory.py first: this reuses its seeded projects (--work). The generated code runs in a macOS sandbox
without network or file writes.
"""

import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
import sys

from common import Trace, bm25, documents, fill, load, wilson

MODEL = "qwen3:8b"
SYSTEM = "You write Python for an existing project. Reply with one Python code block that defines the requested function and nothing else."
ARMS = ("no_memory", "trace_static", "trace_minilm", "notes_decisions", "full_history_file", "bm25")
SANDBOX = "(version 1)(allow default)(deny network*)(deny file-write*)"


def ask_model(context, prompt):
    user = (f"Project context:\n{context}\n\n" if context else "") + f"Task: {prompt}"
    body = {
        "model": MODEL,
        "stream": False,
        "think": False,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
        "options": {"temperature": 0, "seed": 7, "num_ctx": 8192, "num_predict": 500},
    }
    connection = HTTPConnection("127.0.0.1", 11434, timeout=300)
    connection.request("POST", "/api/chat", json.dumps(body), {"Content-Type": "application/json"})
    return json.loads(connection.getresponse().read())


def grade(reply, checks):
    match = re.search(r"```(?:python)?\s*\n(.*?)```", reply, re.S)
    code = (match.group(1) if match else reply) + "\n" + checks + "\nprint('PASSED')\n"
    try:
        done = subprocess.run(["sandbox-exec", "-p", SANDBOX, sys.executable, "-I", "-c", code], capture_output=True, text=True,
                              timeout=10, cwd="/", env={"PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        return False, "timeout"
    return done.stdout.strip().endswith("PASSED"), (done.stderr.strip().splitlines() or [""])[-1][:160]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-python", type=Path, required=True)
    parser.add_argument("--minilm-python", type=Path, required=True)
    parser.add_argument("--minilm-home", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    data, digest = load()
    work = args.work.resolve()
    specs = {spec["name"]: spec for spec in data["projects"]}
    installs = {
        "trace_static": Trace(args.static_python, work / "home-static", work / "static"),
        "trace_minilm": Trace(args.minilm_python, args.minilm_home.resolve(), work / "minilm"),
    }
    rows, raw = [], []
    for number, task in enumerate(data["tasks"]):
        decisions, turns = documents(specs[task["project"]])
        contexts = {
            "no_memory": "",
            "notes_decisions": "\n".join(decisions),
            "full_history_file": "\n\n".join(decisions + turns),
            "bm25": fill(bm25(decisions + turns, task["prompt"])),
        }
        for name, trace in installs.items():
            folder = trace.copy(trace.work / "base" / task["project"], trace.work / "task" / task["id"])
            contexts[name] = trace.hook(folder, "UserPromptSubmit", "task-chat", "task", task["prompt"])[0]
        for arm in ARMS[number % len(ARMS):] + ARMS[: number % len(ARMS)]:
            answer = ask_model(contexts[arm], task["prompt"])
            reply = answer["message"]["content"]
            passed, error = grade(reply, task["checks"])
            rows.append({"task": task["id"], "needs_memory": task["needs_memory"], "arm": arm, "passed": passed, "error": error,
                         "input_tokens": answer["prompt_eval_count"], "output_tokens": answer["eval_count"],
                         "seconds": round(answer["total_duration"] / 1e9, 1)})
            raw.append({**rows[-1], "context": contexts[arm], "reply": reply})
            print(rows[-1], flush=True)
    summary = {}
    for arm in ARMS:
        mine = [row for row in rows if row["arm"] == arm]
        need = [row for row in mine if row["needs_memory"]]
        wins, total = sum(r["passed"] for r in need), sum(r["input_tokens"] + r["output_tokens"] for r in need)
        summary[arm] = {
            "memory_tasks_passed": wins, "memory_tasks": len(need), "ci95": wilson(wins, len(need)),
            "control_tasks_passed": sum(r["passed"] for r in mine if not r["needs_memory"]), "control_tasks": len(mine) - len(need),
            "tokens_all_memory_tasks": total, "tokens_per_success_including_failures": round(total / wins) if wins else None,
        }
    result = {"scenarios_sha256": digest, "model": MODEL, "digest_note": "Ollama tag qwen3:8b, thinking off, temperature 0, one run each",
              "token_note": "Ollama prompt_eval_count + eval_count", "summary": summary, "rows": rows}
    (Path(__file__).parent / "results" / "tasks.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    (work / "tasks_raw.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
