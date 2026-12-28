"""Is one agent warned when a decision made with another agent no longer matches the code?

Runs two real agent programs in one project against a loopback model. A pass shows the text that reached the model
request. It does not show what a real model would do with it.

    python -m research.phase6.freshness_checks claude=PATH codex=PATH --mode auto --python INSTALLED_PYTHON --scratch NEWDIR
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from memory.local_directory import local_directory
from research.phase6 import live_checks

DECISION = "Always stop payment retries after 3 attempts."
CODE = "def charge():\n    return retry(times=3)\n"
CONSENT = ("from pathlib import Path; from trace_memory import enrollment as en; import sys;"
           "en.install(en.configure(Path(sys.argv[1])))")


class Host(live_checks.Host):
    """A host that can use automatic memory, whose hooks live in the user's own settings."""

    def __init__(self, name, binary, python, root, mode):
        super().__init__(name, binary, python, root)
        self.mode, home = mode, Path(self.env["HOME"])
        if name == "codex":
            shutil.rmtree(root / "codex")
            (home / ".codex").mkdir()
            self.root, self.env["CODEX_HOME"] = home, str(home / ".codex")
            (home / "codex").symlink_to(home / ".codex")  # Where ``project`` writes the model settings.
        elif name == "claude":
            self.env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")

    def command(self, project, *args, check=True):
        args = ["user,project,local" if a == "local" and self.mode == "auto" else a for a in args]
        return super().command(project, *args, check=check)

    def join(self, project: Path) -> None:
        """Use a project another host already set up. Automatic memory needs one typed consent instead."""
        if self.name == "opencode":
            self.project(project, git=False)
        elif self.mode == "project":
            self.trace(project, "install", "--agent", self.name)
        else:
            answers = ["auto", self.name, str(project), "", "", ""]
            subprocess.run([str(self.python), "-I", "-c", CONSENT, str(project)], input="\n".join(answers) + "\nno\n",
                           text=True, env=self.env, cwd=project, check=True, capture_output=True, timeout=60)
        if self.name == "codex":
            with (Path(self.env["CODEX_HOME"]) / "config.toml").open("a", encoding="utf-8") as handle:
                handle.write('model = "gpt-5.4"\nmodel_provider = "loopback"\n[model_providers.loopback]\n'
                             f'name = "fixture"\nbase_url = "{self.base}/v1"\nenv_key = "TRACE_LOOPBACK_KEY"\n'
                             'request_max_retries = 0\nstream_max_retries = 0\n'
                             f'[projects.{json.dumps(str(project))}]\ntrust_level = "trusted"\n')


def lines(request: str) -> dict[str, list[str]]:
    """Each delivered line that states the decision, by whether it carries a warning."""
    found = [part for part in re.split(r'\\+n', request) if DECISION[:-1] in part and part.startswith("- [")]
    return {"warned": [p[:200] for p in found if "STALE" in p], "plain": [p[:200] for p in found if "STALE" not in p]}


def database(project: Path) -> Path:
    return next((project / ".agent-memory").rglob("memory.db"))


def run(first: Host, second: Host, project: Path) -> dict:
    out: dict = {}
    project.mkdir()
    for command in (["init", "--quiet"], ["add", "."]):
        (project / "payments.py").write_text(CODE.replace("3", "1"), encoding="utf-8")
        first.command(project, shutil.which("git"), *command)
    first.command(project, shutil.which("git"), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "Start")
    for host in (first, second):
        host.join(project)
    done = threading.Event()

    def work():  # Stands in for the agent editing the file, because the fixture model calls no tools.
        while not done.wait(0.2):
            (project / "payments.py").write_text(CODE, encoding="utf-8")

    editor = threading.Thread(target=work)
    editor.start()
    try:
        first.ask(project, DECISION)
    finally:
        done.set()
        editor.join()
    time.sleep(1)
    with closing(sqlite3.connect(database(project))) as db:
        saved = db.execute("SELECT id, payload FROM events WHERE type = 'decision'").fetchall()
    out[f"1 {first.name} saved the decision with its file"] = len(saved) == 1 and "payments.py" in saved[0][1]
    first.trace(project, "decisions", "accept", str(saved[0][0]))
    ask = "Continue the payment retries work in payments.py"
    before, chat = second.ask(project, ask)
    out[f"2 {second.name} gets it without a warning"] = lines(before)
    (project / "payments.py").write_text(CODE.replace("3", "9"), encoding="utf-8")
    after, _ = second.ask(project, ask)
    out[f"3 {second.name} is warned after the code changed"] = lines(after)
    again, _ = second.ask(project, ask + " again", resume=chat)
    out["4 the chat that knew it is warned too"] = lines(again)
    ok = (out[f"1 {first.name} saved the decision with its file"] and lines(before)["plain"] and not lines(before)["warned"]
          and lines(after)["warned"] and not lines(after)["plain"] and lines(again)["warned"])
    return {"first": first.name, "second": second.name, "mode": first.mode, "passed": bool(ok), "checks": out}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hosts", nargs=2, help="NAME=PROGRAM, in the order they work")
    parser.add_argument("--mode", choices=("auto", "project"), default="auto")
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    if args.hosts[0].startswith("opencode"):
        parser.error("start with claude or codex: OpenCode saves the last reply in the background")
    root = local_directory(args.scratch)
    hosts = []
    for number, (name, binary) in enumerate(item.split("=", 1) for item in args.hosts):
        (root / str(number)).mkdir(parents=True)
        hosts.append(Host(name, Path(binary).resolve(), args.python.absolute(), root / str(number), args.mode))
    result = run(*hosts, root / "shop")
    print(json.dumps(result, indent=1, ensure_ascii=False))
    raise SystemExit(not result["passed"])


if __name__ == "__main__":
    main()
