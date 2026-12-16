# TRACE

TRACE is a local-first persistent engineering memory and adaptive context-management layer for coding agents. It preserves project decisions across sessions, indexes repository structure, verifies evidence against current source files, and selects bounded context so agents spend fewer tokens rediscovering prior work.

TRACE 0.1.x is a research preview under active development.

## Key capabilities

- **Persistent project memory** in a per-repository SQLite + FTS5 store (`.agent-memory/memory.db`).
- **Cross-session continuity** capturing decisions, attempts, investigations, and transcript history.
- **Repository intelligence** with multi-language Tree-sitter symbol/call graphs, stack-trace resolution, and implementation-to-test linking.
- **Historical decision recovery** with authority tracking, decision supersession, and file-hash freshness checks.
- **Model-adaptive context delivery** (opt-in) via a canonical intermediate representation (`MemoryItem` / `RequirementAtom`) and model-specific renderers (`R0`–`R5`).
- **Intelligent context budgeting** with necessity routing, mandatory-constraint preservation, and verified-epoch delivery receipts.
- **Evidence-backed retrieval** calibrating `SUPPORTED`, `PARTIALLY_SUPPORTED`, `RELATED_CANDIDATE`, `CONFLICTING_EVIDENCE`, `AMBIGUOUS`, and `INSUFFICIENT_EVIDENCE` outcomes.
- **Local-first storage** with best-effort secret redaction and optional CPU-only local semantic search.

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

See [wheel installation](docs/universal-agents.md) or the [Windows preview bundle](packaging/windows/START-HERE.txt) for additional setup options. Add `--optional` `[semantic]` extras (`python -m pip install -c constraints.txt '.[semantic]'`) only if using optional local ONNX embeddings.

## Quick start

Run these commands inside a project directory you want TRACE to manage:

```sh
trace init
trace install --all
trace doctor
trace record --type decision --message "Use three retry attempts with exponential backoff."
trace context "retry attempts"
trace brief --query "Update request retry handling"
```

Useful code-intelligence commands:

- `trace lookup SYMBOL` — look up definitions, resolved callers/callees, and linked decisions.
- `trace lookup "describe change" --edit "task"` — rank candidate edit locations conservatively.
- `trace graph --impact PATH` — inspect files and tests affected by changes to a path or symbol.
- See [`examples/auth-debug`](examples/auth-debug) for an offline evidence walkthrough.

Keep the `.venv` environment intact while coding agents invoke TRACE hooks or MCP servers.

## Supported coding agents

| Client | Integration type | Automatic capture & delivery | Default / opt-in notes |
| --- | --- | --- | --- |
| **Codex** | Native hooks + stdio MCP | `UserPromptSubmit` & `Stop` hooks in `.codex/hooks.json` | Requires trusting project hooks; conservative legacy brief by default |
| **Claude Code** | Native hooks + stdio MCP | `UserPromptSubmit` & `Stop` hooks in `.claude/settings.local.json` | Approve project and MCP server in Claude Code |
| **Google Antigravity** | Native hooks + stdio MCP | `PreInvocation` hook in `.agents/hooks.json` | Uses host `ephemeralMessage` field; check compatibility on upgrades |
| **OpenCode (1.x / 2.x)** | Native plugin + read-only DB monitor + stdio MCP | Plugin context hook + `opencode.json` setup | Default MCP tool catalog is `core` (4 tools); opt-in `minimal` (`expand_memory`) or `none` |
| **Compatible MCP clients** | Manual stdio MCP | No automatic capture/injection hooks | Run `trace init` and point stdio MCP config at `trace mcp` |

See [TRACE for coding agents](docs/universal-agents.md) for host verification details, rollback, and OpenCode tool catalog options.

## How TRACE works

```text
User request
    ↓
Necessity assessment
    ↓
Historical memory + repository intelligence
    ↓
Evidence verification
    ↓
Model-adaptive context selection
    ↓
Minimum sufficient context delivery
    ↓
Coding agent
```

Core production defaults remain conservative (`TRACE_CONTEXT_DELIVERY_MODE=legacy` and `TRACE_OPENCODE_TOOL_CATALOG=core`). Model-adaptive delivery (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`) and reduced tool catalogs (`minimal` / `none`) can be enabled via environment variables or `.agent-memory/context_delivery.json`.

## Token efficiency

When enabled and matched to task needs, TRACE aims to reduce redundant context and repeated repository exploration through:

- **Avoiding irrelevant memory injection** via necessity assessment (`BYPASS` on self-contained tasks).
- **Supplying targeted repository evidence** using multi-channel ranking and verified code-to-test links.
- **Reducing duplicated context** through content-hash and verified-epoch delivery tracking (`DeliveryReceipt`).
- **Selecting an appropriate representation for the model** (structured briefs, compact constraint packets, or source-backed notes) while keeping mandatory constraints intact.
- **Avoiding unnecessary retrieval operations** using compact or plugin-backed delivery modes when an automatic brief suffices.
- **Preserving verified historical decisions** across compactions and fresh sessions with supersession and freshness checks.

Token impact varies strongly with model capability, prompt prefix caching, and task difficulty. Measured Phase 13 comparisons against native baselines, native session resume, and maintained project notes — including sample sizes, statistical tests, and unresolved regressions/failures — are published in the [benchmark documentation](docs/benchmarks/README.md).

## Privacy

- **Local storage:** Memory is stored per project in `.agent-memory/memory.db` (and service state in `.trace-service/`). Keep both directories and database backups out of Git.
- **Local execution vs. model transmission:** Indexing, SQLite search, structural graph construction, and optional ONNX vector search run locally. Once recalled context is delivered to your coding host, that host may include it in requests sent to its configured model provider.
- **Pause capture:** Run `trace service stop --agent <host>` (or set `TRACE_DISABLE_HOOKS=1` in the host environment for Codex/Claude Code/Antigravity).
- **Uninstall or wipe:** Run `trace uninstall --all` to remove host registrations while preserving `.agent-memory/memory.db`, or `trace reset --yes` to wipe stored project memory after backing up with `trace backup PATH`.
- **Sensitive data:** Automated secret redaction is best-effort. Avoid enabling automatic capture on secrets-heavy directories without auditing what enters `.agent-memory/`. See [Security Policy](SECURITY.md).

## Further documentation

- [Retrieval & Context Architecture](docs/architecture/retrieval.md)
- [Benchmarks & Phase 13 Evaluation](docs/benchmarks/README.md)
- [Supported Coding Agents & Setup](docs/universal-agents.md)
- [Local Code Search & Optional Semantic Models](docs/local-code-search.md)
- [CLI Reference, Rules, and Obsidian](docs/reference.md)
- [Install, Upgrade, Backup & Rollback](docs/release-lifecycle.md)
- [Changelog](CHANGELOG.md) · [Security Policy](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [License](LICENSE)
