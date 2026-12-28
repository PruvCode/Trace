# TRACE for coding agents

## Install the package

Run this in a trusted project with Git, uv and Python 3.11–3.13 with SQLite FTS5.

```sh
uvx --from trace-recall trace bootstrap
```

Then check it:

```sh
uvx --from trace-recall trace doctor
```

The examples write `trace` for short. Setup does not add it to your `PATH`, and macOS has
its own `/usr/bin/trace`, which is a different tool. Type `uvx --from trace-recall trace`
instead, or use the full path that setup prints.

Through `uvx`, doctor can show `runtime_current: false`. That only means `uvx` ran a different copy
from the one your agent uses. Keep the base Python installed.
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

Already installed with [pip, pipx or uv tool](release-lifecycle.md#cli-packages)?
Run `trace install --all` in each project. Commands that register an agent
(`install`, `update` and `mcp`) need a permanent copy of TRACE. Do not run them
through `uvx` or `pipx run`. Bootstrap creates a permanent copy.
Keep the older `trace` distribution in a separate environment.

For an offline install, verify the wheel against the
[release checksums](https://github.com/PruvCode/Trace/releases) and prepare
[local dependencies](install-troubleshooting.md). Use the real wheel path in
`uvx --no-config --no-build --from "/path/to/reviewed.whl" trace bootstrap`.

### Which projects are covered

Setup covers one project: the folder where you ran it. Other projects are not saved or recalled, and an agent
there cannot know TRACE exists.

To cover new projects too, run `trace bootstrap` in a terminal without options, choose `auto`, and name the
folders you trust. This works for Claude Code and Codex on macOS and Linux. New projects inside those folders
then need no setup. Memory for each project stays separate. Projects you already set up keep their own hooks.

| Where the agent runs | Covered |
| --- | --- |
| Claude Code in a terminal, an IDE or the Claude Desktop Code tab, on this computer | Yes, in covered folders |
| Claude Desktop session started without a folder | Only with `auto`, if you accept that question. Its memory is deleted with the session's folder. |
| Linked Git worktree | With `auto`, or after setup in that worktree. Memory is separate unless you [share it](#agents-in-parallel-worktrees). |
| Cloud and remote sessions, Claude Cowork | No. They cannot reach memory on this computer. |

A Claude Code chat belongs to the folder it started in, even when the agent later works in another folder.
`trace doctor` shows whether automatic memory covers a folder and whether Claude Code's hooks are turned off.

## Host support

| Host | Capture and recall | Native configuration and verification |
| --- | --- | --- |
| Codex | `UserPromptSubmit` captures the prompt and injects prior-session context. `Stop` captures the final reply when supplied. | `.codex/hooks.json` and `.codex/config.toml`. CLI 0.180.0 checked on macOS. Trust the project, review the hooks in `/hooks` or desktop settings, and restart. [Hooks](https://learn.chatgpt.com/docs/hooks) · [MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| Claude Code | `UserPromptSubmit` captures the prompt and injects prior-session context. `Stop` captures the final reply. | `.claude/settings.local.json` and `.mcp.json`. Version 2.1.357 checked on macOS. TRACE also reads the current chat's session log (see below). Approve the project and its MCP server through Claude Code. [Hooks](https://code.claude.com/docs/en/hooks) · [MCP](https://code.claude.com/docs/en/mcp) |
| Google Antigravity | `PreInvocation` captures the prompt and injects prior-session context, once per message. After `Stop`, TRACE reads the finished reply from the chat log (see below). Subagent conversations are skipped. Use a local project with one mounted workspace path. | `.agents/hooks.json` and `.agents/mcp_config.json`. CLI 1.6.4 checked on macOS. [Hooks](https://antigravity.google/docs/hooks) · [MCP](https://antigravity.google/docs/mcp) |
| OpenCode 1.x and 2.x | A read-only monitor saves messages. A plugin adds memory chosen from the first message of a chat. | `opencode.json` and TRACE's local plugin. Version 2.4.3 checked on macOS. See the [compatibility matrix](#compatibility-matrix). [Plugin configuration](https://opencode.ai/docs/plugins/) · [V2 hook migration](https://opencode.ai/v2/docs/build/plugins/migrate-v1/) |
| Other local MCP clients | Search and record through explicit tool calls. | Run bootstrap, then the full `trace mcp` path that it prints. Copy the executable and argument list to the client's stdio settings. No automatic hooks are registered. |

### Antigravity verification

- **macOS CLI 1.6.4, 2026-12-26.** `python -m research.phase6.antigravity_checks`
  runs the real program with its own home folder and a local stand-in model. It
  passed: messages and finished replies are saved once, a new chat and a new topic
  get matching memory, the chat does not get it twice, a shortened chat gets it
  again, and pausing and uninstalling stop saving.

TRACE delivers memory in Antigravity's `systemMessage` field, which stays in the
chat. The desktop app, the IDE and hosted sessions have not been checked with this
version. If you set TRACE up with 0.1.7 or earlier, update and run setup again to
add the `Stop` hook.

Earlier checks, on the code before this change:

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
`9763372cdbdb67323a612ca751ee2d08b23a5c04`. TRACE 0.1.7 and earlier used the
deprecated `ephemeralMessage` field, sent memory with every request and did not
save replies.

### Storage, search, and automatic delivery

Saved history persists locally for the project. An explicitly called MCP
tool can search it even when an older item is absent from automatic
context, provided the MCP connection is enabled. Native capture saves
supported activity through a hook or monitor. Automatic delivery builds a
separate bounded context for the next eligible request. The native hooks
use up to four context items and 3,000 characters. In Codex, Claude Code and Antigravity, each
request is checked again, and memory the chat already has is not sent twice. Unrelated recent
sessions can displace older material. For a specific record, use a focused
query with `search_events`, `search_context`, `expand_memory`, or the CLI.

For OpenCode integrations, optional environment variables or
`.agent-memory/context_delivery.json` can tune schema overhead and adaptive
formatting while keeping conservative defaults unchanged:

- `TRACE_OPENCODE_TOOL_CATALOG`: `core` (default 5-tool set: `record_event`, `review_decisions`, `search_events`, `search_transcripts`, `get_transcript_session`), `minimal` (`expand_memory` read-only expansion tool), `none` (omit TRACE MCP registration when using automatic plugin briefs alone).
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
from bounded event payloads and use native host outputs for recall.

TRACE also reads Claude Code's own session log for the current chat. It does this
to save messages you send while Claude is working, which no hook reports, and to
notice when Claude has shortened the chat. TRACE only reads the log. It does not change it.

TRACE reads Antigravity's log for the current chat in the same way. It saves the finished
reply from it, because the `Stop` hook does not include one, and uses it to tell messages
apart and to notice a shortened chat. Tool output and the model's thinking in that log are not saved.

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

[Release checks](https://github.com/PruvCode/Trace/actions/runs/51623773045) install the package
with Python 3.11–3.13 on Linux x64 and ARM64, macOS Intel and Apple silicon, and Windows x64.
Python 3.14 installed in one separate check, but it is not in the test matrix.

### Live checks on 2026-12-23

These ran on macOS arm64 with the real host programs and a local stand-in model. They show what
TRACE saved and what reached the model request, not how well a model uses it.

| Check | Codex CLI 0.180.0 | Claude Code 2.1.357 | OpenCode 2.4.3 |
|---|---|---|---|
| Questions and answers are saved | Passed | Passed | Passed |
| Decisions, rejected options and reasons reach a new session | Passed | Passed | Passed |
| The newest decision wins | Passed | Passed | Passed |
| Projects and concurrent worktrees stay separate | Passed | Passed | Passed |
| Memory survives restarts | Passed | Passed | Passed |
| Pausing stops saving and recall | Passed | Passed | Passed |
| New topics later in a chat bring new memory | Passed | Passed | No. Memory is chosen from the first message |
| Memory already in the chat is not sent again | Passed | Passed | Passed |

In OpenCode, resumed chats do not get new automatic memory either. Its MCP tools can still search.

### Workspace checks on 2026-12-24

These used the same method, with `python -m research.phase6.workspace_checks`, on version 0.1.7.

| Check | Codex CLI 0.180.0-alpha.5 | Claude Code 2.1.355 | OpenCode 2.4.3 |
|---|---|---|---|
| The agent is told about TRACE without being asked | Passed | Passed | Passed |
| A question that names TRACE Memory gets its status | Passed | Passed | Only when it starts the chat |
| A chat stays in its project after the agent changes folder | Passed | Passed | Passed |
| `auto`: a new project saves and recalls without setup | Passed | Passed | Not available |
| `auto`: projects and scratch folders stay separate, and project setup wins | Passed | Passed | Not available |
| `auto`: uncovered folders save nothing, and revoking stops saving and recall | Passed | Passed | Not available |

Every chat is introduced to TRACE with its first message, also when that is only a greeting. This does not need the MCP
server, but the tools do, so approve that server in the host. `auto` does not add the tools.
Antigravity was not part of these checks. See [its own](#antigravity-verification).

`python -m research.phase6.cross_agent_checks` sets up Codex, Claude Code and OpenCode in one project. A message saved by
each one reached a new chat in the other two.

### Decision checks on 2026-12-26

These used the same method, with `python -m research.phase6.decision_checks`, on the code released as 0.1.8.

| Check | Codex CLI 0.180.0-alpha.5.1 | Claude Code 2.1.358 | OpenCode 2.4.3 |
|---|---|---|---|
| A greeting introduces TRACE | Passed | Passed | Passed |
| Five plainly stated decisions are saved without asking | Passed | Passed | Passed |
| The changed file and function are attached | Passed | Passed | Passed |
| The agent is told to ask the user, and not again after the review | Passed | Passed | Passed |
| "Option 2" for several questions is saved with each question | Passed | Passed | Not checked |
| An unclear "option 2" is handed to the agent | Passed | Passed | Not available |
| Silent after uninstall | Passed | Passed | Passed |

### Freshness checks on 2026-12-28

`python -m research.phase6.freshness_checks` runs two real agent programs in one project. One makes a decision, the code
then changes, and the other asks about it. The checks passed if the decision arrived without a warning before the change
and with one after it. This was the code released as 0.1.8, with Codex CLI 0.163.0, Claude Code 2.1.358 and OpenCode 2.4.3.

| Order | `auto` | Project setup |
|---|---|---|
| Claude Code, then Codex | Passed | Passed |
| Codex, then Claude Code | Passed | Passed |
| Claude Code, then OpenCode | Not available | Passed |

Antigravity CLI 1.6.4 was checked separately with a decision recorded by hand, and was warned too.

### Earlier checks and other clients

| Surface | Verification |
|---|---|
| OpenCode 1.18.32 | Capture, context delivery, MCP tools and teardown passed |
| OpenCode 2.1.4 and 2.2.5, standalone | Capture, context delivery, MCP connection and teardown passed. The tool list left out TRACE's evidence tool in the checked requests |
| OpenCode 2.1.4 and 2.2.5, managed service | Capture, context delivery, evidence through MCP and teardown passed |
| Antigravity App 2.34.0 on Windows | Signed-in check: prompt capture, context in a new chat, and MCP recording and search passed. Not repeated on 2026-12-23 |
| Antigravity CLI 1.5.9 on Windows | Prompt capture and MCP registration passed. Not repeated on 2026-12-23 |
| Antigravity CLI 1.6.4 on macOS | Checked on 2026-12-26 with a local stand-in model. See [above](#antigravity-verification) |
| Other versions of these hosts | Not checked. Automatic memory is not promised on other Antigravity versions |
| Other MCP clients | TRACE's tools work over stdio. Nothing is automatic |
| Code indexing | Python, JavaScript, TypeScript, Apps Script and Astro scripts. Go, Rust, Java, C, C++, Markdown and SQL have partial support |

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
project you want to manage, then run `trace install --all` and `trace doctor`
with the environment active.

## Agents in parallel worktrees

Codex runs the main checkout's hooks inside linked worktrees. For Codex, set up TRACE in the main
checkout and in each worktree. Each worktree then keeps its own memory.

Each Git worktree has its own TRACE database. To let agents in different worktrees recall each
other's conversations, set up TRACE in the main checkout and run:

```bash
trace worktrees on
```

Then run `uvx --from trace-recall trace bootstrap --project <worktree>` for each worktree. New conversations there are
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
