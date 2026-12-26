"""Do real agent programs learn about TRACE, and are decisions saved and brought to the user for review?

Runs Codex, Claude Code or OpenCode against a loopback model. A pass shows what TRACE stored and what reached the
model request. It does not show what a real model would do with it.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from research.phase6 import live_checks

CHOICES = ["Let's use Postgres for the job queue.", "Never log the customer email address.",
           "Don't retry POST requests to the billing service.", "Always store amounts in integer cents.",
           "Let's use tabs in every Makefile."]

QUESTIONS = ("Which database?\n1. SQLite\n2. Postgres\n\nWhich login method?\n1. Sessions\n2. JWT\n\n"
             "Which host?\n1. AWS\n2. Fly.io")


def run(host: live_checks.Host) -> dict:
    out, project = {}, host.project(host.root / "project")
    first, _ = host.ask(project, "hello")
    out["1 a greeting introduces TRACE"] = "INTRODUCTION] TRACE Memory runs in this project" in first
    out["2 nothing to review yet"] = "DECISION REVIEW]" not in first

    done = threading.Event()

    def work():  # Stands in for the agent editing a file, because the fixture model calls no tools.
        while not done.wait(0.2):
            (project / "jobs.py").write_text("def connect():\n    return 'postgres'\n", encoding="utf-8")

    editor = threading.Thread(target=work)
    editor.start()
    try:
        host.ask(project, CHOICES[0])
        assert host.saved(project, CHOICES[0])
    finally:
        done.set()
        editor.join()
    for text in CHOICES[1:]:
        host.ask(project, text)
        assert host.saved(project, text)
    for _ in range(40):  # OpenCode saves the last reply in the background.
        if host.rows(project)[-1][0] == "assistant":
            break
        time.sleep(0.25)
    told, _ = host.ask(project, "What is next?")
    rows = [row for row in map(json.loads, host.trace(project, "decisions").splitlines()) if row.get("saved")]
    changed = rows[0].get("changed", {}) if rows else {}
    out["3 decisions saved without asking"] = len(rows)
    out["4 changed file and definition attached"] = "jobs.py" in changed.get("files", []) and "connect" in changed.get("definitions", [])
    out["5 agent told to ask the user"] = "DECISION REVIEW]" in told and all(text[:20] in told for text in CHOICES)
    for row in rows:
        host.trace(project, "decisions", "accept", row["id"], "--reply", "keep them all")
    out["6 no request after the review"] = "DECISION REVIEW]" not in host.ask(project, "And after that?")[0]
    # The fixture model has one fixed reply, so the agent's questions are written into its chat as the saved reply.
    if host.name != "opencode":
        _, session = host.ask(project, "Plan the service")
        with closing(sqlite3.connect(project / ".agent-memory/memory.db")) as db, db:
            db.execute("UPDATE transcript_messages SET content = ? WHERE id = (SELECT max(id) FROM transcript_messages"
                       " WHERE role = 'assistant')", (QUESTIONS,))
        unclear, _ = host.ask(project, "option 2", resume=session)
        out["7 an unclear answer is handed to the agent"] = "- ANSWER] The user's reply points at something" in unclear and all(
            offer in unclear.replace("\\u2192", "→") for offer in ("Which database? → Postgres", "Which host? → Fly.io"))
        with closing(sqlite3.connect(project / ".agent-memory/memory.db")) as db, db:
            db.execute("UPDATE transcript_messages SET content = ? WHERE id = (SELECT max(id) FROM transcript_messages"
                       " WHERE role = 'assistant')", (QUESTIONS,))
        host.ask(project, "option 2, option 2, option 1", resume=session)
        listed = host.trace(project, "decisions")
        out["8 each answer saved with its own question"] = all(text in listed for text in (
            "Which database? \\u2192 Postgres", "Which login method? \\u2192 JWT", "Which host? \\u2192 AWS"))
    host.trace(project, "uninstall", "--all")
    out["9 silent after uninstall"] = "TRACE PROJECT MEMORY" not in host.ask(project, "hello again")[0]
    host.server.shutdown()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=live_checks.HOSTS)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    root = args.scratch.resolve()
    root.mkdir(parents=True)
    out = run(live_checks.Host(args.host, args.binary.resolve(), args.python.absolute(), root))
    print(json.dumps({"host": args.host, "checks": out}, indent=1))


if __name__ == "__main__":
    main()
