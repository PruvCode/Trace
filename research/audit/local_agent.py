"""Live, local search/read/edit trials with one MLX coding model and actual MCP calls."""
import argparse
import asyncio
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from benchmark import loader, workspace
from research.audit.live import SOURCE, configure, engine, ensure_service, grade, isolated
from research.audit.mlx_worker import WEIGHTS

MODEL = "mlx-community/Qwen2.5-Coder-3B-Instruct-4bit@3dd939c621c08e5753d5b89f35a2642cd83b98ca"
NAMES = {"native": "grep", "graphify": "query_graph", "trace_minilm": "lookup_code", "scubiee": "map"}


@contextmanager
def worker(model):
    script = Path(__file__).resolve().with_name("mlx_worker.py")
    with subprocess.Popen([sys.executable, "-I", str(script)], cwd=model,
                          env=dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONPATH=""),
                          text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        if json.loads(proc.stdout.readline()).get("ready") != WEIGHTS:
            raise RuntimeError("Model unavailable")

        def generate(prompts, seed, limit):
            msg = dict(prompts=prompts, seed=seed, max_tokens=limit)
            print(json.dumps(msg), file=proc.stdin, flush=True)
            answer = json.loads(proc.stdout.readline())
            if len(answer) != len(prompts):
                raise RuntimeError("Partial model batch")
            return answer

        try:
            yield generate
        finally:
            proc.stdin.close()


def search_args(arm, query):
    if arm == "trace_minilm":
        return dict(query=query)
    if arm == "graphify":
        return dict(question=query, depth=2, token_budget=500)
    return dict(config="find", query=query)


async def search(arm, root, cfg, env, queries, files):
    if arm == "native":
        return [("\n".join(f"{name}:{i}: {line}" for name, code in files.items()
                          for i, line in enumerate(code.splitlines(), 1) if q.lower() in line.lower()), False)
                for q in queries]
    command = next(iter(cfg["mcp"].values()))["command"]
    params = StdioServerParameters(command=command[0], args=command[1:], env=env, cwd=root)
    results = []
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        if NAMES[arm] not in [t.name for t in (await client.list_tools()).tools]:
            raise RuntimeError(f"Missing tool for {arm}")
        for query in queries:
            result = await asyncio.wait_for(client.call_tool(NAMES[arm], search_args(arm, query)), timeout=60)
            text = "\n".join(part.text for part in result.content if part.type == "text")
            results.append((text.replace(str(root), "."), bool(result.is_error or "map find failed:" in text)))
    return results


def model_file(answer, files):
    names = [p for p in files if p in answer]
    if len(names) == 1:
        return names[0]
    simple = [p for p in files if Path(p).name in answer]
    return simple[0] if len(simple) == 1 else None


def completion(text):
    block = re.search(r"```(?:python|py)?[ \t]*\n(.*?)```", text, re.S | re.I)
    return (block[1] if block else text).strip() + "\n"


def digest(text):
    return sha256(text.encode()).hexdigest()


def run_batch(args, generate, rows, control, number):
    task = loader.load_task(SOURCE / "tasks" / rows[0]["task"], SOURCE)
    if task.task_version != control["version"] or task.base_commit != control["commit"]:
        raise ValueError("Task version mismatch")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        clean = workspace.create_workspace(SOURCE / task.fixture, task.base_commit, folder / "clean")
        src = folder / "source"
        shutil.copytree(clean, src, ignore=shutil.ignore_patterns(".git", "tests", "test_*", "__pycache__"))
        files = {p.relative_to(src).as_posix(): p.read_text() for p in sorted(src.rglob("*.py")) if p.stat().st_size}
        prompt = task.prompt
        if task.preseed:
            prompt += "\nPrior project notes (may be stale): " + json.dumps(task.preseed, sort_keys=True)
        prompt += "\nAvailable Python files:\n" + "\n".join(files)
        query_prompt = prompt + "\nWhat single code identifier or short phrase should we search for first? Output only the search query."
        seed = 20261212 + number * 3
        t = monotonic()
        queries = generate([query_prompt] * 3, seed, 32)
        query_time = monotonic() - t
        terms = [r["text"].strip().split("\n")[0].strip(" '\"`")[:120] for r in queries]
        if not all(terms):
            raise ValueError("Empty query")
        contexts, times, setup = {}, {}, {}
        for arm in dict.fromkeys(r["arm"] for r in rows):
            start = monotonic()
            root = folder / arm
            shutil.copytree(src, root)
            env = isolated(folder / (arm + "-home"))
            # Scubiee can shut down after the last MCP client disconnects.
            # Use a separate engine for every fixture, including its own cache.
            for attempt in range(1, 5):
                if attempt > 1:
                    sleep(attempt)
                    root = folder / (arm + str(attempt))
                    shutil.copytree(src, root)
                    env = isolated(folder / (arm + "-home" + str(attempt)))
                with engine(args.base) if arm == "scubiee" else nullcontext({}) as aux:
                    try:
                        cfg, _ = configure(args.base, aux, root, env, arm)
                    except subprocess.CalledProcessError as exc:
                        if arm != "scubiee" or attempt == 4:
                            raise
                        print("index unavailable", number, attempt, exc.stderr.decode(errors="replace")[-250:], flush=True)
                        continue
                    with ensure_service(args.base, aux) if arm == "scubiee" else nullcontext():
                        setup[arm] = monotonic() - start
                        read = monotonic()
                        contexts[arm] = asyncio.run(search(arm, root, cfg, env, terms, files))
                        times[arm] = (monotonic() - read) / 3
                if not any("engine not running" in text for text, _ in contexts[arm]):
                    break
                print("transport disconnect", number, arm, attempt, flush=True)
            else:
                raise RuntimeError("Disconnected engine. Resume at current task boundary.")
        rounds = [(r["arm"], r["repetition"] - 1) for r in rows]
        contexts_in = [contexts[a][i][0][:1200] for a, i in rounds]
        select = [prompt + "\nSearch for " + terms[i] + " returned the following data:\n" + text +
                  "\nChoose the Python file to change. Reply with ONLY one relative filename from the list."
                  for (a, i), text in zip(rounds, contexts_in, strict=True)]
        t = monotonic()
        decisions = generate(select, seed + 1, 40)
        chosen = [model_file(r["text"], files) for r in decisions]
        edit = [s + "\nChosen file: " + str(f) + "\nFile contents:\n```python\n" + files.get(f, "") +
                "\n```\nReturn the complete corrected contents of this file in one python code block. Preserve other "
                "functions and imports. No tests or explanations." for s, f in zip(select, chosen, strict=True)]
        answers = generate(edit, seed + 2, 600)
        editing_time = monotonic() - t
        for j, row in enumerate(rows):
            arm, i = rounds[j]
            path = chosen[j]
            answer = answers[j]
            code = completion(answer["text"])
            duration = query_time + times[arm] + editing_time
            timed_out = duration > 300
            truncated = answer["output"] >= 600
            target = folder / f"trial-{j}"
            grader = folder / f"grader-{j}"
            shutil.copytree(src, target)
            shutil.copytree(clean, grader, ignore=shutil.ignore_patterns(".git"))
            if path and not timed_out:
                (target / path).write_text(code)
            passed, changes, status, counts = grade(task, grader, target)
            calls = [[arm.split("_")[0] + "_" + NAMES[arm] if arm != "native" else "grep",
                      "error" if contexts[arm][i][1] else "completed", len(contexts_in[j])],
                     ["read", "completed" if path else "error", len(files.get(path, ""))],
                     ["edit", "completed" if path and not timed_out else "error", len(code)]]
            tokens = {k: sum(r[k] for r in [queries[i], decisions[j], answer]) for k in ("input", "output")}
            finished = bool(path and not timed_out and not truncated)
            yield row | dict(model=MODEL, sessions=[uuid4().hex], prompt_hash=digest(prompt), setup_s=round(setup[arm], 3),
                             seconds=round(duration, 3), seed=seed, query=terms[i], selected=path,
                             context_hash=digest(contexts_in[j]), stream_hash=digest(answer["text"]), calls=calls,
                             exit=0 if finished else 1, timed_out=timed_out, stop=finished, errors=[], files=changes,
                             passed=passed, grader=status, checks=counts, tokens=tokens)


def main():
    parser = argparse.ArgumentParser()
    for key in ("base", "plan", "model", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    trusted = {str(p.parent.relative_to(SOURCE / "tasks")) for p in (SOURCE / "tasks").glob("[ABCD]_*/task_*/task.yaml")}
    if {c["task"] for c in plan["controls"]} != trusted:
        raise ValueError("Only use this checkout's synthetic control tasks")
    previous = [json.loads(line) for line in args.output.read_text().splitlines()] if args.output.exists() else []
    if len(previous) % 12 or len(plan["planned"]) != 264:
        raise ValueError("Expected a complete task boundary")
    with worker(args.model) as generate, args.output.open("a") as stream:
        for n, control in enumerate(plan["controls"]):
            group = plan["planned"][12*n:12*(n+1)]
            if n * 12 < len(previous):
                continue
            if not control["expected_failure"] or any(row["task"] != control["task"] for row in group):
                raise ValueError("Invalid plan")
            result = list(run_batch(args, generate, group, control, n))
            for r in result:
                print(json.dumps(r), file=stream, flush=True)
            print(n + 1, control["task"], sum(r["passed"] for r in result), "of", len(result),
                  result[0]["seconds"], flush=True)


if __name__ == "__main__":
    main()
