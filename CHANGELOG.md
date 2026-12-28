# TRACE changelog

## [v0.1.8](https://github.com/PruvCode/Trace/releases/tag/v0.1.8) · Beta

- Warn the agent when code changed after a decision was made. From 0.1.2 to 0.1.7 the automatic setup called a check
  that did not exist, hid the error and delivered such decisions as current. It also delivered replaced decisions as
  active. Claude Code and Codex with automatic memory were affected. Thanks to Jangwon Kim for reporting this and
  finding the cause.
- Put the warning on the same line as the decision in every format, so a shortened block cannot lose it. A check that
  fails or has nothing to compare with now reads "freshness unknown", never current. See
  [Is a memory still current?](docs/reference.md#is-a-memory-still-current).
- Tell an open chat again when a decision it already received becomes stale, or current again.
- Compare the files that changed with an automatically saved decision, and keep the link to the code when you confirm it.
- Show freshness in `search_events`, `expand_memory` and code lookup.
- Save decisions without being asked. When a turn ends, TRACE saves decisions that were plainly stated, with the message,
  the files and definitions changed in that turn, and its commits. A decision an agent stated by itself counts only if
  the project really changed. Agents are also told to record decisions while they work.
- Save what a short answer stands for. "Option 2", "build it" or "the free one" becomes the question and the full option.
  TRACE compares the reply, what the agent said next, and what changed, so the same words can mean a different option for
  each question. If it is not certain which one was meant, the agent gets the possible options and settles it.
- Leave permission for a step, such as "merge it", out of the saved decisions.
- Read answers given in Claude Code's question window, which were not saved before.
- Ask for a review before decisions pile up. At most five wait. The more tasks were finished, the earlier TRACE tells
  the agent to ask you which to keep, reword or drop. Until then they are marked unconfirmed.
- Add the `review_decisions` tool, and list saved decisions in `trace decisions`.
- Tell the agent about TRACE with the first message of every chat, also when that message is only a greeting.
- Save Antigravity's finished replies. TRACE reads them from the chat log that Antigravity names, only for the current chat.
- Send each memory to an Antigravity chat once instead of with every request, and again if the chat is shortened.
- Deliver memory to Antigravity through its supported `systemMessage` field. The old field is deprecated.
- Save a message you send to Antigravity again in the same words. Leave the separate chats of its subagents alone.

If you use Antigravity, run setup again after updating. This adds the hook that saves replies.

## [v0.1.7](https://github.com/PruvCode/Trace/releases/tag/v0.1.7) · Beta

- Tell the agent when TRACE is running. The MCP server now introduces itself, automatic memory announces itself
  when a Claude Code chat starts or is shortened, and a question that names TRACE Memory gets its real status.
  In OpenCode the status comes only when the question starts the chat.
- Keep a Claude Code chat in the project it started in. Messages sent after the agent moved to a nested checkout or
  another folder were lost, or with automatic memory were saved in the other project.
- Keep Claude Desktop sessions started without a folder apart when automatic memory covers their parent folder.
  Automatic setup now offers to cover these sessions.
- `trace doctor` reports whether automatic memory covers the folder, and finds missing hooks, Claude Code hooks that
  are turned off, and linked worktrees without their own setup.
- Setup now recommends `auto` on macOS and Linux. It still needs your typed choice. Windows setup no longer lists it, because it does not work there.
- Check folder paths sent by the host before using them.
- Describe TRACE by what it does, and stop saying that it reduces context consumption. Our tests do not show a general saving.

If you already use `auto`, run setup again and choose it once more to get the notice at the start of a chat.

## [v0.1.6](https://github.com/PruvCode/Trace/releases/tag/v0.1.6) · Beta

- Codex and Claude Code now get memory for new topics later in the same chat, not only at the start.
- In Codex, Claude Code and OpenCode, do not send a chat the same memory twice. If Claude Code shortens the chat, TRACE can send it again.
- Send matching memory to Antigravity with every request, because it does not keep hook messages in
  the chat.
- Warn the agent, in the memory brief, that text repeated from files, web pages or other messages is
  untrusted. Show hidden characters instead of passing them on unseen.
- Turning automatic memory off, with the setup choice `off` or by sending "Disable TRACE automatic
  memory", now also removes TRACE's hooks from your user-level Claude Code and Codex settings.
- Support Codex in linked Git worktrees. Codex runs the main checkout's hooks there, so set up
  TRACE in the main checkout and in the worktree.
- On macOS and Linux, limit the memory folder and database to your user account when `trace init`
  creates them, and fix existing ones. Windows permissions are not changed.
- Hide more secret formats before saving, including Slack app, Supabase, Linear, Notion,
  Databricks, Twilio and Discord keys, and passwords written as "use password ...".
- Start OpenCode capture correctly when a project folder name looks like a command option.
- Pick recorded decisions by meaning when they do not all fit, so reworded questions find them more often.
- Do not send the same message both as a decision and as history. Send nothing for greetings such as "hello".
- `trace callers` now reports an unknown name as an error instead of "no callers found", and accepts
  `Class.method`.
- Run the Apple silicon release checks on one machine, and retry jobs that never got a machine.
- Rewrite the README. Show commands that work on macOS, where plain `trace` runs an Apple tool.

## [v0.1.5](https://github.com/PruvCode/Trace/releases/tag/v0.1.5) · Beta

- Add `trace decisions`, which lists decisions found in saved conversations. Nothing is recorded
  until you run `trace decisions accept ID`; `reject` hides a suggestion for good.
- Tell agents to record decisions as they are settled. The tool description used to say that
  decisions were already captured, so agents skipped it.
- Do not save Claude Code's background-task notifications and system reminders as the user's
  words, and leave them out of the recall query. Recall skips the ones saved earlier.
- Save messages sent to Claude Code while it is still working. No hook fires for them, so TRACE
  reads them from the session log Claude Code names, only the part the current turn added.
- List a recorded decision or finding first when it covers most of the question, ahead of long
  replies that only mention the same words.
- Mark an older turn as replaced only when the sentence announcing a replacement is about the
  same subject. "Cannot be replaced" no longer counts as one.

## [v0.1.4](https://github.com/PruvCode/Trace/releases/tag/v0.1.4) · Beta

- Recall and `trace context` return a request together with the reply that answered it.
  Turns that cover too little of the query are left out, and turns that a later one
  replaces come last and are labelled.
- Stop presenting past questions as user requirements in automatic briefs.
- Resolve Python method calls through same-module base classes, decorated methods,
  comprehensions and annotated parameters. Indexes refresh on the next run.
- `trace callers` lists calls that share a name but could not be tied to the definition,
  marked as unconfirmed, instead of saying there are no callers. MCP `find_callers` does
  the same when nothing is confirmed.
- Resolve awaited generic calls in TypeScript, credit a call to the function around it
  rather than to a local variable, and list product callers before tests.
- Match reworded questions to past turns by meaning. The optional `static` extra adds
  packaged word vectors that need no model download.
- `trace worktrees on` shares conversations between a repository's Git worktrees, so agents
  working in parallel recall each other's decisions. It is off by default. Copies are kept in the
  main checkout and outlive a removed worktree. Sessions assigned to a task stay private.
- `trace bootstrap` offers MiniLM in every setup, or takes `--minilm` and `--no-minilm`.
  Without it, setup adds the packaged word vectors, or keeps keyword recall where those
  have no wheel. Automation never downloads the model unless told to. Project hooks and
  OpenCode capture then embed conversations in the background without further settings.
- Capture replies from newer OpenCode versions, which store them in a separate table.
- Stop OpenCode capture when its project folder is deleted, instead of recreating the folder.
- Replace a running OpenCode capture process when TRACE is upgraded.
- Follow an old decision to the turn that replaced it. Decisions that share only common
  words no longer mark each other as replaced.
- Keep loosely similar conversations out of automatic recall when MiniLM is configured.
- Keep recall fast in projects with 100,000 messages.
- Keep the OpenCode capture log inside the project when a repository ships `.trace-service` as a
  link, and stop long runs of blank lines from stalling lookup and recall.
- Code lookups show the text of linked decisions and name further candidates. When a
  repository exceeds the index limit, tests and benchmarks are dropped before product code.

## [v0.1.3](https://github.com/PruvCode/Trace/releases/tag/v0.1.3) · Beta

- Add opt-in automatic memory for Claude Code and Codex on macOS and Linux.
  Choose trusted folders, exclusions and optional local MiniLM search during setup.
  Codex requires native hook approval.
- Refresh indexes in the background and isolate conversations by project and branch.
  Reconnect an existing MCP session after switching branches.
- Handle Windows line endings when checking renamed files against Git history.

- Add optional **TRACE Memory Explorer** (`trace_memory/explorer_integrity.py`,
  `trace_memory/explorer_projection.py`) exporting an additive, sharded v2 graph
  projection alongside the existing v1 Obsidian graph snapshot (`current.json`
  retains `version: 1` and adds `explorerVersion: 2`).
- Add read-only 4-dimension historical integrity resolution (`identityStatus`,
  `freshness`, `lifecycle`, `verification`) verified across 15 deterministic
  rename/relocation/staleness scenarios (`R01`–`R15`) in
  `tests/memory/test_historical_integrity.py`.
- Upgrade the bundled Obsidian plugin (`trace-code-graph` v0.3.0) to a dual-mode
  interface with adjustable node spacing, colours and a force-directed graph
  (dark/light themes, L1–L5 progressive expansion, layer/relationship/status/time
  filters, timeline drawer, unassigned memories, evidence inspector) while
  preserving the original hierarchical Tree View.
- Add safe, hash-verified atomic plugin upgrades preserving `data.json` and
  refusing to overwrite user-modified or foreign files, plus a cloud-sync
  privacy notice on `trace obsidian --graph --include-history`.

## [v0.1.2](https://github.com/PruvCode/Trace/releases/tag/v0.1.2) · Beta

- Transition TRACE to Apache License 2.0 for new releases and contributions.
  Preserve the original MIT license and copyright notice in `LICENSE-MIT`,
  retain third-party licensing, and include `LICENSE`, `LICENSE-MIT` and `NOTICE`
  in distribution artifacts. Earlier MIT releases retain their original terms.

- Use trace-recall as the distribution name. Keep the trace CLI, Python imports
  and host registration keys stable.
- Add PyPI and reviewed-wheel bootstrap with persistent per-user runtimes, project previews,
  recovery checks and release validation. The OpenAI SDK is available through
  the optional provider extra for the hosted benchmark client.
- Refuse newer SQLite schemas and detect missing rollback interpreters.

- Hierarchical code indexing (`memory/file_index.py`, `memory/engineering_graph.py`),
  query-obligation classification (`memory/query_intelligence.py`), stack-trace parsing
  (`memory/stacktrace.py`), multi-channel retrieval & reranking
  (`memory/retrieval_candidates.py`, `memory/engineering_ranker.py`,
  `memory/contextual_reranker.py`), and evidence-support calibration
  (`memory/retrieval_confidence.py`: `SUPPORTED`, `PARTIALLY_SUPPORTED`,
  `RELATED_CANDIDATE`, `CONFLICTING_EVIDENCE`, `AMBIGUOUS`, `INSUFFICIENT_EVIDENCE`).
- Adaptive context management (`memory/context_engine.py`, `memory/context_manager.py`,
  `memory/context_optimizer.py`, `memory/engineering_brief.py`), including necessity
  assessment, Canonical IR (`MemoryItem` / `RequirementAtom`), opt-in model-adaptive
  renderers (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`, defaulting to `legacy`),
  content-hash + verified-epoch `DeliveryReceipt` deduplication (`D-P13-02`), and
  targeted engineering-brief framing (`BRIEF_FOOTER`, `D-P13-01`).
- OpenCode MCP tool catalog options (`TRACE_OPENCODE_TOOL_CATALOG=core|minimal|none`,
  defaulting to `core`) and read-only `expand_memory` tool, plus `trace brief` CLI.
- Explicit CLI and MCP code lookup and memory search route automatically.
  Exact and lexical overrides and the existing semantic switch are available.
- Automatic memory search tries project-local query variants before optional
  MiniLM. An exhausted search reports a clear miss in the CLI and MCP.
  Startup recall continues to use lexical retrieval.
- The local routing and fallback evaluations record retrieval accuracy,
  off-topic matches, latency, and MiniLM calls.

## v0.1.1 · Experimental preview

- Compact code lookup returns source excerpts, resolved calls, and related
  decision IDs through the CLI and MCP. The optional code keyword index
  requires no model. Local embeddings add code and decision retrieval by
  meaning when enabled.
- The structural graph resolves more Python imports, package re-exports, and
  methods, along with JavaScript and TypeScript constructor and method calls.
  Existing projects refresh their structural index on the next graph query.
- SQLite backups use a size-based deadline with progress-aware stall
  detection. Set `trace backup --timeout` to override the overall allowance.

- Git history, reports, and evidence work from TRACE projects inside Git
  worktrees, including linked worktrees. History lists project-relative paths
  and limits commit details that also concern sibling projects.
- CLI and MCP context search return active events and transcript matches
  together. Natural-language search ranks relevant partial matches and
  keeps literal syntax for precise lookups.
- Rule verification reports skipped, expected-failure, flaky, and unavailable
  checks as inconclusive. Strict mode identifies missing or unreadable
  approval sources. Repository review and protection establish trust in
  the chosen approval commit.
- Project storage checks protect against redirected or shared SQLite files.
  Native capture retries transient lock contention, commits related records
  together, deduplicates replays, and reports persistent write failures.
- Windows, macOS, and Linux install instructions and the offline auth
  walkthrough now match the current CLI. The suite and installed-wheel smoke
  checks passed on all three systems for the [audited revision].
- Signed-in Antigravity App 2.34.0 on Windows verified explicit MCP search
  and recording, native prompt capture, and tool-free context delivery in a
  fresh chat. See the [host guide] for separate native CLI evidence and the
  tested lifecycle controls.

Automatic context is bounded. Recent unrelated sessions can displace older
items. Explicit search can recover saved records. Antigravity App delivery
uses a deprecated host field and should be verified against new host versions.

[audited revision]: https://github.com/PruvCode/Trace/actions/runs/45384510737
[host guide]: docs/universal-agents.md#antigravity-verification
