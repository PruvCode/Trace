"""Eleven memory checks in one real host program against a loopback model that records every request.

A pass shows what TRACE stored and what reached the model request. The model is a fixture, so
this does not show how well a real model uses the memory.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

from research.phase6 import native_smoke, universal_smoke

HOSTS = ("codex", "claude", "opencode")


class Host:
    def __init__(self, name: str, binary: Path, python: Path, root: Path):
        self.name, self.binary, self.python, self.root = name, binary, python, root
        self.env = native_smoke.profile(root, python)
        self.env["PATH"] = f"{binary.parent}:{self.env['PATH']}"
        handler = native_smoke.Provider if name == "opencode" else universal_smoke.Provider
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.requests = []
        for key in ("read_probe", "evidence_probe", "stale_evidence_tool"):
            setattr(self.server, key, None)
        self.server.sent_read = self.server.sent_evidence = self.server.wait_for_connection = False
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if name == "codex":
            (root / "codex").mkdir()
            self.env.update(CODEX_HOME=str(root / "codex"), TRACE_LOOPBACK_KEY="fixture-only")
        if name == "claude":
            self.env.update(ANTHROPIC_BASE_URL=self.base, ANTHROPIC_API_KEY="fixture-only",
                            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", CLAUDE_CONFIG_DIR=str(root / "claude"))

    def command(self, project: Path, *args, check=True) -> str:
        result = subprocess.run([str(a) for a in args], cwd=project, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        if check and result.returncode:
            raise RuntimeError(f"{args[:3]} returned {result.returncode}\n{result.stdout[-1500:]}\n{result.stderr[-1500:]}")
        return result.stdout

    def trace(self, project: Path, *args, check=True) -> str:
        return self.command(project, self.python, "-I", "-m", "trace_memory.cli", *args, check=check)

    def project(self, path: Path, *, git=True) -> Path:
        if git:
            path.mkdir()
            self.command(path, shutil.which("git"), "init", "--quiet")
        if self.name == "codex":
            config = self.root / "codex/config.toml"
            if not config.exists():
                config.write_text('model = "gpt-5.4"\nmodel_provider = "loopback"\n[model_providers.loopback]\n'
                                  f'name = "fixture"\nbase_url = "{self.base}/v1"\nenv_key = "TRACE_LOOPBACK_KEY"\n'
                                  'request_max_retries = 0\nstream_max_retries = 0\n', encoding="utf-8")
            with config.open("a", encoding="utf-8") as handle:
                handle.write(f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n')
        if self.name == "opencode":
            (path / "opencode.json").write_text(json.dumps({"model": "fixture/replay", "providers": {"fixture": {
                "package": "@opencode/ai/providers/openai-compatible", "env": ["TRACE_FIXTURE_API_KEY"],
                "settings": {"baseURL": f"{self.base}/v1"},
                "models": {"replay": {"name": "fixture", "limit": {"context": 128000, "output": 128}}}}}}))
            self.ask(path, "Start this disposable profile.")  # setup reads the layout OpenCode creates
        self.trace(path, "install", "--agent", self.name)
        return path

    def ask(self, project: Path, prompt: str, resume: str | None = None) -> tuple[str, str]:
        """Send one prompt from a new host process. Return its model requests and session id."""
        start = len(self.server.requests)
        if self.name == "codex":
            args = [self.binary, "exec", *(["resume"] if resume else []), "--json",
                    "--dangerously-bypass-hook-trust", *([resume] if resume else []), prompt]
        elif self.name == "claude":
            args = [self.binary, "-p", "--output-format", "json", "--setting-sources", "local", "--model",
                    "claude-sonnet-4-6", *(["--resume", resume] if resume else []), "--tools", "", "--", prompt]
        else:
            args = [self.binary, "run", "--standalone", "--format", "json", "-m", "fixture/replay",
                    *(["--session", resume] if resume else []), prompt]
        output = self.command(project, *args)
        session = None
        for line in output.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            for item in row if isinstance(row, list) else [row]:
                session = session or item.get("thread_id") or item.get("session_id") or item.get("sessionID")
        # Several projects can share the server, so keep only requests that carry this prompt.
        sent = [row[1] if isinstance(row, tuple) else row for row in self.server.requests[start:]]
        return "\n".join(text for text in map(json.dumps, sent) if json.dumps(prompt)[1:-1] in text), session

    def rows(self, project: Path) -> list:
        with closing(sqlite3.connect((project / ".agent-memory/memory.db").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT role, content FROM transcript_messages ORDER BY id").fetchall()

    def saved(self, project: Path, text: str, role: str = "user") -> bool:
        for _ in range(24 if self.name == "opencode" else 1):  # OpenCode capture polls in the background
            if any(r == role and text in c for r, c in self.rows(project)):
                return True
            time.sleep(0.25)
        return False


def run(host: Host) -> dict:
    out, root = {}, host.root
    reply = native_smoke.REPLY if host.name == "opencode" else universal_smoke.REPLY
    main = host.project(root / "main")
    host.ask(main, "We rejected MongoDB for the ledger because it lacked multi-row transactions.")
    out["1 question and answer saved"] = (host.saved(main, "We rejected MongoDB")
                                          and host.saved(main, reply, "assistant"))
    first = json.loads(host.trace(main, "record", "--type", "decision", "--message",
                                  "Ledger retry limit is 3 attempts."))["id"]
    sent, _ = host.ask(main, "What is the ledger retry limit?")
    out["2 decision reaches a new session"] = "Ledger retry limit is 3 attempts" in sent
    sent, _ = host.ask(main, "Why did we reject MongoDB for the ledger?")
    out["3 rejected option and reason"] = "lacked multi-row transactions" in sent
    host.trace(main, "record", "--type", "decision", "--supersedes", first, "--message",
               "Ledger retry limit is 7 attempts.")
    sent, session = host.ask(main, "Tell me the current ledger retry limit.")
    out["4 newer decision wins"] = "limit is 7 attempts" in sent and "limit is 3 attempts" not in sent
    out["5 arrives without a tool call"] = "limit is 7 attempts" in sent
    again, _ = host.ask(main, "Repeat the current ledger retry limit please.", resume=session)
    out["6 unchanged memory not sent twice"] = {"copies in first request": sent.count("limit is 7 attempts"),
                                                "copies in second request": again.count("limit is 7 attempts")}
    topics = host.project(root / "topics")
    for text in ("We rejected MongoDB for the ledger because it lacked multi-row transactions.",
                 *(f"Note {n}: the {name} page uses the shared header." for n, name in enumerate(
                     ("billing", "profile", "search", "settings", "export", "import")))):
        host.trace(topics, "transcript", "record", "--session-id", f"old-{text[:8]}", "--role", "user", "--content", text)
    sent, session = host.ask(topics, "Does the export page use the shared header?")
    later, _ = host.ask(topics, "Why did we reject MongoDB for the ledger?", resume=session)
    out["11 new topic later in the same chat"] = ("inconclusive: sent in the first turn" if "multi-row" in sent
                                                  else "lacked multi-row transactions" in later)
    other = host.project(root / "other")
    sent, _ = host.ask(other, "What is the ledger retry limit and why not MongoDB?")
    out["7 projects stay separate"] = "7 attempts" not in sent and "multi-row" not in sent
    git = shutil.which("git")
    host.command(main, git, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x", "--allow-empty")
    trees = []
    for name in ("alpha", "beta"):
        host.command(main, git, "worktree", "add", "-q", "-b", name, root / name)
        trees.append(host.project(root / name, git=False))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda t: host.ask(t, f"Remember the {t.name} worktree code {t.name.upper()}_551."), trees))
    own = [host.saved(t, f"{t.name.upper()}_551") for t in trees]
    text = [json.dumps(host.rows(t)) for t in trees]
    sent, _ = host.ask(trees[0], "What is the worktree code?")
    out["8 concurrent worktrees stay separate"] = (all(own) and "BETA_551" not in text[0] + sent
                                                   and "ALPHA_551" not in text[1])
    out["9 memory survives a host restart"] = out["2 decision reaches a new session"]  # each ask is a new process
    if host.name == "opencode":
        host.trace(main, "uninstall", "--agent", "opencode")
    else:
        host.trace(main, "service", "stop", "--agent", host.name)
    before = len(host.rows(main))
    sent, _ = host.ask(main, "What is the ledger retry limit after consent ended?")
    time.sleep(3 if host.name == "opencode" else 0)
    out["10 revoking stops saving and recall"] = "7 attempts" not in sent and len(host.rows(main)) == before
    for path in (main, other, topics, *trees):
        host.trace(path, "uninstall", "--all", check=False)
    host.server.shutdown()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=HOSTS)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    root = args.scratch.resolve()
    root.mkdir(parents=True)
    host = Host(args.host, args.binary.resolve(), args.python.absolute(), root)
    version = host.command(root, host.binary, "--version").strip()
    print(json.dumps({"host": args.host, "version": version, "checks": run(host)}, indent=1))


if __name__ == "__main__":
    main()
