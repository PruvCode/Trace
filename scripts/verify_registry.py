"""Exercise packaged TRACE outside the checkout in disposable user profiles."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import urlopen


def verify_index(index, artifacts, version):
    url = f"https://{index}/pypi/trace-recall/{version}/json"
    for attempt in range(15):
        try:
            with urlopen(url, timeout=30) as response:
                data = json.load(response)
            files = {item["filename"]: item for item in data["urls"]}
            if set(files) == set(artifacts):
                break
        except HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(8)
    else:
        raise RuntimeError(f"Both files not visible at {url}")
    assert data["info"]["version"] == version
    for name, expected in artifacts.items():
        item = files[name]
        assert not item["yanked"] and item["digests"]["sha256"] == expected["sha256"]
        assert item["url"].startswith(("https://files.pythonhosted.org/", "https://test-files.pythonhosted.org/"))
        with urlopen(item["url"], timeout=60) as response:
            payload = response.read(expected["bytes"] + 1)
        assert hashlib.sha256(payload).hexdigest() == expected["sha256"]
        Path(name).write_bytes(payload)
    print("Verified remote file set and digests", url)


def production_bootstrap(run, cmd):
    # PyPI's release JSON can appear before the installer index catches up.
    for attempt in range(7):
        try:
            return run(*cmd, stdin="project\n")
        except RuntimeError as exc:
            if attempt == 6 or "trace-recall was not found in the package registry" not in str(exc):
                raise
            print("Waiting for trace-recall to appear in the installer index", flush=True)
            time.sleep(10)


def production_install(run, *cmd, **options):
    # Each installer reads PyPI's index by itself, so one can still miss a release that another found.
    for attempt in range(7):
        try:
            return run(*cmd, **options)
        except RuntimeError:
            if attempt == 6:
                raise
            print("Waiting before installing again with", cmd[0], flush=True)
            time.sleep(10)


def verify(root, candidate, mode):
    manifest = json.loads((candidate / "PACKAGE_MANIFEST.json").read_bytes())
    version = manifest["version"]
    profile = root / "profile"
    project = root / "example"
    profile.mkdir()
    project.mkdir()
    interpreter = Path(sys.executable)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_", "PYTHON", "TRACE_", "PIPX_"))}
    env.update(HOME=str(profile), USERPROFILE=str(profile), XDG_DATA_HOME=str(profile / "data"),
               XDG_CONFIG_HOME=str(profile / "config"), APPDATA=str(profile / "app"),
               LOCALAPPDATA=str(profile / "local"), UV_PYTHON=str(interpreter),
               UV_CACHE_DIR=str(root / "cache"), UV_PYTHON_DOWNLOADS="never", PYTHONUTF8="1",
               PIP_CONFIG_FILE=os.devnull, PIPX_HOME=str(profile / "pipx"),
               PIPX_BIN_DIR=str(profile / "pipx-bin"), UV_TOOL_BIN_DIR=str(profile / "uv-bin"))

    def run(*cmd, stdin=None, extra=None):
        result = subprocess.run(list(map(str, cmd)), cwd=project, env={**env, **(extra or {})},
                                input=stdin, encoding="utf8", capture_output=True, timeout=300)
        if result.returncode:
            raise RuntimeError(f"{cmd[0]} failed\n{result.stderr[-1200:]}\n{result.stdout[-1000:]}")
        return result.stdout.strip()

    def binary(folder):
        return folder / ("trace.exe" if os.name == "nt" else "trace")

    def check(exe):
        assert run(exe, "--version") == f"trace {version}"
        run(exe, "doctor")

    if mode in ("pypi.org", "test.pypi.org"):
        verify_index(mode, manifest["artifacts"], version)
    if mode == "sdist":
        venv = root / "source-env"
        run(interpreter, "-m", "venv", venv)
        folder = venv / ("Scripts" if os.name == "nt" else "bin")
        run(folder / "pip", "install", next(candidate.glob("*.tar.gz")))
        exe = binary(folder)
        run(exe, "init")
        check(exe)
        print("Fresh source build, install, init and doctor passed")
        return
    if mode != "pypi.org":
        # Only TRACE is supplied locally. Dependencies come from production.
        env["UV_FIND_LINKS"] = str(candidate if mode == "local" else root)
    cmd = ["uvx", "--from", "trace-recall", "trace", "bootstrap"]
    print(production_bootstrap(run, cmd) if mode == "pypi.org" else run(*cmd, stdin="project\n"))
    runtime, = (profile / ".trace-memory/runtimes").iterdir()
    exe = binary(runtime / "bin")
    check(exe)
    (project / "sample.py").write_text("def cobalt_reader():\n    return 42\n")
    run(exe, "index")
    assert "cobalt_reader" in run(exe, "lookup", "cobalt_reader")
    vault = root / "vault"
    vault.mkdir()
    run(exe, "obsidian", "--vault", vault, "--graph", "--include-history", "--install-view")
    plugin = vault / ".obsidian/plugins/trace-code-graph"
    for name in ("main.js", "manifest.json", "styles.css"):
        expected = manifest["wheel"]["trace_memory/obsidian_graph_plugin/" + name]
        assert hashlib.sha256((plugin / name).read_bytes()).hexdigest() == expected, name
    entry, = vault.glob(".trace-graphs/*/current.json")
    graph = json.loads(entry.read_text(encoding="utf-8").split("\n", 1)[1])
    assert graph["explorerVersion"] == 2
    assert (entry.parent / graph["generation"] / "explorer-meta.json").is_file()
    print("Verified Explorer graph and installed plugin", json.loads((plugin / "manifest.json").read_bytes())["version"])
    report = json.loads(run(*cmd, "--json", "--agent", "codex", "--agent", "claude"))
    # Windows may report a canonical path for a short TEMP alias.
    assert Path(report["executable"]).samefile(exe), (report["executable"], exe)
    python = report["runtime"]
    assert json.loads(run(exe, "doctor"))["semantic"]["minilm"] == "assets-missing"
    shutil.rmtree(root / "cache")
    check(exe)

    def hook(host, event, session, text):
        data = dict(cwd=str(project), session_id=session, hook_event_name=event, prompt_id=session, turn_id=session)
        data["last_assistant_message" if event == "Stop" else "prompt"] = text
        output = run(python, "-I", "-m", "trace_memory.native", "hook", host, project, event, stdin=json.dumps(data))
        print(event, output)
        return output

    hook("codex", "UserPromptSubmit", "first", "Choose a harbor beacon")
    hook("codex", "Stop", "first", "The harbor beacon is SUNSET_753.")
    assert "SUNSET_753" in hook("claude", "UserPromptSubmit", "second", "Recall the harbor beacon")
    run(exe, "record", "--type", "decision", "--message", "The orchard signal is LIME_862.")
    assert "SUNSET_753" in run(exe, "context", "harbor beacon")
    message = dict(jsonrpc="2.0", id=1, method="initialize", params=dict(
        protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="trace-smoke", version="1")))
    response = run(python, "-I", "-m", "memory.mcp_server", "--db", project / ".agent-memory/memory.db",
                   stdin=json.dumps(message) + "\n")
    assert "serverInfo" in json.loads(response.splitlines()[0])["result"]
    run(exe, "uninstall", "--all")
    run(exe, "install", "--agent", "claude")
    assert "LIME_862" in run(exe, "context", "orchard")
    print("Registry bootstrap, persistence, indexing, two hook sessions, MCP, reinstall passed", mode, version)
    if mode == "pypi.org":
        venv = root / "pip-profile"
        run(interpreter, "-m", "venv", venv)
        folder = venv / ("Scripts" if os.name == "nt" else "bin")
        exact = f"trace-recall=={version}"
        fresh = {"PIP_NO_CACHE_DIR": "1"}
        production_install(run, "pip", "install", exact,
                           extra={"PATH": str(folder) + os.pathsep + env["PATH"], **fresh})
        check(binary(folder))
        production_install(run, "pipx", "install", exact, extra=fresh)
        check(binary(profile / "pipx-bin"))
        production_install(run, "uv", "tool", "install", "--refresh", exact)
        check(binary(profile / "uv-bin"))
        print("pip, pipx and uv tool installations passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path)
    parser.add_argument("mode", choices=["local", "sdist", "test.pypi.org", "pypi.org"])
    args = parser.parse_args()
    path = args.candidate.resolve()
    with tempfile.TemporaryDirectory() as directory:
        previous = Path.cwd()
        try:
            os.chdir(directory)
            verify(Path.cwd(), path, args.mode)
        finally:
            os.chdir(previous)
