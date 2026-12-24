"""Does what one agent was told reach the other two in the same project?

Runs the real Codex, Claude Code and OpenCode programs against a loopback model. A pass shows what reached the
model request. It does not show what a real model would do with it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from research.phase6 import live_checks

FACTS = {
    "codex": ("We decided the invoice retry limit is 7 attempts because the bank gateway drops requests.",
              "What is the invoice retry limit and why?", "limit is 7 attempts"),
    "claude": ("We rejected MongoDB for the ledger because it lacked multi-row transactions.",
               "Why did we reject MongoDB for the ledger?", "lacked multi-row transactions"),
    "opencode": ("We decided avatar uploads are capped at 4 megabytes because phones time out.",
                 "What is the avatar upload cap and why?", "capped at 4 megabytes"),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FACTS:
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    root = args.scratch.resolve()
    root.mkdir(parents=True)
    hosts, project = {}, root / "shared"
    for name in FACTS:
        (root / name).mkdir()
        hosts[name] = live_checks.Host(name, getattr(args, name).resolve(), args.python.absolute(), root / name)
        hosts[name].project(project, git=not hosts.keys() - {name})
    out = {}
    for teller, (fact, question, expected) in FACTS.items():
        hosts[teller].ask(project, fact)
        assert hosts[teller].saved(project, expected), f"{teller} did not save its message"
        for reader in FACTS.keys() - {teller}:
            out[f"{teller} to {reader}"] = expected in hosts[reader].ask(project, question)[0]
    for name, host in hosts.items():
        host.trace(project, "uninstall", "--agent", name, check=False)
        host.server.shutdown()
    print(json.dumps(dict(sorted(out.items())), indent=1))
    raise SystemExit(not all(out.values()))


if __name__ == "__main__":
    main()
