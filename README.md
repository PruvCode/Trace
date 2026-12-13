# TRACE

TRACE gives coding agents local project memory across sessions. Find a
function and its callers, recover a past decision, or open the transcript or
Git evidence behind it from the terminal or an MCP client.

TRACE 0.1.x is an experimental research preview.

## Installation

Requires Git and Python 3.11 or newer.

**macOS and Linux**

```sh
git clone https://github.com/PruvCode/Trace.git
cd Trace
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt .
```

**Windows PowerShell**

```powershell
git clone https://github.com/PruvCode/Trace.git
cd Trace
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -c constraints.txt .
```

See [wheel installation](docs/universal-agents.md) or the
[Windows preview bundle](packaging/windows/START-HERE.txt) for other options.

## Quick start

In the project you want TRACE to remember, run:

```sh
trace init
trace record --type decision --message "Use three retry attempts."
trace context "retry attempts"
```

Try `trace lookup SYMBOL` to see a function and its callers.
Add `--edit "describe the change"` to rank files without modifying them.
Use `trace graph --impact PATH` to see which files may be affected.
The [offline walkthrough](examples/auth-debug) shows how to attach evidence.

To connect Codex, Claude Code, Antigravity, or OpenCode, run
`trace install --all` and `trace doctor` in your project. Review the hooks and
tool connection in your host, then start a fresh session. Keep the virtual
environment available while a host uses it. [Host setup and compatibility](docs/universal-agents.md)

## How search works

- **Code lookup** checks exact names in the code graph first. Broader queries
  search indexed code and may add optional local vectors.
- **Memory search** tries SQLite word matches, project query variants, then
  optional MiniLM on eligible misses. Results can include evidence links.
  An exhausted search says **No relevant memory found**.
- **Automatic recall** supplies a small amount of prior context to supported
  hosts using the code graph and keyword search.

TRACE stores memory in `.agent-memory/memory.db`. Keep that folder,
`.trace-service/`, and backups out of Git. Your coding host may send recalled
context to its configured model provider. [Privacy and security](SECURITY.md)

## Documentation

- [Search modes, query variants, and optional local models](docs/local-code-search.md)
- [Architecture and search flowchart](docs/architecture/retrieval.md)
- [Project rules, tasks, evidence, and Obsidian](docs/reference.md)
- [Back up, upgrade, or roll back](docs/release-lifecycle.md)
- [Benchmarks and results](docs/reference.md#measurement) and [preview changelog](CHANGELOG.md)

[Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
