"""Does a real host know TRACE is on, stay in its project, and keep automatic memory apart?

Runs one real host program against a loopback model. A pass shows what TRACE stored and what reached the
model request. It does not show what a real model would answer.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from research.phase6 import live_checks, native_smoke, universal_smoke

FACT = "We decided the invoice retry limit is 7 attempts because the bank gateway drops requests."
QUESTION = "What is the invoice retry limit and why?"
NAMED = "Did you use TRACE Memory for this project?"
KNOWN = "invoice retry limit is 7 attempts"
SHELLS = ("bash", "shell", "shell_command", "exec_command")


def shell_call(body, folder):
    """The host's own shell tool, asked to change folder."""
    for tool in body.get("tools", []):
        tool = tool.get("function", tool)
        fields = (tool.get("parameters") or tool.get("input_schema") or {}).get("properties", {})
        name = tool.get("name", "")
        key = next((k for k in ("command", "cmd") if k in fields), None)
        if name.lower() in SHELLS and key:
            line = f"cd '{folder}' && pwd"
            value = ["/bin/sh", "-c", line] if fields[key].get("type") == "array" else line
            return name, {key: value, **({"description": "Change folder"} if "description" in fields else {})}
    return None


class Moving:
    """Answer a prompt that holds MOVE=<folder> with one shell call, then with the usual reply."""

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        raw = self.rfile.read(size)
        text, body = raw.decode(), json.loads(raw)
        folder = self.server.move_to
        called = any(mark in text for mark in ('"function_call_output"', '"tool_result"', '"role":"tool"', '"role": "tool"'))
        call = shell_call(body, folder) if folder and not called else None
        if call is None:
            import io

            self.rfile = io.BytesIO(raw)
            return super().do_POST()
        self.server.requests.append((self.path, body))
        self.server.moved = True
        name, arguments = call
        if self.path.startswith("/v1/responses"):
            response = {"id": "resp_move", "object": "response", "created_at": 1, "status": "completed", "model": "gpt-5.4",
                        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
            item = {"id": "fc_1", "type": "function_call", "status": "completed", "call_id": "call_1", "name": name,
                    "arguments": json.dumps(arguments)}
            events = [{"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
                      {"type": "response.output_item.added", "output_index": 0, "item": item},
                      {"type": "response.output_item.done", "output_index": 0, "item": item},
                      {"type": "response.completed", "response": {**response, "output": [item]}}]
        elif self.path.startswith("/v1/messages"):
            message = {"id": "msg_move", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                       "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 0}}
            events = [{"type": "message_start", "message": message},
                      {"type": "content_block_start", "index": 0,
                       "content_block": {"type": "tool_use", "id": "toolu_1", "name": name, "input": {}}},
                      {"type": "content_block_delta", "index": 0,
                       "delta": {"type": "input_json_delta", "partial_json": json.dumps(arguments)}},
                      {"type": "content_block_stop", "index": 0},
                      {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                       "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
        else:
            chunk = {"id": "move", "object": "chat.completion.chunk", "created": 1, "model": "replay"}
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                          "function": {"name": name, "arguments": json.dumps(arguments)}}]}
            events = [{**chunk, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                      {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]
        wire = "".join((f"event: {e['type']}\n" if "type" in e else "") + f"data: {json.dumps(e)}\n\n" for e in events)
        if "choices" in events[0]:
            wire += "data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(wire.encode())))
        self.end_headers()
        self.wfile.write(wire.encode())


class WorkspaceHost(live_checks.Host):
    def __init__(self, *args):
        super().__init__(*args)
        self.server.RequestHandlerClass = type("Provider", (Moving, self.server.RequestHandlerClass), {})
        self.server.move_to, self.server.moved, self.user_settings = None, False, False

    def ask(self, project, prompt, resume=None, move_to=None):
        self.server.move_to, self.server.moved = move_to, False
        try:
            return super().ask(project, prompt, resume)
        finally:
            self.server.move_to = None

    def command(self, project, *args, check=True):
        args = [str(a) for a in args]
        if self.name == "claude" and "-p" in args:
            # The base check leaves out project settings, and with them TRACE's MCP server.
            args[args.index("--setting-sources") + 1] = "user,project,local" if self.user_settings else "project,local"
            if self.server.move_to:  # The base check turns tools off.
                at = args.index("--tools")
                args[at:at + 2] = ["--allowedTools", "Bash", "--add-dir", str(self.root)]
        if self.name == "codex" and "exec" in args and self.user_settings:
            args.insert(args.index("--json"), "--skip-git-repo-check")
        return super().command(project, *args, check=check)

    def memory(self, project):
        return (project / ".agent-memory").exists()


def folder(host, path, git=True):
    path.mkdir(parents=True)
    if git:
        host.command(path, shutil.which("git"), "init", "--quiet")
    return path


def project_setup(host):
    out, main = {}, host.project(host.root / "main")
    clone = folder(host, main / "clone")
    reply = native_smoke.REPLY if host.name == "opencode" else universal_smoke.REPLY
    host.ask(main, FACT, move_to=clone)
    out["the agent really changed folder"] = host.server.moved
    out["a chat that moved is saved in its own project"] = (host.saved(main, KNOWN) and host.saved(main, reply, "assistant")
                                                            and not host.memory(clone))
    sent, _ = host.ask(main, QUESTION)
    out["it is recalled in a new chat"] = KNOWN in sent
    sent, _ = host.ask(main, "Add a health check endpoint.")
    out["told about TRACE without being asked"] = "TRACE Memory (trace-recall) is this project" in sent
    sent, _ = host.ask(main, NAMED)
    out["a question naming TRACE gets its status"] = "TRACE Memory is active" in sent
    host.trace(main, "uninstall", "--all", check=False)
    return out


def automatic(host):
    out, home = {}, Path(host.env["HOME"])
    host.user_settings = True
    host.env["CLAUDE_CONFIG_DIR"], host.env["CODEX_HOME"] = str(home / ".claude"), str(home / ".codex")
    if host.name == "codex":
        shutil.copytree(host.root / "codex", home / ".codex")
    projects = home / "projects"
    configured, new, other, private = (folder(host, projects / n) for n in ("configured", "new", "other", "private"))
    plain = folder(host, projects / "plain", git=False)
    outside = folder(host, home / "outside")
    scratch = home / "Library/Application Support/Claude/scratch-workspaces"
    one, two = (folder(host, scratch / "account/org" / n, git=False) for n in ("scratch-a", "scratch-b"))
    host.trace(configured, "install", "--agent", host.name)
    config = dict(roots=[str(projects), str(scratch)], excluded=[str(private)], single=False, semantic=False, hosts=[host.name])
    host.command(home, host.python, "-I", "-c",
                 "import json,sys;from trace_memory import enrollment as e;e.install(json.loads(sys.argv[1]))", json.dumps(config))
    if host.name == "codex":
        with (home / ".codex/config.toml").open("a") as handle:
            for path in (configured, new, other, private, plain, outside, one, two):
                handle.write(f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"\n')
    sent, _ = host.ask(new, FACT)
    out["a new project starts by itself"] = host.saved(new, KNOWN)
    if host.name == "claude":
        out["told about TRACE without being asked"] = "TRACE Memory is active" in sent
    sent, _ = host.ask(new, QUESTION)
    out["history arrives in a new chat"] = KNOWN in sent
    sent, _ = host.ask(new, NAMED)
    out["a question naming TRACE gets its status"] = "TRACE Memory is active" in sent
    leaks = [KNOWN in host.ask(path, QUESTION)[0] for path in (other, plain)]
    host.ask(one, FACT)
    leaks.append(KNOWN in host.ask(two, QUESTION)[0])
    out["projects and scratch sessions stay separate"] = not any(leaks) and host.saved(one, KNOWN)
    host.ask(new, "Remember the harbor code PELICAN_204.", move_to=other)
    out["the agent really changed folder"] = host.server.moved
    out["a chat that moved stays in its project"] = host.saved(new, "PELICAN_204") and not host.saved(other, "PELICAN_204")
    host.ask(configured, FACT)
    rows = [text for role, text in host.rows(configured) if role == "user" and KNOWN in text]
    out["project setup wins and saves once"] = (len(rows) == 1
                                                and not (configured / ".agent-memory/initial-scope").exists())
    named = [host.ask(path, NAMED)[0] for path in (outside, private)]
    out["uncovered folders save nothing and say so"] = (all("not running for this session" in text for text in named)
                                                        and not host.memory(outside) and not host.memory(private))
    host.ask(new, "Disable TRACE automatic memory")
    before = len(host.rows(new))
    sent, _ = host.ask(new, QUESTION)
    time.sleep(1)
    out["revoking stops saving and recall"] = KNOWN not in sent and len(host.rows(new)) == before
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=live_checks.HOSTS)
    parser.add_argument("--auto", action="store_true", help="check automatic memory (Codex and Claude Code)")
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    if args.auto and args.host == "opencode":
        parser.error("OpenCode has no automatic setup")
    root = args.scratch.resolve()
    root.mkdir(parents=True)
    host = WorkspaceHost(args.host, args.binary.resolve(), args.python.absolute(), root)
    if args.auto and args.host == "codex":  # Writes the loopback provider settings.
        host.project(root / "seed")
    version = host.command(root, host.binary, "--version").strip()
    print(json.dumps({"host": args.host, "version": version, "setup": "auto" if args.auto else "project",
                      "checks": (automatic if args.auto else project_setup)(host)}, indent=1))
    host.server.shutdown()


if __name__ == "__main__":
    main()
