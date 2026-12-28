# Hacker News founder brief

**This is not text to post.** It holds facts and talking points. Write the title, the post and every comment yourself, in your own words. Do not paste from this file, and do not ask an AI to write or polish what you post. Hacker News asks for this directly (see section 1).

Prepared 2026-12-23 and updated 2026-12-28 for 0.1.8, from the repository, the live HN pages and each alternative's own public pages. Short answers with file references are in [TECHNICAL_FAQ.md](TECHNICAL_FAQ.md).

## 0. Settle these before posting

| Item | Why it matters |
| --- | --- |
| **0.1.8 is prepared, not published.** PyPI serves 0.1.7. | From 0.1.2 to 0.1.7, automatic memory delivers decisions as current after the code changed. Release first. |
| **Nobody outside the project has tested it in a recorded trial.** | Run the [five-person beta](BETA_TEST_PROTOCOL.md) first. The bugs fixed in 0.1.7 came from real use, not from the test suite. |
| **Plain `trace` on macOS runs Apple's tool.** | The README gives the full command. People will still type the short one. |
| **Code scanning shows 152 open alerts on `main`** (2026-12-24). 20 are marked critical and 131 high. | GitHub shows them to people with write access, not to the public. The four critical ones in shipped code start a program with a fixed argument list and no shell. The other 16 are in tests, research and packaging scripts. See [SECURITY_REPORT.md](SECURITY_REPORT.md). |
| **Internal work logs are public** in `docs/autopilot` and `docs/engineering-audit`. | They show AI agents doing and auditing much of the work, and hold older, less favourable results. See "AI-assisted development" below. |

## 1. What the HN rules say

Read on **2026-12-23**: [Guidelines](https://news.ycombinator.com/newsguidelines.html), [Show HN rules](https://news.ycombinator.com/showhn.html), [FAQ](https://news.ycombinator.com/newsfaq.html), and the [moderator's Show HN tips](https://news.ycombinator.com/item?id=22336638). Read them again on the day. They can change.

**AI-generated text**

- Posts must not contain generated text. Comments must not contain generated or AI-edited text. The guidelines say: "HN is for sharing between humans."
- The moderator's tips go further: do not use an LLM even to tidy up wording.
- Automated posting is not allowed.

**Votes and comments**

- Do not ask anyone for upvotes, comments or submissions. This includes friends, users and group chats.
- The FAQ says HN penalises or bans posts, accounts and sites that do this.
- The tips also warn against supportive comments planted by friends or users.

**What qualifies as Show HN**

- It must be something you made and other people can try. Software they can run qualifies. Landing pages, sign-up pages and blog posts do not.
- It must be non-trivial, and you must have worked on it personally. The rules discourage quickly generated one-offs. They ask you to explain how and why you made it.
- You must be around to discuss it.
- Early-stage work is fine. Work that is not ready to try is not.
- Remove barriers such as sign-ups. TRACE needs no account.
- A small version bump is usually not enough for another Show HN. Treat this as your one good attempt for now.

**Titles**

- A Show HN title starts with "Show HN".
- No capitals for effect, exclamation marks, praise or needless numbers.

**Account and follow-up**

- The tips advise against a username that matches your company or project. Check this if you planned to use `PruvCode` or `TRACE`.
- The tips suggest adding the backstory, a clear statement of what it does, what is different, and links to earlier HN threads.
- HN is not mainly for promotion. Taking part in other threads is normal; posting only your own work is not.
- Do not delete and repost.
- Comments should be kind and curious. Do not comment on voting, or accuse people of bad faith.

## 2. Facts about the project

**The problem**

- A new coding-agent chat starts without the last chat's conversation.
- People often switch between agents. Built-in memory usually belongs to one vendor's tool.
- A notes file helps, but someone has to write it and keep it current.

**What TRACE does**

- It saves prompts and final replies from supported agents into a SQLite file inside the project.
- On a new request it searches that file and adds a small amount of matching history.
- It keeps decisions, findings and links to evidence. It can warn when a linked file has changed.
- It indexes code symbols, calls and imports. An agent or a person can query them.

**How it is built**

- Python 3.11–3.13. SQLite with FTS5 for word search. Tree-sitter for most code parsing.
- Codex and Claude Code connect through their own hooks. OpenCode uses a plugin and a local capture process.
- Agents can also call TRACE through a local MCP server over stdio.
- Optional search by meaning runs on the CPU, using packaged word vectors or MiniLM (22 MB).
- TRACE's memory code calls no LLM. No model summarises your chats.

**What is different, stated narrowly**

- One project memory shared by Codex, Claude Code and OpenCode. Live checks on 2026-12-24 covered all six directions between them.
- The original words are kept, up to a length limit. They are not replaced by an AI summary.
- Saving memory uses no model tokens. Adding memory to a request does.
- Decisions, conversations and code links sit in one local file.
- Each of these exists elsewhere in some form. Do not claim to be first or the only one.

**Project facts**

- Beta, 0.1.x, one maintainer, Apache 2.0. No paid support.
- The repository was public with 20 stars and 4 forks on 2026-12-24.
- This repository's history starts on 2026-09-20. The first PyPI release was 0.1.2, on 2026-12-17. Five versions came out in the week after, 0.1.2 to 0.1.6. Expect a question about that pace.

**AI-assisted development**

Say this early and plainly. Do not wait to be asked.

- AI coding agents, including Codex and Claude Code, wrote and tested much of the code, the documentation and these launch files. The maintainer directed the work and approved the releases.
- Recent commits carry only the maintainer's name, including commits an agent prepared. **The Git history understates how much AI was used.** Do not point to it as proof of human authorship.
- Four commits on `main` have the author name "Codex", and 21 files of public work logs name AI agents.
- The tests and benchmarks were also written with AI help. No outside person has reviewed the code or repeated the results.
- Only you can say how much you wrote and how you reviewed the rest. Do not give a percentage you cannot support.

## 3. Why it was built

The repository does not record a personal reason. This is what it does show:

- The first commits, from September 2026, are about capturing OpenCode chats and recalling them in a later session.
- Early research asked whether memory helps at all, and compared it with plain notes.
- An internal design note argued for "notes first" after notes did better than TRACE in small tests.
- Claude Code, Codex and Antigravity support came later.

**Only you can answer these:**

1. What happened that made you start? Is there one specific session you remember?
2. Did you try CLAUDE.md, AGENTS.md or Claude-Mem first? What was missing?
3. Do you use TRACE every day? On which projects?
4. Has it saved you real work? Has it ever got in the way?
5. How much of the code did AI agents write? How did you review it?
6. Why keep going after your own tests showed notes were as good or better?
7. Is there a business plan? Who will maintain this in a year?
8. Does anyone else use it regularly?

Question 5 is very likely to come up. The facts are under "AI-assisted development" in section 2. Answer it plainly.

## 4. Evidence, with honest framing

### Newest test, 2026-12-23

Full results: [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md).

- 81 memory questions: TRACE found 66 by default and 69 with MiniLM. Plain keyword search found 62 and plain MiniLM search 65. The ranges overlap. **TRACE does not clearly beat simple search at finding facts**, and it adds more text.
- TRACE's scores come after fixes made with these questions. Before the fixes they were 59 and 61.
- 12 coding tasks with an 8B model, on the build before the fixes: 0 solved without memory, 8 with TRACE, 8 with a notes file, 11 with the whole history in a file.
- TRACE added recorded decisions to 18 of 21 unrelated requests.
- What it does that search alone does not: saves automatically across agents, handles replaced decisions, keeps projects apart (no leaks in the tests), and reads code structure.

### Live checks, 2026-12-23 and 2026-12-24

These used real agent programs with a **local stand-in model**. They show what is stored and what reaches the model request. They do **not** show that a model uses it well.

| Host | Result |
| --- | --- |
| Codex CLI 0.180.0 | Passed all 11 checks |
| Claude Code 2.1.357 | Passed all 11 checks |
| OpenCode 2.4.3 | Passed, with one gap: memory is chosen from the first message of a chat. Later topics and resumed chats get no new automatic memory. |
| Antigravity | CLI 1.6.4 passed its own checks on 2026-12-28, on the code released as 0.1.8 |

On 2026-12-24, for 0.1.7, Codex 0.180.0-alpha.5, Claude Code 2.1.355 and OpenCode 2.4.3 also passed checks for folder changes and for memory passing between all three. Codex and Claude Code passed the `auto` checks: new projects, scratch folders, isolation and revoking. Source: [universal-agents.md](../docs/universal-agents.md).

### Published coding test

20 scenarios, one 8B model (`qwen3:8b`), run locally through OpenCode. Source: [phase13-results.md](../docs/benchmarks/phase13-results.md).

| Setup | Passed |
| --- | ---: |
| TRACE | 9 of 20 |
| Maintained notes | 3 of 20 |
| TRACE with its memory cleared | 1 of 20 |
| No memory | 1 of 20 |

Say these limits together with the numbers:

- The test is small. The absolute score is low: TRACE failed 11 of 20.
- You wrote the product and ran the test. No outside group has repeated it.
- The gap between TRACE and notes was **not statistically significant** by the report's own test (p = 0.07).
- TRACE beat its own memory-off version 8 to 0 (p = 0.008). Some scenarios share templates, so they are not fully independent.
- It used **opt-in settings**: adaptive delivery and no MCP tools. OpenCode setup does not use these by default.
- It does not show what happens with frontier models.

### Older results in this repository that readers may quote

| Test | Result | Source |
| --- | --- | --- |
| Two-session test, 10 synthetic tasks | TRACE 83%, notes 83%. TRACE used about twice the input tokens. | [reference.md](../docs/reference.md) |
| Later test on four tasks | Notes 8/8, TRACE 7/7. TRACE used about 14% fewer input tokens. | [FINAL_REPORT.md](../docs/engineering-audit/FINAL_REPORT.md) |
| Held-out functions, first run | TRACE 0/24, notes 1/24, no memory 1/24 | [MAINTAINED_NOTES_AUDIT.md](../docs/engineering-audit/MAINTAINED_NOTES_AUDIT.md) |
| Same tasks, new prompt format | TRACE 3/24, notes 4/24, no memory 1/24 | Same file |

Fair summary: memory often beat no memory. TRACE against good notes is mixed. Raise these results yourself. It is better than being shown them.

### Retrieval tests

- LongMemEval-S: 403 of 419 eligible questions had a relevant item in the top five. This measures **search only**. It is not the official answer score, so do not compare it with scores such as mem0's.
- RepoQA Python fell to 69%, from 80–81% in earlier versions. The report says so.
- Reworded questions, small authored set: keyword search found 0 of 12. With MiniLM it found 5 of 12. ([search-routing.md](../research/search-routing.md))

## 5. Limits to volunteer

Raise the first five early. They matter most to someone deciding whether to install.

1. **Not encrypted.** Conversations are plain text in SQLite. File permissions are the only guard, and on Windows TRACE does not tighten them.
2. **Redaction is best effort.** It matches patterns. It will miss some secrets. The audit found about 19 provider key formats that got through when pasted alone; those are now covered.
3. **Recalled text goes to your model provider**, as part of the agent's request.
4. **Prompt injection is reduced, not solved.** Most recalled text is framed as untrusted data. The "engineering brief" lists matching past user messages as active constraints and tells the model to follow the requirements in them. It now warns that text repeated from files or pages is untrusted, but pasted hostile text can still appear there, and a model can ignore the warning.
5. **Beta, with one maintainer.**
6. Decisions that are plainly stated are saved without asking, and wait for the user's review. At most five wait. Less direct wording is missed.
7. Automatic context is small: up to 4 items and 3,000 characters in the hook-based agents. The right item can be missed. OpenCode has different limits (see the FAQ).
8. Without a local model, reworded questions are often missed.
9. OpenCode picks memory once per chat.
10. Antigravity was checked on the CLI only, not in the desktop app or IDE.
11. There is no automatic clean-up. The database keeps growing.
12. There is no team sync.
13. Fully automatic setup is for macOS and Linux only, and for Codex and Claude Code only. Everything else uses setup per project.
14. Cloud sessions and Claude Cowork cannot reach local memory.
15. With `auto`, agents get memory but no TRACE lookup tools. Those need project setup.

**Serious bugs found and fixed in 0.1.6, 0.1.7 and 0.1.8.** Useful if someone asks how you test:

- Recall stopped after a chat's first turn.
- Codex saved nothing in linked Git worktrees.
- `trace init` could create a database that other accounts could read.
- About 19 provider key formats were not redacted when pasted alone.
- The agent was not told TRACE was running, and could deny using it.
- Messages were lost, or with `auto` saved in another project, after the agent changed folder.
- Automatic memory called a freshness check that did not exist and hid the error, so decisions about changed code arrived as current. A user, Jangwon Kim, found this.

These are serious bugs for a memory tool. Say so plainly.

## 6. Where alternatives are stronger

Checked on 2026-12-23 on each project's own page. Star counts change. Check again before quoting.

| Alternative | Where it is stronger | Where TRACE differs |
| --- | --- | --- |
| [Claude Code memory](https://code.claude.com/docs/en/memory) (CLAUDE.md and auto memory) | Nothing to install. Auto memory is on by default in local sessions. Plain Markdown you can edit. Shared across a repository's worktrees by default. | Auto memory belongs to Claude Code. Claude chooses what to keep. TRACE saves each prompt and final reply, and other agents can read them. |
| [Codex memories](https://learn.chatgpt.com/docs/customization/memories?surface=app) | Built in and maintained by OpenAI. Also redacts secrets. Works across the desktop app, CLI and IDE. | Off by default. Built by a model in the background, and belongs to Codex. |
| [AGENTS.md](https://agents.md) or plain notes | Simple, readable, in Git and shared with the team. Works in many agents. Matched or beat TRACE in several of your own tests. | Someone must write and prune it. TRACE saves chats without being asked. |
| [Claude-Mem](https://github.com/thedotmack/claude-mem) | Far larger user base (about 124,000 stars). Supports more agents. Records tool activity. Has a web viewer and optional cloud sync. | It uses an AI model to turn activity into observations. Its README says anonymous analytics are on by default, with an off switch. TRACE has no analytics and uses no model to save. |
| [Graphify](https://github.com/Graphify-Labs/graphify) | Stronger for understanding code. About 40 languages, plus docs, PDFs, images and video. Local code parsing. About 164,000 stars. | Mainly a map of the project. TRACE focuses on past chats and decisions, with a smaller code index. |
| [mem0](https://github.com/mem0ai/mem0) | Mature memory for people building AI apps. SDKs, a self-hosted server and a hosted service. Published benchmarks. | It needs an LLM and uses OpenAI models by default. It is a building block for apps, not mainly a coding-agent add-on. |
| [Basic Memory](https://github.com/basicmachines-co/basic-memory) | Notes are Markdown that people and AI both edit. Works with many MCP clients. Paid team workspaces. | AGPL-3.0. Built around notes. TRACE is built around automatic chat capture. |

Two more honest answers:

- **Searching old logs.** Claude Code already keeps local session logs, and an agent can search them. This is enough for some people. The logs are deleted after a set period, and they cover one agent.
- **Using nothing.** On small projects, good commits and a short notes file may be all you need.

Do not say TRACE beats any of these. The repository has no fair, current, head-to-head test against them.

## 7. Areas to improve

- Choose OpenCode memory again when the topic changes.
- Add retention: delete by age, by session or by message.
- Offer encryption, or document how to use an encrypted disk.
- Test with stronger models, more tasks, default settings and an outside reviewer.
- Close out the triaged code scanning alerts on GitHub.
- Check the Antigravity desktop app and IDE.
- Find a second maintainer.

## 8. Hard questions and the facts to use

Use the facts. Write the words yourself.

**Why not just use CLAUDE.md or AGENTS.md?**
- For stable rules, use them. TRACE does not replace them.
- Your own tests against notes are mixed.
- The case for TRACE is history nobody wrote down, and moving between agents.

**Agents have memory built in now. Why does this need to exist?**
- Claude Code and Codex both have it. That is a real risk to the project.
- The remaining difference is shared memory across vendors, the original text, and a file you control.

**9 of 20 is bad. Why publish it?**
- It is low. It was an 8B model with a time limit.
- The useful comparison is with the same setup and memory cleared: 1 of 20.
- It does not prove an effect on stronger models.

**You wrote the benchmark. Why trust it?**
- People should be cautious. The tasks and the product share an author.
- The method, weak results and scripts are in the repository. Outside runs would help.

**Did AI write this?**
- Yes, much of it. The facts to use are under "AI-assisted development" in section 2.
- Checkable: a public test suite, CI on three systems, and public audit logs that name AI agents.

**Is this safe to use at work?**
- It stores conversations unencrypted and sends recalled text to your provider.
- Ask whoever owns security. Use `.trace-off` for sensitive folders in automatic mode.

**Can a hostile file poison memory?**
- Yes, it is possible. Text an agent repeats, or a user pastes, can be saved and recalled.
- There is framing and a boundary marker. There is no guarantee. Mention the brief's weaker framing.

**Does it slow down each prompt?**
- One local check on an Apple Mac: a Claude Code hook took a median of 178 ms and at most 221 ms over 12 runs. That was a tiny database with no meaning-based search.
- With about 20,000 messages, the recall step alone had a median of 47 ms.
- Large projects, Windows and MiniLM were not measured in this check.

**Does it save tokens?**
- Do not promise this. It adds text to requests: a median of 456 tokens in the 81-question test, against 145 for keyword search and 1,386 for the whole history.
- In the local cohort it used fewer tokens per *solved* task, mainly because it solved more. An older test used about twice as many as notes.

**Does it phone home?**
- No telemetry was found in the code. The FAQ lists every network path.

**What happens if you stop working on it?**
- The licence is Apache 2.0. The data is an ordinary SQLite file on the user's disk.
- There is no second maintainer.

**Why Python and `uvx`?**
- The repository does not record a reason. This one is yours.

## 9. Launch day

**Before**

- [ ] Publish the release that contains the fixes. Confirm the version on PyPI.
- [ ] Install it from PyPI on a clean Mac, Linux and Windows machine. Follow only the README.
- [ ] Uninstall it too, and check what stays behind.
- [ ] Make sure the README, website and benchmark pages show the same numbers and version.
- [ ] Settle the items in section 0.
- [ ] Check that private vulnerability reporting works and that `SECURITY.md` matches.
- [ ] Prepare a way to release a fix quickly. The last release stalled waiting for macOS runners.
- [ ] Write your post yourself. Read the rules again.
- [ ] Look for earlier related threads. A search on 2026-12-23 found none about TRACE. Related: [Beads](https://news.ycombinator.com/item?id=45566864), [Claude Memory](https://news.ycombinator.com/item?id=45684134).

**During**

- Pick a day when you are free for many hours.
- Answer questions yourself. Say "I don't know" when you don't.
- When someone reports a bug, thank them, reproduce it and open an issue. Say when a fix is really released, not before.
- If someone finds a security problem, move the details to a private report.
- If a criticism is right, agree and say what you will change.
- Do not argue about votes or ranking.

**Do not**

- Do not share the link with a request to vote or comment.
- Do not organise friends, users or other accounts. Do not use a second account.
- Do not use AI to write or edit replies.
- Do not delete and repost if it gets little attention.
- Do not call the project secure, private by design, production-ready or better than the alternatives.

**After**

- Turn repeated questions into documentation.
- Publish what broke and what you fixed.
