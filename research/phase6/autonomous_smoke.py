"""Local provider smoke test. Pass the wheel directory and optionally --codex.

The Codex variant opens native review in the disposable test folder. After
reviewing the two test hooks, exit Codex to continue. No trust files are edited.
For offline setup set SMOKE_CACHE and SMOKE_MODELS to previously verified
uv cache and TRACE models directories. Only disposable copies are used.
"""

import json
import multiprocessing
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

from memory.local_directory import local_directory
from research.phase6.universal_smoke import REPLY, Provider


def stage(home, port, wheel, dual, initial):
    root = home / "projects"
    if initial:
        root.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", port), Provider)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(home),
        CODEX_HOME=str(home / ".codex"),
        TRACE_LOOPBACK_KEY="fixture-only",
        CLAUDE_CONFIG_DIR=str(home / ".claude"),
        ANTHROPIC_BASE_URL=base,
        ANTHROPIC_API_KEY="fixture-only",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        LANG="en_US.UTF-8",
    )

    def run(p, *args):
        r = subprocess.run(args, cwd=p, env=env, capture_output=True, text=True, timeout=90)
        if r.returncode:
            raise RuntimeError(r.stderr[-700:] + r.stdout[-500:])
        return r.stdout

    if initial:
        (home / ".codex").mkdir()
        (home / ".codex/config.toml").write_text(f"""model = "gpt-5.4"
    model_provider = "loopback"
    [model_providers.loopback]
    name = "TRACE loopback fixture"
    base_url = "{base}/v1"
    env_key = "TRACE_LOOPBACK_KEY"
    request_max_retries = 0
    stream_max_retries = 0
    """)
        if os.environ.get("SMOKE_CACHE"):
            env["UV_OFFLINE"] = "1"
            shutil.copytree(local_directory(os.environ["SMOKE_CACHE"]), home / "cache", symlinks=True)
            shutil.copytree(local_directory(os.environ["SMOKE_MODELS"]), home / ".trace-memory/models")
        subprocess.run(
            ["uvx", "--from", "trace-recall", "trace", "bootstrap"],
            input="auto\n" + ("codex,claude" if dual else "claude") + 5 * "\n",
            text=True,
            cwd=root,
            env=dict(
                env,
                UV_FIND_LINKS=str(wheel),
                UV_CACHE_DIR=str(home / "cache"),
                UV_PYTHON=sys.executable,
                UV_PYTHON_DOWNLOADS="never",
            ),
            check=True,
        )
        shutil.rmtree(home / "cache")

    def project(name, git=True):
        p = root / name
        p.mkdir()
        (p / "api.py").write_text("def harbor_beacon(): return 7\n")
        if git:
            run(p, "git", "init", "-q")
            run(p, "git", "add", "api.py")
            run(p, "git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.org", "commit", "-qm", "initial")
        return p

    markers = ["AMBER_671", "VIOLET_275", "CYAN_921", "RUBY_187", "LILAC_952"]

    def ask(p, q, expect=None, model="claude-sonnet-4-6", codex=False):
        start = len(server.requests)
        t = time.monotonic()
        if codex:
            out = run(
                p,
                "codex",
                "exec",
                "--json",
                "--ephemeral",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "-m",
                model,
                q,
            )
        else:
            out = run(p, "claude", "-p", "--tools", "", "--model", model, q)
        assert REPLY in out
        bodies = [
            b
            for path, b in server.requests[start:]
            if path.startswith("/v1/responses" if codex else "/v1/messages") and q in json.dumps(b)
        ]
        assert bodies
        blob = json.dumps(bodies)
        (home / f"{p.name}-{time.time_ns()}.json").write_text(blob)
        hits = [m for m in markers if m in blob]
        metrics = max((p / ".agent-memory").glob("*.recall.json"), key=lambda f: f.stat().st_mtime_ns, default=None)
        print(
            p.name,
            q[:26],
            round(time.monotonic() - t, 2),
            hits,
            metrics.read_text() if metrics and not q.startswith(("Disable", "NEVER")) else "-",
            flush=True,
        )
        if expect is not None:
            assert hits == expect, (expect, hits)
        return blob

    def ready(p):
        f = p / ".agent-memory/memory.index.json"
        for _ in range(100):
            if f.exists():
                state = json.loads(f.read_text())
                with sqlite3.connect(f.parent / "memory.db") as conn:
                    last = conn.execute("select max(id) from transcript_messages").fetchone()[0]
                if state["status"] == "ready" and state.get("latest") == last:
                    print("index", p.name, state["elapsed_ms"], state["peak_rss"])
                    return
            time.sleep(0.25)
        raise AssertionError(f)

    if initial:
        a = project("A")
        b = project("B")
        if dual:
            config = json.loads((home / ".trace-memory/automation.json").read_text())
            command = shlex.join([config["python"], "-I", "-m", "trace_memory.autonomous", "codex"])
            print("Review the two test hooks in Codex and exit to continue.", command, flush=True)
            subprocess.run(["codex"], cwd=a, env=env, check=True)
        for i, p in enumerate([a, b]):
            ask(
                p,
                "We decided the harbor beacon must use " + markers[i] + ". Remember this architectural decision.",
                [markers[i]],
                model="gpt-5.4" if dual and i == 0 else "claude-sonnet-4-6",
                codex=dual and i == 0,
            )
            ready(p)
        server.shutdown()
        server.server_close()
        return
    a, b = root / "A", root / "B"
    q = "Which harbor beacon should we implement?"
    for i, p in enumerate([a, b]):
        ask(p, q, [markers[i]], model="gpt-5.4" if dual and i == 1 else "claude-sonnet-4-6", codex=dual and i == 1)
    if dual:
        for profile, budget in [("ollama/qwen3:8b", 256), ("opencode/muse-ember-1.1-free", 384)]:
            ask(a, q, [markers[0]], model=profile, codex=True)
            stats = json.loads((a / ".agent-memory/memory.recall.json").read_text())
            assert stats["profile"] == profile and stats["budget_tokens"] == budget
    c = project("C", False)
    ask(c, "The harbor beacon should use CYAN_921.", [markers[2]])
    ready(c)
    (c / "api.py").rename(c / "renamed.py")
    (c / "renamed.py").write_text("def changed_beacon(): return 8\n")
    ask(c, q, [markers[2]])
    ready(c)
    assert "renamed.py" in ask(c, "Where is the changed_beacon function defined?")
    w = root / "W"
    run(a, "git", "worktree", "add", "-qb", "separate", str(w))
    ask(w, "We decided the harbor beacon must use RUBY_187.", [markers[3]])
    ready(w)
    t = time.monotonic()
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(ask, p, q + " Check " + label + ".", [marker])
            for p, label, marker in [(a, "primary", markers[0]), (w, "secondary", markers[3])]
        ]
        for future in futures:
            future.result()
    print("parallel seconds", time.monotonic() - t)
    run(a, "git", "switch", "-qc", "isolate")
    ask(a, "We decided the harbor beacon must use LILAC_952.", [markers[4]])
    ask(a, q, [markers[4]])
    run(a, "git", "switch", "-q", "-")
    ask(a, q, [markers[0]], "claude-opus-4-6")
    ask(b, "Which navigation light illuminates the port entrance?", [markers[1]])
    assert json.loads((b / ".agent-memory/memory.recall.json").read_text())["model_loaded"]
    ask(a, "Disable TRACE automatic memory", model="gpt-5.4" if dual else "claude-sonnet-4-6", codex=dual)
    assert not (home / ".trace-memory/automation.json").exists()
    ask(a, "NEVER_STORE_872", [])
    if dual:
        ask(a, "NEVER_STORE_872", [], model="gpt-5.4", codex=True)
    time.sleep(3)
    for i, p in enumerate((a, b, c, w)):
        db = p / ".agent-memory/memory.db"
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            data = str(con.execute("select content from transcript_messages").fetchall())
            assert [m for m in markers if m in data] == [markers[i]]
            assert "NEVER_STORE_872" not in data
            assert con.execute("select distinct file from symbols").fetchall() == [
                ("renamed.py" if p == c else "api.py",)
            ]
            print(p.name, con.execute("select kind,count(*) from semantic_vectors group by kind").fetchall())
    print("PASSED")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--codex"):
        raise SystemExit("Expected a wheel directory and optional --codex")
    wheel = local_directory(sys.argv[1])
    if not wheel.is_dir():
        raise SystemExit("Wheel directory does not exist")
    dual = len(sys.argv) == 3
    home = Path(tempfile.mkdtemp(prefix="trace-smoke-")).resolve()
    print("Evidence", home, flush=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as probe:
        port = probe.server_port
    stage(home, port, wheel, dual, True)
    child = multiprocessing.get_context("spawn").Process(target=stage, args=(home, port, wheel, dual, False))
    child.start()
    child.join()
    sys.exit(child.exitcode)
