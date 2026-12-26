# Technical FAQ

Answers for sceptical readers. Each one was checked against the code on 2026-12-23. Answers that 0.1.7 changes were updated on 2026-12-24. Line numbers may have moved. This is reference material. Do not paste it into Hacker News; see [HN_FOUNDER_BRIEF.md](HN_FOUNDER_BRIEF.md).

"Project setup" means setup for one project. "Automatic setup" means the per-user mode for Claude Code and Codex on macOS and Linux.

## Storage and privacy

### 1. What is stored, and where?

A SQLite file at `<project>/.agent-memory/memory.db`. It holds prompts, final replies, recorded decisions and findings, and a code index. Automatic setup keeps a separate database file for each branch in the same folder. Some settings and logs are in `.trace-service/` and `~/.trace-memory/`.

Hook capture keeps the first 8,000 characters of a message. It skips subagents. It does not save the tool output of Codex or Claude Code. OpenCode capture skips ordinary tool output too. It records the agent's use of TRACE's own memory tools, and test results if you opt in.

Code: `memory/store.py`, `memory/dialogue.py:16`, `memory/opencode_service.py:785`, `trace_memory/native.py:185`, `trace_memory/autonomous.py:57`

### 2. Is it encrypted?

No. On macOS and Linux, TRACE limits the folder and database to your account. In 0.1.4, a database made with `trace init` could be readable by other accounts. 0.1.6 fixed that. On Windows, TRACE does not change permissions. Any program running as you can read the file. Use disk encryption if you need protection at rest.

Code: `memory/store.py:201`

### 3. What about API keys and passwords?

TRACE replaces known patterns before saving, and again before most output. The patterns cover many provider keys, private keys, connection strings and assignments such as `password=...`. It is best effort. A password in an ordinary sentence can pass. If you paste a secret, rotate it.

Code: `memory/redact.py`

### 4. Is there telemetry? What network calls exist?

No telemetry, analytics or crash reporting was found in TRACE's code. A search for network libraries, URLs and analytics names found these paths:

| Path | When it runs | Where it connects |
| --- | --- | --- |
| `trace_memory/bootstrap.py:130` runs `uv tool install` | During `trace bootstrap` | Your package index, normally PyPI. `uvx` also uses it. |
| `trace_memory/enrollment.py:107` | Only if you approve MiniLM or pass `--minilm` | Hugging Face, for two pinned files checked by SHA-256 |
| `agent/llm_agent.py:214` | Only for the optional hosted benchmark client | The model provider you configure |

`corpus/swebench_source.py:52` is an optional benchmark data tool. It can download a dataset from Hugging Face. Ordinary memory does not use it.

The MCP server uses stdio and opens no port. TRACE's Git calls block network protocols (`memory/task_library.py:115`). A Python audit hook saw no socket or URL activity while saving and recalling test messages.

Two limits. This was a code search and a small runtime test, not a full audit of dependencies. The `mcp` package installs HTTP and OpenTelemetry API libraries; TRACE sets up no exporter. Also, your agent still sends its own requests, including recalled text, to its model provider.

### 5. Does it work offline?

Yes, after installation. Saving, word search and code indexing are local. MiniLM also runs locally once downloaded. Your agent may still need its own connection. An offline install needs the wheels prepared in advance.

Code: `memory/semantic.py`. Guide: `docs/install-troubleshooting.md`

## Search and recall

### 6. How does retrieval work?

1. TRACE takes the informative words from your request.
2. SQLite FTS5 finds past turns with those words. A turn is a request and its reply.
3. Rare words count more. A turn must cover at least 34% of the word weight.
4. If words do not settle it and a local model is installed, TRACE also compares meaning.
5. Turns that a later one replaced go last, with a label.
6. Related recorded decisions and explicit user requirements can be added as a short brief.
7. The result is cut to a size limit.

No LLM ranks or summarises the results.

Code: `memory/transcript.py:257`, `memory/transcript.py:358`, `memory/engineering_brief.py`, `memory/dialogue.py:175`

### 7. Why not just use grep?

For exact text in current code, grep is a good choice. TRACE adds past chats and decisions, joins a question to its reply, and supplies them without a tool call. It also resolves some callers and imports. Those links are static and incomplete: dynamic calls can be missed. You can also grep an agent's own logs, if it keeps them.

Code: `memory/transcript.py:358`, `memory/entity_graph.py`

### 8. Why not a notes file?

Use one for stable rules. It is simple, reviewed and shared. TRACE is for history nobody wrote down. In this project's own tests, notes sometimes matched or beat TRACE. In the latest local test TRACE passed 9 of 20 and notes 3 of 20. That gap was not statistically significant, and the test was small.

Sources: `docs/benchmarks/phase13-results.md`, `docs/reference.md`

### 9. Does it understand reworded questions?

Only partly. With word search alone, reworded questions are often missed. In a small authored test, word search found 0 of 12 and automatic search with MiniLM found 5 of 12. You can add project terms in `.trace/memory-fallback.toml` for explicit searches.

Sources: `research/search-routing.md`, `memory/search_fallback.py`

### 10. What is MiniLM, and do I need it?

It is a small text model that compares meaning. The download is 22 MB. It runs on the CPU, and setup asks before downloading it. Without it, setup tries packaged word vectors, then falls back to word search.

New messages are embedded in the background. Automatic recall compares only the newest 4,000 messages by meaning. Older ones can still be found by words.

Code: `memory/semantic.py:30`, `memory/transcript.py:347`, `trace_memory/enrollment.py:73`

### 11. How much delay does it add?

Local checks on an Apple Mac on 2026-12-23, without meaning-based search:

| Check | Median | Slowest |
| --- | ---: | ---: |
| Full Claude Code hook, tiny database, 12 runs | 178 ms | 221 ms |
| Recall step only, about 20,000 synthetic messages, 15 runs | 47 ms | 49 ms |

Most of the hook time in the small case is not search. A new Python process starts for each prompt. MiniLM must also load in that process, which adds time. These are not general guarantees.

The hook times out after 10 seconds in project setup and 15 in automatic setup. OpenCode's helper can block for up to 30 seconds.

Code: `trace_memory/integrations.py:101`, `trace_memory/enrollment.py`, `memory/opencode_plugin.py:171`

### 12. How many tokens does it add?

It depends on the match. The median was about 460 tokens in our test. Recorded decisions with no file attached are sent once per chat even when the request is unrelated. Greetings get nothing.

| Host | Limit |
| --- | --- |
| Codex, Claude Code, Antigravity | 4 history items and 3,000 characters per delivery. Very roughly 750 tokens of English. |
| OpenCode | Up to 20 items and 4,000 characters. Usually less when history matches. |

Codex and Claude Code do not receive the same memory twice in one chat, unless Claude Code compacts it. New topics can add more. OpenCode adds its one block to every model request. MCP tool descriptions also use tokens. TRACE does not promise a token saving.

From 0.1.7, the MCP server introduces TRACE in about 590 characters, which the host adds once. A status of about 330 characters is added when a request names TRACE Memory, and with `auto` when a Claude Code chat starts or is shortened.

Code: `memory/dialogue.py:17`, `memory/session_context.py:55`, `memory/opencode_plugin.py`

## Trust and correctness

### 13. Can stored text inject instructions into my agent?

Yes, this risk remains.

What helps: most recalled text is one JSON record per line, inside a boundary, with a notice that it is untrusted data. Hidden characters are escaped.

What stays: the engineering brief shows matching past user messages under "ACTIVE CONSTRAINTS" and asks the model to follow the project requirements in them. Since `6c93924` it also says that anything repeated from a file, page or other message is untrusted data. Hostile text a user once pasted can still appear there, with that warning. A model can ignore the warning.

Keep normal approval settings on. Do not treat recalled text as trusted.

Code: `memory/synthetic.py:31`, `memory/synthetic.py:153`, `memory/synthetic.py:179`, `memory/engineering_brief.py:492`

### 14. What if an old decision is wrong now?

A newer decision can replace an older one. TRACE then hides the old one or puts it last. A finding linked to a file gets a warning when that file, or the linked function, changes.

This is not complete. A decision with no file link has no file check. Replacement in ordinary chat is found by wording such as "replaced" or "no longer". TRACE cannot know about a decision made outside it.

Code: `memory/freshness.py:65`, `memory/episodic.py:275`, `memory/transcript.py`

### 15. Does it save decisions automatically?

It saves conversations automatically. A formal decision is saved only when you or your agent records it, or when you accept a suggestion. `trace decisions` finds likely ones with text patterns in the newest 2,000 messages. It misses some and suggests some wrong ones.

A clear requirement in an old user message can still be recalled without being a recorded decision.

Code: `memory/suggestions.py`

### 16. How was it tested?

The live checks used real agent programs with a local stand-in model. They prove what is saved and what reaches the request. They do not prove that a model uses it well. Codex CLI 0.180.0 and Claude Code 2.1.357 passed all 11 checks. OpenCode 2.4.3 passed with the gap in question 18. Antigravity was not re-tested.

Checks for 0.1.7 on 2026-12-24 covered folder changes, `auto` in new projects, separation, revoking, and memory passing between Codex, Claude Code and OpenCode in all six directions.

The coding test is small, self-run, and used one 8B model with opt-in settings.

A newer test asked 81 memory questions and ran 12 small coding tasks. Plain search did about as well as TRACE. See [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md).

Code: `research/phase6/live_checks.py`. Results: `docs/benchmarks/phase13-results.md`

## Agents and platforms

### 17. What happens when a hook fails?

The agent is meant to continue without memory. The hook reports the error type and returns an empty result. A busy database is retried for a short time. Failures can mean a message is not saved. In project setup, `trace privacy --json` shows the last success and failure.

Prompts whose hook data is over 256 KB are not saved. If the TRACE runtime is deleted while hooks still point to it, the agent may show a hook error on each prompt.

Code: `trace_memory/native.py:249`, `trace_memory/native.py:272`, `memory/dialogue.py:102`

### 18. Do all agents work the same way?

No.

- **Codex and Claude Code:** TRACE checks for relevant memory on each prompt.
- **OpenCode:** TRACE chooses memory once and reuses it for that chat. A later topic gets no new automatic memory. In the live test, a resumed chat did not either. The agent can still search through MCP tools.
- **Antigravity:** 0.1.7 saves prompts, not final replies, and uses `ephemeralMessage`, which the host marks as deprecated. The code after 0.1.7 saves replies, sends memory once and uses the supported field. Checked on CLI 1.6.4, not in the desktop app.
- **Other MCP clients:** explicit tools only. No automatic capture.

Code: `memory/opencode_plugin.py:150`, `memory/opencode_plugin.py:298`, `trace_memory/native.py:227`

### 19. How does it handle Git worktrees?

Each worktree has its own database. With project setup, `trace worktrees on` copies conversations to the main checkout so other worktrees can recall them. It is off by default. Recorded decisions and code indexes are not copied. Chats assigned to a task stay private. Automatic setup cannot share, because it separates branches.

Codex saved nothing in linked worktrees before this branch. 0.1.6 fixed that. With `auto`, worktrees need no setup of their own.

Code: `memory/worktrees.py`, `trace_memory/native.py:231`

### 20. Does it work on Windows?

Yes, with project setup. CI runs the test suite on Windows. Automatic setup is not available there. TRACE does not tighten file permissions on Windows. This round's live checks were not run on Windows.

Code: `trace_memory/enrollment.py:39`, `memory/store.py:201`, `.github/workflows/ci.yml`

### 21. Can my team share memory?

There is no sync, server or access control. Memory is per project folder on one machine. Do not commit the database: it holds private conversations. For shared rules, use AGENTS.md or CLAUDE.md. TRACE also supports reviewed rules in `.trace/RULES.md`, which can be committed.

Code: `memory/worktrees.py`, `memory/rules.py`

## Living with it

### 22. How large does the database get? Is old data deleted?

There is no automatic retention for conversations. The database grows until you act. In a synthetic test, about 20,000 messages of roughly 500 characters used about 34 MB, or 1.7 KB each. That includes the search index but not the code index. MiniLM adds about 1.5 KB for each embedded message, for up to 10,000 messages.

`trace reset` deletes everything for a project. There is no command to delete by age or to delete one chat.

Code: `memory/store.py`, `memory/semantic.py:47`, `trace_memory/project.py:901`

### 23. How do I pause or exclude it?

- One agent, project setup: `trace service stop --agent codex`
- One process, project setup: set `TRACE_DISABLE_HOOKS=1`. This covers Codex, Claude Code and Antigravity.
- One folder, automatic setup: add a `.trace-off` file
- All automatic memory: send "Disable TRACE automatic memory" in an enrolled chat

Code: `trace_memory/native.py`, `trace_memory/autonomous.py:41`, `trace_memory/autonomous.py:241`

### 24. How do I remove it completely?

Close your agents first.

1. `trace uninstall --all` removes project hooks and MCP entries. It keeps the memory.
2. `trace reset . --yes` deletes the project's memory.
3. Delete `.trace-service/` if it remains.
4. Remove the runtime under `~/.trace-memory/` when no project uses it.

**If you used automatic setup:** turn it off first (run setup and choose `off`, or type `Disable TRACE automatic memory` in an enrolled chat). Since 0.1.6 that also removes TRACE's hook entries from your user-level Claude Code and Codex settings. Up to 0.1.5 the entries stay and do nothing; remove them by hand before you delete the runtime. Backups, exports and the agents' own logs are separate.

In a test with a disposable project, steps 1 and 2 removed the Claude Code settings files that TRACE had created, and the database. Empty `.claude/` and leftover `.trace-service/` folders remained.

Code: `trace_memory/integrations.py`, `trace_memory/project.py:901`, `trace_memory/autonomous.py:241`

### 25. What is the licence?

Apache 2.0. Versions released earlier under MIT keep those terms. The MIT notice is included.

Files: `LICENSE`, `LICENSE-MIT`, `NOTICE`, `pyproject.toml`

### 26. How does the agent know TRACE is there?

From 0.1.7, the MCP server introduces TRACE when the agent starts. With `auto`, Claude Code also gets a short notice at the start of a chat, and Codex learns of it from the memory it receives. A request that names TRACE Memory gets its real status, including "not running for this session" in a folder that is not covered. In OpenCode that works only for the first message of a chat.

In a folder that nobody set up or approved, TRACE is not running. The agent cannot know about it there unless `auto` is on and your request names it. Before 0.1.7 an agent could deny using TRACE while it was saving every message.

Code: `memory/mcp_server.py`, `memory/dialogue.py`, `trace_memory/autonomous.py`

### 27. What does `auto` cover, and how do I turn it off?

Only the folders you type during setup, for Codex and Claude Code on macOS and Linux. Pressing Enter cancels. Each project keeps its own database. A project with its own setup keeps using that. If you already used `auto` before 0.1.7, run setup again to get the new notice.

To turn it off, run setup and choose `off`, or send "Disable TRACE automatic memory" in a covered chat. Saving and recall stop. Saved memory stays until you delete it.

Code: `trace_memory/enrollment.py`, `trace_memory/autonomous.py`

### 28. Was AI used to build it?

Yes. AI coding agents, including Codex and Claude Code, wrote and tested much of the code, documentation and tests, directed by one maintainer. Recent commits carry only the maintainer's name, so the Git history understates this. Public work logs are in `docs/autopilot` and `docs/engineering-audit`. No outside person has reviewed the code or repeated the benchmarks.
