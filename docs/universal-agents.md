# TRACE for coding agents

## Install the package

Run this in a trusted project with Git, uv and Python 3.11–3.13 with SQLite FTS5.

```sh
uvx --from trace-recall trace bootstrap
```

Use the printed executable path for `trace doctor`. Keep the base Python installed.
Approve integrations in the host and restart it. If no client is detected,
you can still use the CLI. Rerun bootstrap after installing a client.

| Option | Use |
| --- | --- |
| `--preview` | Inspect changes without writing project settings. uv may populate its cache. |
| `--interactive` | Ask before installation. |
| `--agent codex` | Choose a client. Repeat for `claude`, `opencode` or `antigravity`. |
| `--minilm` | Download the 22 MB MiniLM model once for better recall. `--no-minilm` skips the question. |
| `--project PATH` | Select a different project. |
| `--non-interactive --json` | Read the stage, agent states and executable in automation. |

Already installed with [pip, pipx or uv tool](../README.md#installation)?
Run `trace install --all` in each project. Avoid registering a temporary
`pipx run` or `uvx` executable directly. Bootstrap creates a persistent runtime.
Keep the older `trace` distribution in a separate environment.

For an offline install, verify the wheel against the
[release checksums](https://github.com/PruvCode/Trace/releases) and prepare
[local dependencies](install-troubleshooting.md). Use the real wheel path in
`uvx --no-config --no-build --from "/path/to/reviewed.whl" trace bootstrap`.

## Host support

| Host | Capture and recall | Native configuration and verification |
| --- | --- | --- |
| Codex | `UserPromptSubmit` captures the prompt and injects prior-session context. `Stop` captures the final reply when supplied. | `.codex/hooks.json` and `.codex/config.toml`. Windows CLI 0.163.0 verified with a loopback provider. Trust the project, review the hooks in `/hooks` or desktop settings, and restart. [Hooks](https://learn.chatgpt.com/docs/hooks) · [MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| Claude Code | `UserPromptSubmit` captures the prompt and injects prior-session context. `Stop` captures the final reply. | `.claude/settings.local.json` and `.mcp.json`. Windows CLI 2.1.295 verified with a loopback provider. Approve the project and its MCP server through Claude Code. [Hooks](https://code.claude.com/docs/en/hooks) · [MCP](https://code.claude.com/docs/en/mcp) |
| Google Antigravity | `PreInvocation` captures user prompts and can supply ephemeral context. Repeated prompt text in one conversation is captured once. Use a local project with one mounted workspace path. | `.agents/hooks.json` and `.agents/mcp_config.json`. See the Windows App and native CLI results below. [Hooks](https://antigravity.google/docs/hooks) · [MCP](https://antigravity.google/docs/mcp) |
| OpenCode 1.x and 2.x | Existing read-only capture monitor and native model-context plugin. | `opencode.json` and TRACE's local plugin. Native 2.2.5 coverage includes managed service, capture, injection, MCP evidence, and teardown. See [OpenCode compatibility](#compatibility-matrix) for earlier native verification. [Plugin configuration](https://opencode.ai/docs/plugins/) · [V2 hook migration](https://opencode.ai/v2/docs/build/plugins/migrate-v1/) |
| Other local MCP clients | Search and record through explicit tool calls. | Run `trace init` and `trace mcp`. Copy the executable and argument list to the client's stdio settings. No automatic hooks are registered. |

### Antigravity verification

- **Windows App 2.34.0, signed in.** In a disposable single-folder project,
  explicit MCP calls recorded and retrieved a synthetic decision with Git
  evidence. A separate native test saved a synthetic prompt once after
  duplicate submissions. A fresh conversation received the previously
  stored marker through host context and answered without tool calls.
  The test also covered two-way project isolation, preview, pause and
  resume, reset, and uninstall followed by an App restart.
- **Windows native CLI 1.5.9.** The CLI captured a synthetic prompt and
  loaded the project MCP registration. Automated payload tests checked the
  hook response format. Signed-in model recall was verified in the App.

These checks used audit revision
`9763372cdbdb67323a612ca751ee2d08b23a5c04`. TRACE's Antigravity adapter uses
the host's deprecated `ephemeralMessage` field for automatic delivery. Other
App versions, IDE sessions, and hosted sessions need their own verification.

### Storage, search, and automatic delivery

Saved history persists locally for the project. An explicitly called MCP
tool can search it even when an older item is absent from automatic
context, provided the MCP connection is enabled. Native capture saves
supported activity through a hook or monitor. Automatic delivery builds a
separate bounded context for the next eligible request. The native hooks
use up to four context items and 3,000 characters. Unrelated recent
sessions can displace older material. For a specific record, use a focused
query with `search_events`, `search_context`, `expand_memory`, or the CLI.

For OpenCode integrations, optional environment variables or
`.agent-memory/context_delivery.json` can tune schema overhead and adaptive
formatting while keeping conservative defaults unchanged:

- `TRACE_OPENCODE_TOOL_CATALOG`: `core` (default 4-tool set: `record_event`, `search_events`, `search_transcripts`, `get_transcript_session`), `minimal` (`expand_memory` read-only expansion tool), `none` (omit TRACE MCP registration when using automatic plugin briefs alone).
- `TRACE_CONTEXT_DELIVERY_MODE`: `legacy` (default) or `adaptive` (enables necessity gating, model-adaptive representation selection `R0`–`R5`, and content-hash/epoch delivery tracking).
- `TRACE_CONTEXT_BUDGET`: soft reference-token budget for adaptive rendering (default `256`; mandatory constraints never silently dropped).

Executable engineering rules use the separate
[Git approval model](reference.md#project-rules-approved-engineering-notes).
Review the source and apply repository controls before using a rule as a
required check.

These integrations run where the project and TRACE interpreter are available.
Hosted ChatGPT Work and cloud coding sessions are outside the local installer’s
scope. A Codex desktop or IDE session must be using a compatible local runtime.

All hosts use the existing `.agent-memory/memory.db` and its structural,
transcript, and event APIs. The first structural MCP lookup builds or refreshes
the code index. Native hook session IDs carry a host prefix, so IDs can be
shared with `trace task bind-session` without colliding across agents. Sessions
captured by older native-hook builds get a bindable marker when they next
capture a message. Hooks store text
from bounded event payloads and use native host outputs for recall. They leave
raw host transcript files alone.

## Manage an installation

| Command | Behavior |
| --- | --- |
| `trace doctor` | Reports local registration, detected binaries, and pending or changed configuration. Check hook trust and MCP approval in the host. |
| `trace status` | Shows the project’s stored memory and OpenCode capture status. |
| `trace privacy --json` | Shows each host's project-level capture and recall state and the latest native write diagnostics. |
| `trace preview --agent codex --query-stdin` | Previews the supplied request using the selected native host's recall logic and budget. Use `--session` to exclude that session. |
| `trace service stop --agent codex` | Pauses TRACE hooks and managed MCP for Codex in this project. Claude Code and Antigravity use the same control. `start` resumes. OpenCode's service stop pauses its capture monitor while it retains recall. |
| `trace update --all` | Refreshes registered integrations with the TRACE interpreter running the command. Install the reviewed package version first. |
| `trace rollback --agent codex` | Restores the previous TRACE-managed registrations from before an update, or removes them after a first install. Claude Code and Antigravity use the same mechanism. |
| `trace rollback --agent opencode` | Runs legacy OpenCode teardown. To restore an older OpenCode integration, run its setup from the reviewed older package. |
| `trace uninstall --all` | Removes TRACE registrations and stops OpenCode capture while retaining the database. Restart the host to refresh its tools and hooks. |

The installer changes project settings only. Keep generated configurations
with machine-specific paths out of commits. If an existing host config is
shared, review the diff before committing and omit the TRACE entries. The
installer refuses redirected files, invalid config, and conflicting custom
TRACE entries. It never changes host approval settings. An interrupted
multi-file change remains pending with native hooks disabled until a retry
reconciles it. OpenCode uses its existing ownership and teardown checks and
leaves JSONC files for manual configuration.

TRACE stores model conversation text on disk. Add `.agent-memory/` and
`.trace-service/` to your local Git excludes. Regular-expression redaction is
best effort. Use a private project directory and review what can be shared
before enabling capture. The local MCP connection uses stdio, and the host may
send recalled excerpts to its model provider. Recall labels historical text as
untrusted. Set `TRACE_DISABLE_HOOKS=1` in the host environment to pause Codex,
Claude Code, and Antigravity capture and automatic recall for that process.
Use the per-host service stop command to pause its managed MCP as well.
OpenCode capture can be paused with `trace service stop`. Uninstall removes
the managed hooks and MCP registration for a host. Reset pauses enrolled
native hosts, even if the project is initialized again. Resume them explicitly
with `trace service start --agent HOST`. Doctor reports the configuration
and project-level state. Hook approval and environment overrides in a running
host also affect what it executes. A manually configured MCP server has its
own lifecycle.

Native hooks retry transient SQLite contention for a bounded period. If a
write still fails, the hook reports the failure and privacy diagnostics
retain an error category and timestamp. These diagnostics contain no
transcript text. A later replay of the same source can save the event
without a duplicate.

Before updating a project with important history, use `trace backup PATH` to
save a consistent snapshot. Integration rollback changes configuration only.
See [release lifecycle](release-lifecycle.md) for restoring a backup with an
earlier release.

## Verify with disposable profiles

```text
python -m pytest tests/integration/test_universal_agents.py -q
python -m research.phase6.universal_smoke --codex CODEX_EXE --claude CLAUDE_EXE --scratch NEW_PATH
python -m research.phase6.native_smoke --major 2 --managed --universal --binary OPENCODE_EXE --python TRACE_PYTHON --scratch NEW_PATH
```

The synthetic native checks run against a loopback provider with disposable
settings and generated prompts. CI runs the test suite and tests an installed
wheel on Windows, macOS, and Linux. The workflow uploads its tested wheel
as a build artifact for each platform.

## Compatibility matrix

[Release tests](https://github.com/PruvCode/Trace/actions/runs/50010662735)
cover Python 3.11–3.13 on Linux x64 and ARM64, macOS Intel and Apple silicon,
and Windows x64. Native CI uses a local test provider. Signed-in app tests
are listed separately.

| Surface | Verification |
|---|---|
| OpenCode 1.18.32 | Native capture, user-channel injection, model-facing MCP tools and teardown verified |
| OpenCode 2.1.4 and 2.2.5 with `--standalone` | Native capture, user-channel injection, five-tool MCP connection and teardown verified. The provider’s tool list omitted TRACE’s named evidence tool in the checked requests |
| OpenCode 2.1.4 and 2.2.5 managed service | Native capture, injection, evidence retrieval through the model-facing MCP tool, and immediate teardown verified in isolated profiles |
| Antigravity App 2.34.0 on Windows | Signed-in native prompt capture, tool-free context delivery in a fresh conversation, and explicit MCP recording and search verified |
| Antigravity native CLI 1.5.9 on Windows | Synthetic prompt capture and workspace MCP registration verified |
| Other OpenCode versions | Unverified |
| Other MCP clients | Explicit TRACE tools verified over stdio. Individual clients may require configuration |
| Windows, Linux and macOS, Python 3.11 | Post-merge CI passed the suite, installed wheel and pinned local-client checks on each OS |
| Structural indexing | Python, JavaScript, TypeScript, Apps Script and Astro script sections. Additional extraction for Go, Rust, Java, C, C++, Markdown and SQL varies by language. |

Use managed mode on the tested OpenCode 2.x versions when the agent needs model-facing evidence tools. On 2.x TRACE records user and assistant text and supports opt-in selected pytest outcomes. Run OpenCode once
before `trace setup`, so setup can see which version's layout your database uses. OpenCode 1.x installs its
plugin SDK the first time a user configures a plugin: about 60 MB and two minutes, once per user.

## From source

Use a dedicated environment in a trusted checkout. Keep it while hosts use it.

```sh
git clone https://github.com/PruvCode/Trace.git
cd Trace
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt .
```

In Windows PowerShell use `python -m venv .venv` and
`.\.venv\Scripts\Activate.ps1` for creation and activation. Change to the
project you want to manage, then run `trace install --all` and `trace doctor`.

## Agents in parallel worktrees

Each Git worktree has its own TRACE database. To let agents in different worktrees recall each
other's conversations, set up TRACE in the main checkout and run:

```bash
trace worktrees on
```

Then run `trace bootstrap --project <worktree>` in each worktree. New conversations there are
also saved in the main checkout, and every worktree recalls from it. Recalled messages name the
worktree they came from. They stay available after a worktree is removed.

- Code indexes and recorded events stay in each worktree. MCP memory tools also search only the
  local worktree, so sharing covers automatic recall.
- Sessions assigned to a task are not shared, and earlier copies of them are removed.
- `trace reset` in a worktree also deletes its shared copies. In the main checkout it deletes the
  shared memory and turns sharing off.
- Pausing a host in the main checkout stops sharing for that host. `trace worktrees off` stops
  sharing and keeps what was already saved.
- Automatic setup keeps every branch separate and cannot share.
