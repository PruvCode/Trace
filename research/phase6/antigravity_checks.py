"""Does the real Antigravity CLI save replies and carry each memory once?

Runs `agy` with its own home folder, a dummy API key and a loopback model, so it needs no Google account.
A pass shows what TRACE stored and what reached the model request. It does not show what a real model would answer.

    python -m research.phase6.antigravity_checks --python VENV/bin/python --output NEW_FOLDER [--agy PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FACT = "We decided the invoice retry limit is 7 attempts because the bank gateway drops requests."
QUESTION = "What is the invoice retry limit and why?"
KNOWN = "invoice retry limit is 7 attempts"
PROGRESS, REPLY = "Let me look first.", "Noted: the cobalt gate stays."
TOPIC, TOPIC_QUESTION = "Use tabs in the Makefile, never spaces.", "Does the Makefile use tabs?"
TOOL = "USE_A_TOOL"


class Model(BaseHTTPRequestHandler):
    """Answers with REPLY, or with one shell call first when the last message holds TOOL."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.reply({"models": []})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        contents = [json.dumps(item) for item in body.get("contents", [])]
        asked = max((i for i, text in enumerate(contents) if TOOL in text), default=None)
        parts = [{"text": REPLY}]
        if asked is not None and body.get("tools") and not any("functionResponse" in text for text in contents[asked:]):
            parts = [{"text": PROGRESS}, {"functionCall": {"name": "run_command", "args": {
                "CommandLine": "pwd", "WaitMsBeforeAsync": 3000, "toolSummary": "Show folder"}}}]
        self.reply({"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP", "index": 0}],
                    "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}})

    def reply(self, data):
        stream = "stream" in self.path
        raw = (f"data: {json.dumps(data)}\r\n\r\n" if stream else json.dumps(data)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Antigravity:
    def __init__(self, root: Path, python: str, agy: str):
        self.home, self.project, self.python, self.agy = root / "home", root / "project", python, agy
        settings = self.home / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        self.project.mkdir()
        settings.write_text(json.dumps({"modelProvider": "gemini", "trustedWorkspaces": [str(self.project)]}))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        self.server.requests = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "TERM": "dumb", "GEMINI_API_KEY": "local-check",
                    "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{self.server.server_port}"}

    def run(self, *command):
        done = subprocess.run([str(part) for part in command], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise RuntimeError(f"{Path(command[0]).name} failed: {done.stderr[-800:]}")
        return done.stdout

    def trace(self, *args):
        return self.run(self.python, "-I", "-m", "trace_memory.cli", *args)

    def ask(self, prompt, resume=False):
        """What each model request of this turn held."""
        self.server.requests.clear()
        self.run(self.agy, "--no-server", "--dangerously-skip-permissions", *(["--continue"] if resume else []), "-p", prompt)
        return [json.dumps(body) for body in self.server.requests if body.get("tools")]

    def saved(self, role, text):
        with closing(sqlite3.connect(self.project / ".agent-memory/memory.db")) as conn:
            return conn.execute("SELECT count(*) FROM transcript_messages WHERE role = ? AND instr(content, ?)",
                                (role, text)).fetchone()[0]


def checks(host: Antigravity) -> dict:
    out = {}
    host.run(shutil.which("git"), "init", "--quiet")
    host.trace("install", "--agent", "antigravity")
    host.ask(f"{FACT} {TOOL}")
    out["the message is saved once"] = host.saved("user", FACT) == 1
    out["the finished reply is saved once"] = host.saved("assistant", REPLY) == 1
    out["the note before a tool call is not saved as a reply"] = host.saved("assistant", PROGRESS) == 0
    host.ask(TOPIC)
    sent = host.ask(f"{QUESTION} {TOOL}")
    out["a new chat gets the memory"] = len(sent) == 2 and KNOWN in sent[0]
    out["one copy, also after a tool call"] = [text.count(KNOWN) for text in sent] == [1, 1]
    sent = host.ask(QUESTION, resume=True)
    out["still there, and not added again, on the next message"] = [text.count(KNOWN) for text in sent] == [1]
    sent = host.ask(TOPIC_QUESTION, resume=True)
    out["a new topic later in the chat gets its memory"] = TOPIC in sent[0]
    before = host.saved("user", QUESTION)
    host.ask(QUESTION, resume=True)
    out["the same words sent again are saved again"] = host.saved("user", QUESTION) == before + 1
    host.run(host.agy, "--no-server", "--continue", "-p", "/compact")
    out["sent again after the chat is shortened"] = KNOWN in host.ask(QUESTION, resume=True)[0]
    host.trace("service", "stop", "--agent", "antigravity")
    host.ask("Remember the paused marker ZEBRA.")
    out["paused: nothing is saved"] = host.saved("user", "ZEBRA") == 0
    host.trace("service", "start", "--agent", "antigravity")
    host.trace("uninstall", "--agent", "antigravity")
    host.ask("Remember the removed marker WALRUS.")
    out["uninstalled: nothing is saved"] = host.saved("user", "WALRUS") == 0
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default=sys.executable, help="interpreter that has trace-recall installed")
    parser.add_argument("--output", type=Path, required=True, help="a folder that does not exist yet")
    parser.add_argument("--agy", default=shutil.which("agy") or str(Path.home() / ".gemini/bin/agy"))
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    host = Antigravity(args.output.resolve(), args.python, args.agy)
    version = host.run(host.agy, "--version").strip()
    results = checks(host)
    (args.output / "result.json").write_text(json.dumps({"antigravity_cli": version, "checks": results}, indent=2) + "\n")
    for name, passed in results.items():
        print("PASS" if passed else "FAIL", name)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
