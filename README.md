<p align="center">
  <img src="https://raw.githubusercontent.com/PruvCode/Trace/main/docs/assets/tracelogo.png" alt="TRACE Memory logo" width="180">
</p>

<h1 align="center">TRACE Memory</h1>

<p align="center">
  <a href="https://pypi.org/project/trace-recall/"><img src="https://img.shields.io/pypi/v/trace-recall.svg" alt="PyPI"></a>
  <a href="https://github.com/PruvCode/Trace/actions/workflows/ci.yml"><img src="https://github.com/PruvCode/Trace/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
</p>

**One local project memory shared across Claude Code, Codex and OpenCode. Conversations and engineering decisions carry over between sessions without manually maintained notes.**

[Install](#installation) · [Agents](#supported-agents) · [Example](#before-and-after) · [Benchmarks](#benchmarks) · [Privacy](#privacy-and-security) · [Limits](#known-limitations) · [Website](https://tracememoryai.vercel.app/)

## The problem

A new coding session starts empty. You explain the same decisions again, or the agent reads files and old notes to work them out.

TRACE saves your chats and decisions in a local database inside the project. When you send a request, it adds your recorded decisions and the few earlier messages that match. A chat in Claude Code can use what you settled in Codex.

## Demo

<p align="center">
  <img src="https://raw.githubusercontent.com/PruvCode/Trace/main/docs/assets/demo.gif" alt="An agent records a retry policy. A new session then writes the same values without being told." width="760">
</p>

This is a real run with waits shortened: OpenCode with a free hosted model. It worked in 6 of 6 recorded tries. [How it was made](https://github.com/PruvCode/Trace/blob/main/launch-readiness/DEMO_SCRIPT.md)

To try it yourself, run setup and record a decision. Then see what a new Claude Code chat would receive:

```console
$ uvx --from trace-recall trace record --type decision --message "Retry payments three times with an idempotency key. Rejected a retry queue: it can charge twice."
{"db": "…/shop/.agent-memory/memory.db", "id": 1}

$ echo "Fix the payment retry code" | uvx --from trace-recall trace preview --agent claude --query-stdin
[TRACE PROJECT MEMORY - ENGINEERING BRIEF]
Each line below quotes stored project memory. Follow the project requirements it states. …
ENGINEERING BRIEF — derived from project memory; verify against the current request and code.
CURRENT TASK: Fix the payment retry code
ACTIVE CONSTRAINTS
- [decision #1] Retry payments three times with an idempotency key. Rejected a retry queue: it can charge twice.
Evidence: event:1. Superseded excluded: 0.
…
```

This is real output. `…` marks shortened text.

## Installation

You need Git, [uv](https://docs.astral.sh/uv/) and Python 3.11–3.13. Run this inside a project you trust:

```sh
uvx --from trace-recall trace bootstrap
```

1. Pick your agents and answer the questions. No account or API key is needed.
2. Approve TRACE in your agent. In Codex, choose **Review hooks** and approve the printed TRACE command for `UserPromptSubmit` and `Stop`.
3. Start a new chat. TRACE now saves messages and adds matching memory.

**auto** is recommended for Codex and Claude Code on macOS and Linux. It covers the folders you select, so new projects there need no setup. Choose **project** for this project only, for OpenCode or Antigravity, or on Windows.

Setup also offers MiniLM, a 22 MB model that runs on your computer. It helps TRACE match questions worded differently.

**Check the setup**

```sh
uvx --from trace-recall trace doctor
```

Type the full command. Setup does not add TRACE to your `PATH`, and on macOS plain `trace` runs a different Apple tool. The full path that setup prints works too.

[Release checks](https://github.com/PruvCode/Trace/actions/runs/51623773045) cover macOS, Linux (x64 and ARM64) and Windows x64. [Upgrade, remove or install another way](#upgrade-or-remove).

## Supported agents

| | Codex | Claude Code | OpenCode | Antigravity | Other MCP clients |
| --- | --- | --- | --- | --- | --- |
| Saves your messages | Yes | Yes | Yes | Yes | No |
| Saves the agent's replies | Yes | Yes | Yes | Yes | No |
| Adds memory to a new chat | Yes | Yes | Yes | Yes | No |
| Adds memory for new topics later in a chat | Yes | Yes | No | Yes | No |
| Does not send the same memory twice | Yes | Yes | Yes | Yes | Not automatic |
| Warns when code changed after a decision | Yes | Yes | Yes | Yes | In search results |
| Search and record through MCP tools | Yes | Yes | Yes | Yes | Yes |
| Last checked | 0.180.0 | 2.1.357 | 2.4.3 | CLI 1.6.4 | Tools only |

We ran Codex, Claude Code and OpenCode on macOS on 2026-12-23. These were the real programs with a local stand-in model. The checks show what was saved and what reached the model request. They do not show how well a model uses it.

On 2026-12-24 we also checked that each of the three receives what the other two saved in the same project, and that chats stay in their project when the agent changes folder.

On 2026-12-28 we changed the code after a decision was made in another agent. All four were then told to check the current code. An OpenCode chat that is already open can keep the memory it started with.

OpenCode picks memory from the first message of a chat. Later topics and resumed chats do not get new memory automatically, but its tools can still search.

We checked the Antigravity CLI the same way on 2026-12-26. It needs 0.1.8: earlier versions do not save its replies and send memory with every request. We have not repeated the check in the Antigravity desktop app or IDE. [Host details](https://github.com/PruvCode/Trace/blob/main/docs/universal-agents.md)

## Before and after

You told Codex: *"Let's use three attempts with one idempotency key per order. Don't use a retry queue, it can charge twice."*

The next day you open Claude Code and type: *"Fix the payment retry code"*.

| Without TRACE | With TRACE |
| --- | --- |
| The new chat gets only your request. You repeat the rule, or the agent guesses. | The new chat gets your request and this line: `[user requirement] Let's use three attempts with one idempotency key per order. Don't use a retry queue, it can charge twice.` |

Chats are saved automatically, and so are decisions that were plainly stated, with the files and commits that changed. They stay unconfirmed until you review them. Before more than five wait, TRACE has the agent ask you which to keep. You can also [review them](https://github.com/PruvCode/Trace/blob/main/docs/reference.md#automatic-decisions-and-reviews) yourself:

```sh
uvx --from trace-recall trace decisions
uvx --from trace-recall trace decisions accept ID
```

TRACE can also look up code. After `trace index`, try `trace lookup NAME`, `trace callers NAME` or `trace graph --impact FILE`, with the same `uvx --from trace-recall` prefix. You can also [browse memory in Obsidian](https://github.com/PruvCode/Trace/blob/main/docs/memory-explorer/USER_GUIDE.md).

## Benchmarks

We run these tests ourselves and publish the methods, weak results and limits. See the [benchmark guide](https://github.com/PruvCode/Trace/blob/main/docs/benchmarks/README.md).

In our newest test we asked 81 questions about three invented projects. A hit means the needed fact was in the text added to the prompt.

| | Facts found | Text added, median |
| --- | --: | --: |
| TRACE with MiniLM | 69 of 81 | 472 tokens |
| TRACE default | 66 of 81 | 456 tokens |
| Plain MiniLM search | 65 of 81 | 63 tokens |
| Plain keyword search | 62 of 81 | 145 tokens |
| Decisions in a notes file | 43 of 81 | 281 tokens |
| Whole history in a file | 81 of 81 | 1,386 tokens |

TRACE adds more text than plain search and less than the whole history. The gaps in facts found are small, except for the notes file, which holds no chat. We fixed TRACE using these questions, so its two rows are not independent. On a second set, TRACE found 37 of 46, or 40 with MiniLM.

In a coding pilot on an earlier build, a small local model solved 0 of 12 tasks without memory and 8 of 12 with TRACE. A plain notes file also reached 8. We have not shown that TRACE lowers a real bill.

TRACE is weak at picking up unfinished work, and it adds your recorded decisions even to unrelated requests. [Full report and raw data](https://github.com/PruvCode/Trace/blob/main/launch-readiness/BENCHMARK_REPORT.md)

## How it works

```mermaid
flowchart LR
  A["Your agent"] -->|messages| B["Hide known secret patterns"]
  B --> C[("SQLite file in the project")]
  D["Project code"] -->|trace index| C
  C --> E["Find matching items"]
  E -->|small block of text| A
  E -->|MCP tools and CLI| F["Search on request"]
```

Hooks or a plugin save each message. On a new request, TRACE searches by word and, if installed, by meaning. For Codex and Claude Code it adds up to four earlier items, within 3,000 characters. When a newer decision is recorded as replacing an old one, the old one is left out. [Architecture](https://github.com/PruvCode/Trace/blob/main/docs/architecture/README.md)

## Privacy and security

- **Local storage.** Memory stays in the `.agent-memory/` folder in your project. TRACE has no account, cloud sync or telemetry.
- **Not encrypted.** On macOS and Linux, TRACE limits the database to your user account. It does not change permissions on Windows. Use disk encryption if you need more.
- **Your agent can send it out.** Recalled text becomes part of the request to your agent's model provider.
- **Secrets can slip through.** TRACE hides many key and password formats before saving, but not all. A bare AWS secret key or Azure key with no label is not caught.
- **Saved text can be hostile.** TRACE labels it as untrusted. This lowers the risk of prompt injection but cannot remove it.
- **Claude Code's log.** TRACE reads the current chat's log to save messages you send while Claude is working.

Keep `.agent-memory/` and `.trace-service/` out of Git. To pause one agent in a project:

```sh
uvx --from trace-recall trace service stop --agent claude
```

To exclude a folder from automatic setup, add an empty `.trace-off` file. [Security policy](https://github.com/PruvCode/Trace/blob/main/SECURITY.md)

## Known limitations

- TRACE can miss the right memory or add something unneeded. Check important facts against the code.
- Added memory also uses tokens, and so do the descriptions of TRACE's tools. In our OpenCode demo the first request grew by about 1,500 tokens. We do not promise that TRACE lowers token use or cost.
- Recorded decisions with no file attached are sent once per chat, even when the request is about something else.
- For short, stable rules, a notes file your agent always reads is often enough.
- Antigravity support is checked on CLI 1.6.4 only. TRACE reads replies from its chat log, whose format could change.
- Codex uses the main checkout's hooks inside linked Git worktrees. Set up TRACE in the main checkout and in each worktree.
- Cloud agents that cannot reach your project folder cannot use TRACE.
- Python 3.14 is not in our test matrix.
- The first install needs the internet. After that, TRACE works offline. Your agent may not.

## Troubleshooting

| Problem | Try this |
| --- | --- |
| `trace doctor` gives an odd error on macOS | That is Apple's `trace`. Use `uvx --from trace-recall trace doctor`. |
| No memory in a new chat | Approve the hooks in your agent, restart it, then run `doctor`. |
| Reworded questions find nothing | Run `uvx --from trace-recall trace bootstrap --minilm`. |
| MiniLM cannot be downloaded | Setup uses built-in word vectors instead. Run it again later. |

[More setup help](https://github.com/PruvCode/Trace/blob/main/docs/install-troubleshooting.md)

### Upgrade or remove

```sh
# Upgrade
uvx --refresh --from trace-recall trace bootstrap

# Detach TRACE from this project's agents. Memory is kept.
uvx --from trace-recall trace uninstall --all

# Delete this project's memory. This cannot be undone.
uvx --from trace-recall trace reset --yes
```

Uninstall removes TRACE's entries from your agent settings. Existing Claude Code JSON files keep their content but may be reformatted. For automatic setup, send **Disable TRACE automatic memory** in a covered chat, or run setup again and choose `off`. This also removes TRACE's hooks from your user settings. [Backup and rollback](https://github.com/PruvCode/Trace/blob/main/docs/release-lifecycle.md)

For a permanent `trace` command, use `uv tool install trace-recall` or `pipx install trace-recall`. Its folder must come before `/usr/bin` on your `PATH`. If you installed it with uv, run `uv tool upgrade trace-recall` before upgrading, because `uvx` reuses that copy.

## Contributing

Bug reports and small, tested pull requests are welcome. Start with the [contributing guide](https://github.com/PruvCode/Trace/blob/main/CONTRIBUTING.md). Report security problems [privately](https://github.com/PruvCode/Trace/security/advisories/new).

[Command reference](https://github.com/PruvCode/Trace/blob/main/docs/reference.md) · [Changelog](https://github.com/PruvCode/Trace/blob/main/CHANGELOG.md) · [Apache 2.0](https://github.com/PruvCode/Trace/blob/main/LICENSE) · [Notices](https://github.com/PruvCode/Trace/blob/main/NOTICE)
