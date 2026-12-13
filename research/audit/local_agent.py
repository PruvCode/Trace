"""Live, local search/read/edit trials with one MLX coding model and actual MCP calls."""
import argparse
import ast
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
from research.audit import contracts
from research.audit.live import SOURCE, configure, engine, ensure_service, grade, isolated
from research.audit.mlx_worker import MODELS

NAMES = {"native": "grep", "graphify": "query_graph", "trace_minilm": "lookup_code", "scubiee": "map"}


@contextmanager
def worker(model, python=sys.executable, model_size="3b"):
    script = Path(__file__).resolve().with_name("mlx_worker.py")
    with subprocess.Popen([str(python), "-I", str(script), model_size], cwd=model,
                          env=dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONPATH=""),
                          text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        if json.loads(proc.stdout.readline()).get("ready") != MODELS[model_size][1]:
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


def search_args(arm, query, task=None):
    if arm == "trace_minilm":
        return dict(query=query, edit_task=task) if task else dict(query=query)
    if arm == "graphify":
        return dict(question=query, depth=2, token_budget=500)
    return dict(config="find", query=query)


async def search(arm, root, cfg, env, queries, files, task=None):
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
            result = await asyncio.wait_for(client.call_tool(NAMES[arm], search_args(arm, query, task)), timeout=60)
            text = "\n".join(part.text for part in result.content if part.type == "text")
            results.append((text.replace(str(root), "."), bool(result.is_error or "map find failed:" in text)))
    return results


def model_file(answer, files):
    names = [p for p in files if p in answer]
    if len(names) == 1:
        return names[0]
    simple = [p for p in files if Path(p).name in answer]
    return simple[0] if len(simple) == 1 else None


def select_files(answer, files, limit):
    if limit == 1:
        name = model_file(answer, files)
        return [name] if name else []
    paths = [re.sub(r"^(?:[-*]|\d+[.)])\s+", "", line.strip()).strip("`")
             for line in answer.splitlines() if line.strip()]
    if len(paths) > limit or len(set(paths)) != len(paths) or any(p not in files for p in paths):
        return []
    return paths


def dependency_order(paths, files):
    """Update imported modules before callers when both were selected."""
    modules = {p.removesuffix(".py").replace("/", "."): p for p in paths}
    pending = {}
    for path in paths:
        try:
            tree = ast.parse(files[path])
        except SyntaxError:
            return paths
        imports = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        imports.update(a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names)
        pending[path] = {modules[m] for m in imports if m in modules}
    ordered = []
    while pending:
        ready = next((p for p, deps in pending.items() if not deps.intersection(pending)), None)
        if not ready:
            return ordered + list(pending)
        ordered.append(ready)
        del pending[ready]
    return ordered


def edit_prompt(task, paths, files, active, previous):
    peers = "".join(f"\n{path} ({'updated' if path in previous else 'original'}):\n"
                    f"```python\n{previous.get(path, files[path])}\n```\n" for path in paths if path != active)
    return (f"Related source for reference only:{peers}\nFile to rewrite: {active}\n"
            f"```python\n{files[active]}\n```\nRequested change:\n{task}\n"
            f"Implement your part of this change in {active}. Adapt calls and return values to agree with "
            "the new contract. Preserve public names unless explicitly renamed. "
            f"Output the complete updated {active} in one python code block. No other files, tests or explanation.")


def coordinated_edits(generate, contexts, chosen, files, seed, limit):
    """Keep the 600-token budget per file. Discard an incomplete group as a unit."""
    chosen = [dependency_order(paths, files) for paths in chosen]
    results = [dict(input=0, output=0, edits={}, responses=[], invalid=not paths) for paths in chosen]
    for position in range(limit):
        active = [i for i, paths in enumerate(chosen) if position < len(paths) and not results[i]["invalid"]]
        if not active:
            break
        prompts = [edit_prompt(contexts[i], chosen[i], files, chosen[i][position], results[i]["edits"])
                   for i in active]
        for i, answer in zip(active, generate(prompts, seed + position * 1000, 600), strict=True):
            result = results[i]
            result["responses"].append(answer["text"])
            for k in ("input", "output"):
                result[k] += answer[k]
            text = answer["text"].strip()
            block = re.fullmatch(r"```(?:python|py)?[ \t]*\n(.*?)```", text, re.S | re.I)
            if block:
                text = block[1].strip()
            try:
                tree = ast.parse(text)
                valid = bool(tree.body)
            except (SyntaxError, ValueError):
                valid = False
            if answer["output"] >= 600 or not valid or "```" in text:
                result["invalid"] = True
                result["edits"].clear()
                continue
            result["edits"][chosen[i][position]] = text + "\n"
    for result in results:
        result["text"] = json.dumps(result.pop("responses"))
    return results


def completion(text):
    block = re.search(r"```(?:python|py)?[ \t]*\n(.*?)```", text, re.S | re.I)
    return (block[1] if block else text).strip() + "\n"


def digest(text):
    return sha256(text.encode()).hexdigest()


def run_batch(args, generate, rows, control, number):
    model_id = MODELS[getattr(args, "model_size", "3b")][0]
    limit = args.max_files
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        clean = folder / "clean"
        if rows[0]["task"] in contracts.CASES:
            task = contracts.fixture(rows[0]["task"], clean)
        else:
            task = loader.load_task(SOURCE / "tasks" / rows[0]["task"], SOURCE)
            if task.task_version != control["version"] or task.base_commit != control["commit"]:
                raise ValueError("Task version mismatch")
            clean = workspace.create_workspace(SOURCE / task.fixture, task.base_commit, clean)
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
                        contexts[arm] = asyncio.run(search(
                            arm, root, cfg, env, terms, files, task.prompt if limit > 1 else None
                        ))
                        times[arm] = (monotonic() - read) / 3
                if not any("engine not running" in text for text, _ in contexts[arm]):
                    break
                print("transport disconnect", number, arm, attempt, flush=True)
            else:
                raise RuntimeError("Disconnected engine. Resume at current task boundary.")
        rounds = [(r["arm"], r["repetition"] - 1) for r in rows]
        contexts_in = [contexts[a][i][0][:1200] for a, i in rounds]
        instruction = ("Choose the Python file to change. Reply with ONLY one relative filename from the list."
                       if limit == 1 else f"Select up to {limit} files that must change together. Include affected callers and "
                       "both sides of a data contract. Exclude files explicitly left unchanged. "
                       "Reply only with relative paths from the list, one per line.")
        context = [prompt + "\nSearch for " + terms[i] + " returned the following data:\n" + text
                   for (a, i), text in zip(rounds, contexts_in, strict=True)]
        select = [text + "\n" + instruction for text in context]
        t = monotonic()
        decisions = generate(select, seed + 1, 40 * limit)
        chosen = [select_files(r["text"], files, limit) for r in decisions]
        if limit == 1:
            edit = []
            for text, paths in zip(select, chosen, strict=True):
                path = paths[0] if paths else None
                edit.append(text + "\nChosen file: " + str(path) + "\nFile contents:\n```python\n" + files.get(path, "") +
                            "\n```\nReturn the complete corrected contents of this file in one python code block. Preserve other "
                            "functions and imports. No tests or explanations.")
            answers = generate(edit, seed + 2, 600)
        else:
            answers = coordinated_edits(generate, [prompt] * len(chosen), chosen, files, seed + 2, limit)
        editing_time = monotonic() - t
        for j, row in enumerate(rows):
            arm, i = rounds[j]
            paths = chosen[j]
            answer = answers[j]
            edits = answer["edits"] if limit > 1 else ({paths[0]: completion(answer["text"])} if paths else {})
            duration = query_time + times[arm] + editing_time
            timed_out = duration > 300
            truncated = answer["output"] >= 600 * limit
            target = folder / f"trial-{j}"
            grader = folder / f"grader-{j}"
            shutil.copytree(src, target)
            shutil.copytree(clean, grader, ignore=shutil.ignore_patterns(".git"))
            if timed_out or (limit > 1 and truncated):
                edits = {}
            for path, code in edits.items():
                (target / path).write_text(code)
            passed, changes, status, counts = grade(task, grader, target)
            calls = [[arm.split("_")[0] + "_" + NAMES[arm] if arm != "native" else "grep",
                      "error" if contexts[arm][i][1] else "completed", len(contexts_in[j])],
                     ["read", "completed" if paths else "error", sum(len(files[p]) for p in paths)],
                     ["edit", "completed" if edits else "error", sum(map(len, edits.values()))]]
            tokens = {k: sum(r[k] for r in [queries[i], decisions[j], answer]) for k in ("input", "output")}
            finished = bool(edits and not truncated)
            selection = paths if limit > 1 else (paths[0] if paths else None)
            yield row | dict(model=model_id, sessions=[uuid4().hex], prompt_hash=digest(prompt), setup_s=round(setup[arm], 3),
                             seconds=round(duration, 3), seed=seed, query=terms[i], selected=selection,
                             max_files=limit, edit_protocol="single" if limit == 1 else "sequential-v3",
                             task_version=control["version"],
                             context_hash=digest(contexts_in[j]), stream_hash=digest(answer["text"]), calls=calls,
                             exit=0 if finished else 1, timed_out=timed_out, stop=finished, errors=[], files=changes,
                             passed=passed, grader=status, checks=counts, tokens=tokens)


def main():
    parser = argparse.ArgumentParser()
    for key in ("base", "plan", "model", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--worker-python", type=Path, default=Path(sys.executable),
                        help="optional isolated Python environment containing mlx-lm")
    parser.add_argument("--model-size", choices=MODELS, default="3b")
    parser.add_argument("--max-files", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    trusted = {str(p.parent.relative_to(SOURCE / "tasks")) for p in (SOURCE / "tasks").glob("[ABCD]_*/task_*/task.yaml")}
    if plan.get("suite") == "contracts":
        if args.max_files < 2 or plan != contracts.plan():
            raise ValueError("Use the frozen contracts plan with --max-files 2 or 3")
        contracts.check_baseline()
    elif len(plan["planned"]) != 264 or {c["task"] for c in plan["controls"]} != trusted:
        raise ValueError("Only use this checkout's synthetic control tasks")
    previous = [json.loads(line) for line in args.output.read_text().splitlines()] if args.output.exists() else []
    if len(previous) % 12 or len(previous) > len(plan["planned"]):
        raise ValueError("Expected a complete task boundary")
    for i, row in enumerate(previous):
        if row["model"] != MODELS[args.model_size][0]:
            raise ValueError("Different coding model in earlier results")
        if args.max_files > 1 and row.get("edit_protocol") != "sequential-v3":
            raise ValueError("Different edit protocol in earlier results")
        if row.get("max_files", 1) != args.max_files or any(
            row[k] != v for k, v in plan["planned"][i].items()
        ) or row.get("task_version", plan["controls"][i//12]["version"]) != plan["controls"][i//12]["version"]:
            raise ValueError("Different plan or file budget in earlier results")
    with worker(args.model, args.worker_python.absolute(), args.model_size) as generate, args.output.open("a") as stream:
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
