<p align="center">
  <img src="docs/assets/tracelogo.png" alt="TRACE Memory logo" width="180">
</p>

<h1 align="center">TRACE Memory</h1>

<p align="center">
  <a href="https://pypi.org/project/trace-recall/"><img src="https://img.shields.io/pypi/v/trace-recall.svg" alt="PyPI"></a>
  <a href="https://github.com/PruvCode/Trace/actions/workflows/ci.yml"><img src="https://github.com/PruvCode/Trace/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
</p>

Save project decisions, find code and pick up where another coding agent left off.
TRACE keeps each project's memory in a local SQLite database.

## Installation

**You'll need** Git, [uv](https://docs.astral.sh/uv/) and Python 3.11–3.13 with SQLite FTS5.
[Tested](https://github.com/PruvCode/Trace/actions/runs/50010662735) on macOS (Apple silicon and Intel), Linux (x64 and ARM64) and Windows x64.

### 1. Run in a trusted project

```sh
uvx --from trace-recall trace bootstrap
```

**Local 0.1.3 candidate.** The public command installs the published version. For a local test, select the candidate wheel as the package source first.

Choose **auto** on macOS or Linux. Select Claude Code or Codex, trusted folders and exclusions. Approve MiniLM for local semantic search if you want it. Each immediate child of a folder becomes a workspace unless Git or a `.trace-root` marker defines a closer boundary. Choose single-folder mode for one plain project.

In Codex, select **Review hooks** and approve only the printed TRACE command for `UserPromptSubmit` and `Stop`. Complete this once before using `codex exec`. A changed command can require another review.

Start a fresh chat. TRACE saves prompts and replies locally, indexes changed files in the background and supplies relevant context automatically. Stored memory is unencrypted. Your agent can send recalled text to its provider. Add `.trace-off` to exclude a folder. To revoke global automation, send **Disable TRACE automatic memory** in an enrolled chat. Existing data and separate project integrations remain.

Choose **project** for the earlier per-project setup, including OpenCode, Antigravity and Windows. Use the printed executable path for optional CLI commands.

### 2. Optional CLI checks

```sh
trace doctor
trace record --type decision --message "Use three retry attempts."
trace context "retry attempts"
```

The last command should return your decision. In a new chat in the same project, ask “How many retries did we choose?”

### 3. Optional code lookup

```sh
trace index
trace lookup refresh_token
trace graph --impact src/auth.py
```

Use your own symbol and file path.

### 4. Visualize project memory in Obsidian (optional)

```sh
trace obsidian --vault "/path/to/vault" --graph --include-history --install-view
```

Open **TRACE Memory Explorer** in Obsidian to inspect structural, episodic,
transcript metadata, Git commit, and historical-reference layers with an
interactive force-directed graph and evidence inspector. The existing Tree View
is preserved. Keep the vault outside the indexed project. History can include file paths, commit subjects and decision summaries. Review it before syncing. See [USER_GUIDE.md](docs/memory-explorer/USER_GUIDE.md).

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
Repeat `uvx --refresh --from trace-recall trace bootstrap` once for automatic setup or in each project for project mode.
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
Check source references and warnings when linked files change.

**Privacy**

The database is unencrypted. Keep `.agent-memory/`, `.trace-service/`,
agent settings and backups out of Git. Your agent may send recalled text to its provider.

[Architecture](docs/architecture/README.md) · [Commands](docs/reference.md) · [Benchmarks](docs/benchmarks/README.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE) · [Notices](NOTICE)
