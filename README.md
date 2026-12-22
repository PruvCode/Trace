<p align="center">
  <img src="https://raw.githubusercontent.com/PruvCode/Trace/main/docs/assets/tracelogo.png" alt="TRACE Memory logo" width="180">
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

Upgrading an existing installation? Run `uvx --refresh --from trace-recall trace bootstrap` to get the latest version.

Choose **auto** on macOS or Linux. Select Claude Code or Codex, trusted folders and exclusions. Approve MiniLM if you want recall to find reworded questions (one 22 MB download). Each immediate child of a folder becomes a workspace unless Git or a `.trace-root` marker defines a closer boundary. Choose single-folder mode for one plain project.

In Codex, select **Review hooks** and approve only the printed TRACE command for `UserPromptSubmit` and `Stop`. Complete this once before using `codex exec`. A changed command can require another review.

Start a fresh chat. TRACE saves prompts and replies locally, indexes changed files in the background and supplies relevant context automatically. Stored memory is unencrypted. Your agent can send recalled text to its provider. Add `.trace-off` to exclude a folder. To revoke global automation, send **Disable TRACE automatic memory** in an enrolled chat. Existing data and separate project integrations remain.

Choose **project** for the earlier per-project setup, including OpenCode, Antigravity and Windows. It offers MiniLM too. In scripts, add `--minilm`. Use the printed executable path for optional CLI commands.

### 2. Optional CLI checks

```sh
trace doctor
trace record --type decision --message "Use three retry attempts."
trace context "retry attempts"
```

Chats are saved automatically, but a decision is only recorded when you or your agent record it. `trace decisions` lists likely ones from your saved chats so you can accept or reject each.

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
uvx --from trace-recall trace obsidian --vault "/path/to/vault" --graph --include-history --install-view
```

Run this from an indexed project. Choose a vault outside the project. In Obsidian Desktop, enable **TRACE Memory Explorer** in Community plugins and run **Open TRACE Memory Explorer**. The package includes the plugin. Rerun the export after upgrading to update the copy in your vault.

Omit `--include-history` for a code-only graph. History can include file paths, commit subjects and decision summaries. Review it before syncing. [Explorer guide](https://github.com/PruvCode/Trace/blob/main/docs/memory-explorer/USER_GUIDE.md)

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

[Back up first](https://github.com/PruvCode/Trace/blob/main/docs/release-lifecycle.md).
Repeat `uvx --refresh --from trace-recall trace bootstrap` once for automatic setup or in each project for project mode.
For separate CLI installs, [upgrade with your package manager](https://github.com/PruvCode/Trace/blob/main/docs/release-lifecycle.md#cli-packages).

**Remove**

`trace uninstall --all` detaches project integrations and keeps memory.
[Remove the runtime](https://github.com/PruvCode/Trace/blob/main/docs/release-lifecycle.md#cli-packages) after detaching all projects.

</details>

[Setup help](https://github.com/PruvCode/Trace/blob/main/docs/install-troubleshooting.md) · [Agent settings](https://github.com/PruvCode/Trace/blob/main/docs/universal-agents.md) · [Build from source](https://github.com/PruvCode/Trace/blob/main/docs/universal-agents.md#from-source)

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
[alternate wording or local embeddings](https://github.com/PruvCode/Trace/blob/main/docs/local-code-search.md).
Check source references and warnings when linked files change.

**Privacy**

The database is unencrypted. Keep `.agent-memory/`, `.trace-service/`,
agent settings and backups out of Git. Your agent may send recalled text to its provider.

[Architecture](https://github.com/PruvCode/Trace/blob/main/docs/architecture/README.md) · [Commands](https://github.com/PruvCode/Trace/blob/main/docs/reference.md) · [Benchmarks](https://github.com/PruvCode/Trace/blob/main/docs/benchmarks/README.md) · [Security](https://github.com/PruvCode/Trace/blob/main/SECURITY.md) · [Contributing](https://github.com/PruvCode/Trace/blob/main/CONTRIBUTING.md) · [Apache 2.0](https://github.com/PruvCode/Trace/blob/main/LICENSE) · [Notices](https://github.com/PruvCode/Trace/blob/main/NOTICE)
