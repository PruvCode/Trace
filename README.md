# TRACE Memory

[![PyPI](https://img.shields.io/pypi/v/trace-recall.svg)](https://pypi.org/project/trace-recall/)
[![CI](https://github.com/PruvCode/Trace/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/PruvCode/Trace/actions/workflows/ci.yml)

Save project decisions, find code and pick up where another coding agent left off.
TRACE keeps each project's memory in a local SQLite database.

## Installation

**You'll need** Git, [uv](https://docs.astral.sh/uv/) and Python 3.11–3.13 with SQLite FTS5.
[Tested](https://github.com/PruvCode/Trace/actions/runs/50010662735) on macOS (Apple silicon and Intel), Linux (x64 and ARM64) and Windows x64.

### 1. Run in a trusted project

```sh
uvx --from trace-recall trace bootstrap
```

Bootstrap installs TRACE and configures detected **Codex, Claude Code, OpenCode and Antigravity** clients.
No API key or model download required.

- Append `--preview` to see changes first or `--agent codex` to select a client.
- Review permissions in your client and start a fresh session.
- **Use the printed path for `trace` below.** Bootstrap leaves PATH unchanged.

### 2. Check that memory works

```sh
trace doctor
trace record --type decision --message "Use three retry attempts."
trace context "retry attempts"
```

The last command should return your decision. In a new chat in the same project, ask “How many retries did we choose?”

### 3. Explore your code

```sh
trace index
trace lookup refresh_token
trace graph --impact src/auth.py
```

Use your own symbol and file path.

<details>
<summary>Other installs, upgrades and removal</summary>

Choose one CLI installer. Use pip in a dedicated virtual environment.

| Installer | Command |
| --- | --- |
| uv | `uv tool install trace-recall` |
| pipx | `pipx install trace-recall` |
| pip | `pip install trace-recall` |

Run `trace init` for local use or `trace install --all` for agents.
Run `trace mcp` for other clients.

**Upgrade**

[Back up first](docs/release-lifecycle.md).
Repeat `uvx --refresh --from trace-recall trace bootstrap` in each project.
For separate CLI installs, [upgrade with your package manager](docs/release-lifecycle.md#cli-packages).

**Remove**

`trace uninstall --all` detaches project integrations and keeps memory.
[Remove the runtime](docs/release-lifecycle.md#cli-packages) after detaching all projects.

</details>

[Setup help](docs/install-troubleshooting.md) · [Agent settings](docs/universal-agents.md) · [Build from source](docs/universal-agents.md#from-source)

## How it works

```mermaid
flowchart TD
  A["Agent hooks or CLI"] --> B["Decisions and conversations"]
  C["Project files"] --> D["Symbols, calls and imports"]
  B --> E[("Project SQLite database")]
  D --> E
  E --> F["Search and check evidence"]
  G["Optional local models"] -.-> F
  F --> H["CLI, agent context or MCP tools"]
```

Search by symbol or keyword first. On weak matches, TRACE can try
[alternate wording or local embeddings](docs/local-code-search.md).
Check source references and warnings when linked files change. See [external benchmark results](docs/benchmarks/README.md) (`https://trace-memory.vercel.app/benchmarks`) for current main-branch verification (`trace-recall==0.1.2` + Stage C retrieval & budget fixes).

**Privacy**

The database is unencrypted. Keep `.agent-memory/`, `.trace-service/`,
agent settings and backups out of Git. Your agent may send recalled text to its provider.

[Architecture](docs/architecture/README.md) · [Commands](docs/reference.md) · [Benchmarks](docs/benchmarks/README.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE) · [Notices](NOTICE)
