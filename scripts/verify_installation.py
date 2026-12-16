"""Cold installed-wheel acceptance in a disposable profile, without model calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile
from email.parser import BytesParser


def verify(root, wheel, old, interpreter):
    results = {}
    passed = []

    def check(number, condition):
        if not condition:
            raise AssertionError(f"INS-{number:03d}")
        passed.append(f"INS-{number:03d}")

    work = root / ("project café 資料 " + "a" * 52)
    work.mkdir()
    home = root / "home with spaces"
    home.mkdir()
    cache = root / "disposable-cache"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "TRACE_", "PYTHON", "PIP_", "XDG_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "Roaming"),
               LOCALAPPDATA=str(home / "Local"), UV_CACHE_DIR=str(cache), UV_PYTHON=str(interpreter),
               UV_PYTHON_DOWNLOADS="never", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "config"))
    with ZipFile(wheel) as z:
        meta = BytesParser().parsebytes(z.read(next(f for f in z.namelist() if f.endswith(".dist-info/METADATA"))))

    def run(*args, cwd=work, extra=None, fail=False, stdin=None):
        result = subprocess.run(list(map(str, args)), cwd=cwd, input=stdin, capture_output=True, encoding="utf-8",
                                env={**env, **(extra or {})}, timeout=300)
        if bool(result.returncode) != fail:
            raise RuntimeError(f"{args[0]} exited {result.returncode}\n{result.stderr[-1200:]}\n{result.stdout[-1200:]}")
        return (result.stderr if fail else result.stdout).strip()

    uvx = ["uvx", "--no-config", "--no-build", "--from", wheel, "trace"]
    setup = [*uvx, "bootstrap", "--non-interactive", "--agent", "claude", "--agent", "codex", "--json"]
    config = work / ".mcp.json"
    config.write_text('{"mcpServers":{"unrelated":{"command":"keep"}}}', encoding="utf8")
    config.chmod(0o600)
    start = time.monotonic()
    first = json.loads(run(*setup))
    results["cold_install_seconds"] = round(time.monotonic() - start, 3)
    check(1, first["stage"] == "complete" and all(a["status"] == "configured" for a in first["agents"].values()))
    exe, python = Path(first["executable"]), Path(first["runtime"])
    mcp = json.loads(config.read_text())["mcpServers"]
    check(2, Path(mcp["trace-memory"]["command"]) == python and python.is_relative_to(home)
          and not exe.resolve().is_relative_to(cache))
    check(4, mcp["unrelated"] == {"command": "keep"} and (os.name == "nt" or config.stat().st_mode & 0o777 == 0o600))
    start = time.monotonic()
    status = json.loads(run(exe, "doctor", "--project", work, cwd=root))
    results["first_doctor_seconds"] = round(time.monotonic() - start, 3)
    check(9, status["codex"]["runtime_current"] and status["claude"]["runtime_current"])
    before = config.read_bytes()
    start = time.monotonic()
    second = json.loads(run(*setup))
    results["repeat_seconds"] = round(time.monotonic() - start, 3)
    check(3, before == config.read_bytes() and all(a["status"] == "unchanged" for a in second["agents"].values()))
    check(10, run(exe, "--version", cwd=root) == "trace " + meta["Version"])
    run(*uvx, "install", "--agent", "claude", fail=True)
    shutil.rmtree(cache)
    wheel_copy = root / wheel.name
    shutil.copyfile(wheel, wheel_copy)
    repl = root / "offline"
    repl.mkdir()
    offline = {**env, "UV_OFFLINE": "1", "UV_NO_INDEX": "1", "UV_CACHE_DIR": str(root / "empty"),
               "HOME": str(repl), "USERPROFILE": str(repl)}
    # Run the installed bootstrap resolver against an empty offline index.
    error = run(python, "-I", "-c", "from trace_memory.bootstrap import _runtime; from pathlib import Path; "
                "import sys; _runtime(Path(sys.argv[1]), sys.argv[2])", wheel_copy,
                hashlib.sha256(wheel_copy.read_bytes()).hexdigest(), cwd=root, extra=offline, fail=True)
    check(19, "uv tool install failed" in error and not (repl / ".agent-memory").exists() and before == config.read_bytes())
    check(11, json.loads(run(exe, "doctor", "--project", work, cwd=root))["claude"]["runtime_current"])
    details = json.loads(run(python, "-I", "-c", """
from importlib import metadata as md
from pathlib import Path
import sys, json, trace_memory, memory, agent, benchmark, corpus
from trace_memory import DISTRIBUTION
root = Path(sys.prefix)
assert all(Path(m.__file__).is_relative_to(root) for m in (trace_memory, memory, agent, benchmark, corpus))
assert DISTRIBUTION == "trace-recall"
assert md.version(DISTRIBUTION) == trace_memory.__version__
plugin = Path(trace_memory.__file__).parent / 'obsidian_graph_plugin'
assert all((plugin / f).is_file() for f in ('main.js','styles.css','manifest.json'))
packages = {d.name: d.version for d in md.distributions()}
deps = sum(p.stat().st_size for d in md.distributions() if d.name != DISTRIBUTION for f in d.files or ()
           if (p := d.locate_file(f)).is_file() and not p.is_symlink())
print(json.dumps(dict(python=sys.version.split()[0], installed_dependency_bytes=deps, packages=packages)))
""", cwd=root))
    check(17, "onnxruntime" not in details["packages"] and "openai" not in details["packages"])
    # INS-029 — benchmark fixtures live outside the wheel, but the runner
    # and its seeding helpers must import without an editable checkout.
    check(29, run(python, "-I", "-c",
                  "from benchmark.runner import _benchmark_version; print(_benchmark_version())",
                  cwd=root) == meta["Version"])
    results.update(details)
    run("uv", "pip", "check", "--python", python, cwd=root)
    db = work / ".agent-memory/memory.db"

    def hook(host, event, session, text):
        data = dict(cwd=str(work), hook_event_name=event, session_id=session, prompt_id="one", turn_id="one")
        data["last_assistant_message" if event == "Stop" else "prompt"] = text
        return json.loads(run(python, "-I", "-m", "trace_memory.native", "hook", host, work, event,
                              stdin=json.dumps(data), cwd=root))

    hook("codex", "UserPromptSubmit", "first", "Choose an orchard route")
    hook("codex", "Stop", "first", "Orchard route uses LIME_862.")
    check(20, "LIME_862" in str(hook("claude", "UserPromptSubmit", "second", "Recall the orchard route")))
    run(exe, "record", "--type", "decision", "--message", "Orchard uses LIME_862.")
    isolated = root / "other"
    isolated.mkdir()
    run(exe, "init", cwd=isolated)
    check(16, "LIME_862" not in run(exe, "context", "orchard", cwd=isolated))
    run(exe, "uninstall", "--all")
    check(14, json.loads(config.read_text()) == {"mcpServers": {"unrelated": {"command": "keep"}}}
          and not (work / ".codex/hooks.json").exists()
          and hook("codex", "UserPromptSubmit", "later", "detached_token") == {})
    with sqlite3.connect(db) as conn:
        count = conn.execute("SELECT count(*) FROM transcript_messages WHERE content LIKE '%detached_token%'").fetchone()[0]
    conn.close()
    check(15, not count and "LIME_862" in run(exe, "context", "orchard"))
    if old:
        previous = root / "previous"
        run("uv", "venv", previous, "--python", interpreter, cwd=root)
        py = previous / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run("uv", "pip", "install", "--no-build", "--python", py, old, cwd=root)
        legacy = [py, "-I", "-m", "trace_memory.cli"]
        assert run(*legacy, "--version") == "trace 0.1.1"
        upgrade = root / "upgrade"
        upgrade.mkdir()
        run(*legacy, "install", "--agent", "claude", cwd=upgrade)
        run(*legacy, "record", "--type", "decision", "--message", "Historical apricot limit is 72", cwd=upgrade)
        older = (upgrade / ".mcp.json").read_bytes()
        backup = root / "snapshot.db"
        run(*legacy, "backup", backup, cwd=upgrade)
        run(exe, "update", "--all", cwd=upgrade)
        assert json.loads(run(exe, "doctor", cwd=upgrade))["claude"]["runtime_current"]
        assert "apricot" in run(exe, "context", "apricot", cwd=upgrade)
        run(exe, "rollback", "--agent", "claude", cwd=upgrade)
        assert (upgrade / ".mcp.json").read_bytes() == older
        assert "apricot" in run(*legacy, "context", "apricot", cwd=upgrade)
        restored = root / "restore"
        (restored / ".agent-memory").mkdir(parents=True)
        shutil.copyfile(backup, restored / ".agent-memory/memory.db")
        check(12, "apricot" in run(*legacy, "context", "apricot", cwd=restored))
    runtime = python.parent.parent
    results.update(platform=platform.platform(), machine=platform.machine(), wheel_bytes=wheel.stat().st_size,
                   sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(), passed=sorted(passed),
                   runtime_bytes=sum(p.stat().st_size for p in runtime.rglob("*") if p.is_file() and not p.is_symlink()))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--old", type=Path)
    parser.add_argument("--python", default=sys.executable)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="trace-ins-") as folder:
        print(json.dumps(verify(Path(folder).resolve(), args.wheel.resolve(), args.old and args.old.resolve(),
                                args.python), indent=2))
