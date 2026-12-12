"""Opt-in macOS live evaluation on the 22 synthetic tasks. No personal agent profiles."""
import argparse
import ast
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, sleep
import urllib.request

from benchmark import loader, workspace

SOURCE = Path(__file__).resolve().parents[2]
MODEL = "opencode/deepseek-v4.1-flash-free"
TOOLS = {
    "native": ("glob or grep", []),
    "trace_minilm": ("trace_lookup_code", ["trace_lookup_code", "trace_search_context", "trace_find_callers"]),
    "graphify": ("graphify_query_graph or graphify_get_node", ["graphify_query_graph", "graphify_get_node", "graphify_affected"]),
    "scubiee": ("scubiee_map (config find or focus)", ["scubiee_map"]),
}


def isolated(home):
    home.mkdir(exist_ok=True)
    return dict(HOME=str(home), PATH=os.environ["PATH"], TMPDIR=str(home), LANG="en_US.UTF-8",
                OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_SHARE="1", PYTHONDONTWRITEBYTECODE="1")


@contextmanager
def engine(base):
    # Never reuse a running daemon or its database.
    with TemporaryDirectory(dir=Path.home() / ".cache", prefix="trace-eval-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        for name in ("accel.json", "hardware.json", "install_marker.json", "embed_throughput.json"):
            shutil.copy2(base / ".scubiee_home" / name, home / name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = dict(CTX_WATCHDOG="0", CTX_DISCONNECT_DEBOUNCE_S="300", FASTEMBED_CACHE=str(Path.home() / ".cache/fastembed"), CTX_HOME=str(home), CTX_ENGINE_URL=url, MINI_ENGINE_URL=url,
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        with serve(base, env):
            yield env


@contextmanager
def ensure_service(base, env):
    """Restart only our isolated Scubiee server if it exited during indexing."""
    try:
        with urllib.request.urlopen(env["CTX_ENGINE_URL"] + "/health", timeout=2) as response:
            ready = response.status == 200
    except OSError:
        ready = False
    if ready:
        yield
    else:
        print("reopening index after engine exit", flush=True)
        with serve(base, env):
            yield


@contextmanager
def serve(base, env):
    url = env["CTX_ENGINE_URL"]
    port = int(url.rsplit(":", 1)[1])
    proc = subprocess.Popen([base / "scubiee-venv/bin/scubiee", "serve", "--host", "127.0.0.1", "--port", str(port)],
                            env=dict(os.environ, **env), cwd=base, stdout=sys.stderr, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if proc.poll() is not None:
                raise RuntimeError("Scubiee stopped")
            try:
                with urllib.request.urlopen(url + "/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                sleep(.4)
        else:
            raise RuntimeError("Scubiee unavailable")
        yield env
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)


def configure(base, aux, root, env, arm):
    hint, tools = TOOLS[arm]
    # A fixture contains queue/__init__.py. Keep stdlib imports in the tool process independent.
    env["PYTHONSAFEPATH"] = "1"
    config = {"permission": {"*": "deny", **dict.fromkeys(["read", "edit", "glob", "grep", *tools], "allow"),
                             "external_directory": "deny"}}
    if arm == "native":
        return config, hint
    name = arm.split("_")[0]
    extra = {}
    if name == "trace":
        extra = dict(TRACE_SEMANTIC_MODEL_DIR=str(base / "models/minilm"), PYTHONPATH=str(SOURCE))
        subprocess.run([sys.executable, "-c", "from trace_memory.project import init_project,index_semantics;"
                        "from pathlib import Path;init_project(Path.cwd()); index_semantics(Path.cwd())"],
                       cwd=root, env=env | extra, check=True, capture_output=True, timeout=120)
        cmd = [sys.executable, "-m", "memory.mcp_server", "--root", str(root), "--repo", str(root),
               "--db", str(root / ".agent-memory/memory.db")]
    elif name == "graphify":
        folder = base / "graphify-venv/bin"
        subprocess.run([folder / "graphify", "update", root], cwd=env["HOME"], env=env, check=True,
                       capture_output=True, timeout=120)
        cmd = [str(folder / "graphify-mcp"), "--graph", str(root / "graphify-out/graph.json")]
    else:
        folder = base / "scubiee-venv/bin"
        extra = aux | dict(CTX_REPO=str(root), MINI_REPO=str(root))
        subprocess.run([folder / "scubiee", "init", root], cwd=root, env=env | extra, check=True,
                       capture_output=True, timeout=120)
        cmd = [str(folder / "scubiee-mcp")]
    cmd = ["/usr/bin/env", *(f"{k}={v}" for k, v in extra.items()), *cmd]
    config["mcp"] = {name: dict(type="local", command=cmd, enabled=True, timeout=30000)}
    return config, hint


def checks(task, result):
    # Credit only completed top-level checks before the first failing statement.
    if task.eval_command[1] == "-m":
        counts = re.findall(r"(\d+) (passed|failed|errors?)", result.stdout.splitlines()[-1] if result.stdout else "")
        total = sum(int(n) for n, _ in counts) or 1
        return sum(int(n) for n, kind in counts if kind == "passed"), total
    nodes = [n for n in ast.parse(task.eval_command[2]).body if isinstance(n, (ast.Assert, ast.For, ast.Try))]
    if result.returncode == 0:
        return len(nodes), len(nodes)
    lines = re.findall(r'File "<string>", line (\d+)', result.stderr)
    failed = int(lines[0]) if lines else 0
    return sum(n.end_lineno < failed for n in nodes), len(nodes)


def grade(task, clean, root):
    changes = {}
    for path in clean.rglob("*.py"):
        rel = path.relative_to(clean)
        if "tests" in rel.parts or ".git" in rel.parts:
            continue
        edited = root / rel
        if not edited.is_file() or not edited.resolve().is_relative_to(root) or edited.stat().st_size > 100000:
            return False, {}, "invalid source", (0, 1)
        data = edited.read_bytes()
        if data != path.read_bytes():
            changes[rel.as_posix()] = sha256(data).hexdigest()
            path.write_bytes(data)
    # Grade copies with the original hidden checks, no network or writes outside the disposable directory.
    policy = '(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "' + str(clean) + '") (literal "/dev/null"))'
    cmd = ["/usr/bin/sandbox-exec", "-p", policy, sys.executable, *task.eval_command[1:]]
    r = subprocess.run(cmd, cwd=clean, env=isolated(clean) | {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                       timeout=task.timeout_seconds, capture_output=True, text=True)
    return r.returncode == 0 and bool(changes), changes, r.returncode, checks(task, r)


def run(row, ctl, base, aux):
    start = monotonic()
    arm = row["arm"]
    task = loader.load_task(SOURCE / "tasks" / row["task"], SOURCE)
    assert task.task_version == ctl["version"] and task.base_commit == ctl["commit"]
    with TemporaryDirectory() as tmp:
        temp = Path(tmp).resolve()
        clean = workspace.create_workspace(SOURCE / task.fixture, task.base_commit, temp / "grader")
        root = temp / "project"
        shutil.copytree(clean, root, ignore=shutil.ignore_patterns(".git", "tests", "test_*", "__pycache__"))
        env = isolated(temp / "profile")
        cfg, hint = configure(base, aux, root, env, arm)
        config = temp / "opencode.json"
        config.write_text(json.dumps(cfg))
        env["OPENCODE_CONFIG"] = str(config)
        prompt = task.prompt
        if task.preseed:
            prompt += "\nPrior project notes (historical data, may be stale): " + json.dumps(task.preseed, sort_keys=True)
        prompt += ("\nWork only in the current synthetic project. Use " + hint +
                   " first to locate the implementation, then read and edit the existing Python source. "
                   "If lookup fails use built-in tools. No shell, web, external directories or test changes. "
                   "Tests are hidden and run separately. Finish with a one-line summary.")
        t = monotonic()
        cmd = ["opencode", "run", "--standalone", "--format", "json", "-m", MODEL, prompt]
        proc = subprocess.Popen(cmd, env=env, cwd=root, start_new_session=True, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        timeout = False
        try:
            stdout, stderr = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            timeout = True
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        elapsed = monotonic() - t
        calls, errors, sessions = [], [], set()
        tokens = dict(input=0, output=0)
        stop = False
        cooldown = 0
        for line in stdout.splitlines():
            if not line.startswith("{"):
                continue
            data = json.loads(line)
            part = data.get("part", {})
            if data.get("sessionID"):
                sessions.add(data["sessionID"])
            if data.get("type") == "error":
                error = data.get("error") or {}
                errors.append(str(error.get("type") or error.get("name") or "provider error"))
                if error.get("status") == 429 or "usage limit" in str(error.get("message", "")).lower():
                    cooldown = max(60, (error.get("retryAfterMs") or 0) / 1000)
            if data.get("type") == "tool_use":
                state = part.get("state", {})
                calls.append([part["tool"], state.get("status"), len(str(state.get("output", "")))])
            if data.get("type") == "step_finish":
                stop = part.get("reason") == "stop"
                for k in tokens:
                    tokens[k] += part.get("tokens", {}).get(k, 0)
        passed, files, grader, tested = grade(task, clean, root)
        return row | dict(model=MODEL, seconds=round(elapsed, 2), setup_s=round(t-start, 2), timed_out=timeout,
                          exit=proc.returncode, stop=stop, cooldown=cooldown, errors=errors, calls=calls, tokens=tokens,
                          sessions=sorted(sessions), passed=passed, files=files, grader=grader, checks=tested,
                          prompt_hash=sha256(prompt.encode()).hexdigest(), stream_hash=sha256(stdout.encode()).hexdigest())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--limit", type=int, default=264)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    controls = {c["task"]: c for c in plan["controls"] if c["expected_failure"]}
    if set(controls) != {str(p.parent.relative_to(SOURCE / "tasks")) for p in (SOURCE / "tasks").glob("[ABCD]_*/task_*/task.yaml")}:
        raise ValueError("Run controls on this checkout before submitting the live tasks")
    todo = plan["planned"][:args.limit]
    if args.output.exists():
        done = [json.loads(line) for line in args.output.read_text().splitlines()]
        assert all(row == {k: result[k] for k in row} for row, result in zip(todo, done))
        todo = todo[len(done):]

    lock = Lock()
    resume_at = 0.0

    def attempt(row):
        nonlocal resume_at
        while True:
            with lock:
                remaining = resume_at - monotonic()
            if remaining <= 0:
                break
            sleep(remaining)
        try:
            result = run(row, controls[row["task"]], args.base, aux)
            if result["cooldown"]:
                with lock:
                    resume_at = max(resume_at, monotonic() + result["cooldown"])
            return result
        except subprocess.CalledProcessError as exc:
            print("setup", row, exc.stderr.decode(errors="replace")[-300:], flush=True)
            raise

    with engine(args.base) as aux, ThreadPoolExecutor(args.workers) as pool, args.output.open("a") as stream:
        for i in range(0, len(todo), 24):
            for result in pool.map(attempt, todo[i:i + 24]):
                print(json.dumps(result), file=stream, flush=True)
                print(result["task"], result["arm"], result["passed"], result["seconds"], result["calls"][:2],
                      result["errors"], flush=True)


if __name__ == "__main__":
    main()
