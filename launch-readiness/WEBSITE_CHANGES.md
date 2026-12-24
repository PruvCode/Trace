# Website changes

> The list below was applied and deployed on 2026-12-24, except the optional items.

## For 0.1.7

Changed and built on 2026-12-24. Not deployed.

| Page | Change |
| --- | --- |
| Home and search description | The same opening line as the README and PyPI. The claim that TRACE "reduces unnecessary context consumption" is gone |
| Home, benchmark list | Says that a later test went against the "-88.6% memory text" result |
| `/benchmarks` | "Payload Efficiency" is now "How much memory text TRACE adds", with the later result where plain search used less text |
| `/docs.html` | Explains `auto` for new projects |

## Earlier list

Checked on 2026-12-23 at https://tracememoryai.vercel.app/. The website source is not in this repository, so nothing was changed there. "Current" is the text on the live page.

Do these first: items 1, 2, 4, 6 and 11.

## All pages that show commands

| # | Page | Current | Replace with | Why |
| --- | --- | --- | --- | --- |
| 1 | Home, step 02 | `trace doctor` and `trace index` | `uvx --from trace-recall trace doctor` and `uvx --from trace-recall trace index` | Bootstrap does not put TRACE on `PATH`. On macOS, plain `trace` runs Apple's `/usr/bin/trace` and fails. |
| 1 | Home, step 03 | `trace status`, `trace lookup "YOUR_SYMBOL"`, `trace context "YOUR_QUERY"` | The same commands, each starting with `uvx --from trace-recall trace` | Same |
| 1 | `/docs.html`, Installation, both tabs | `trace doctor`, `trace index`, `trace status` | The same commands, each starting with `uvx --from trace-recall trace` | Same |
| 1 | `/docs.html`, above the first later example | No note | "Examples below write `trace` for short. Type `uvx --from trace-recall trace`, or use the full path that setup prints." | Covers the other examples on the page |

The bootstrap commands themselves are correct.

## Home page

| # | Current | Replace with | Why |
| --- | --- | --- | --- |
| 2 | Meta description: "Persistent memory for coding agents. Your codebase, past conversations, decisions and changes — always in context." | "TRACE is an open-source memory layer for AI coding agents that reduces unnecessary context consumption across coding sessions." | "Always in context" is not true. TRACE adds a few matching items. This also matches the README. |
| 3 | "TRACE gives your coding agent local project memory. Find a function, recover a decision and check the commit behind it." | Put the sentence from item 2 first, then keep this text | Same positioning everywhere |
| 4 | "plus 1,092 pytest tests and ruff lint" and "(1,092 passed, 33 skipped, 0 failed)" | Remove the count, or say "1,161 tests passed on version 0.1.5" | The number is out of date. A count goes stale with each release. |
| 5 | "Verified against LongMemEval-S (419 scored), …" | "We tested version 0.1.2 on parts of these public datasets: …" | We ran the tests ourselves, on 0.1.2. "Verified" can suggest an outside check. |
| 5 | Result panel: "trace-recall · Evaluated on external datasets" | "trace-recall 0.1.2 · Our own runs on public datasets" | Same |
| 5 | "RepoQA (Py 69/100 · Go 64/100 Hit@3)" | "RepoQA search only (…)" | This is not the official RepoQA score. The benchmark page already says so. |
| 5 | "-88.6% payload vs BM25" | "-88.6% memory text vs BM25 on 50 questions" | Do not let it read as a saving on a whole coding session |
| 6 | "Configures Codex, Claude Code, OpenCode, and Antigravity." | "Sets up Codex, Claude Code, OpenCode and Antigravity. What is automatic differs by agent. See the agent guide." | OpenCode chooses memory from the first message only. Antigravity replies are not saved. |
| 7 | "no API key or model download needed" | Keep. Add "An optional 22 MB model improves matching of reworded questions." | Correct, but it leaves out the option that setup offers |

## `/benchmarks`

| # | Current | Replace with | Why |
| --- | --- | --- | --- |
| 8 | "CURRENT MAIN VERIFIED" (five cards) | "MEASURED ON 0.1.2" | The results are from commit `56f7b0a84742`, version 0.1.2. They are not results for current `main`. |
| 8 | "TRACE (Current Remediated)" | "TRACE 0.1.2" | Same |
| 9 | "Install verified release: `uvx --from trace-recall trace bootstrap` · PyPI trace-recall == 0.1.2" | "Install the latest release: `uvx --from trace-recall trace bootstrap`. Results on this page were measured on 0.1.2." | The command installs the newest version, not 0.1.2 |
| 10 | "Verified Retrieval & Memory Benchmarks" | "Retrieval and memory benchmarks" | The page says the runs are self-conducted |
| 4 | "1,092 passed · 33 skipped · 0 failed" | "1,092 passed · 33 skipped · 0 failed (version 0.1.2)" | True for that commit only |
| 10 | "Ubuntu, Windows & CodeQL passed (PR #41; macOS runner queue pending)" | "See the [latest CI runs](https://github.com/PruvCode/Trace/actions)" | Old status |

The [repository report](https://github.com/PruvCode/Trace/blob/main/docs/benchmarks/phase13-results.md) gives 119/345 for Agent Retrieval Bench and 65% for RepoQA Go. This page gives 120/345 and 64/100. They come from different commits. State the commit beside each number, or show one set only.

### 11. Phone layout bug on `/benchmarks`

At 375 px wide, the suite cards are 486 px wide. The page hides the overflow, so text on the right is cut off and cannot be reached by scrolling.

```css
.bench-grid { grid-template-columns: minmax(0, 1fr); }
```

Applying this in the live page at 375 px made the cards fit. The tables then scroll sideways in their own boxes.

## `/docs.html`

| # | Current | Replace with | Why |
| --- | --- | --- | --- |
| 12 | "requires Git, uv or Python 3.11–3.13 with SQLite FTS5" | "requires Git, uv and Python 3.11–3.13 with SQLite FTS5" | The bootstrap command needs both. The home page says "and". |
| 13 | Antigravity: "`PreInvocation` captures prompts and can supply ephemeral context in supported local versions. The delivery field is deprecated by the host." | Add: "Replies are not saved. Checked on App 2.34.0 for Windows only." | Antigravity has no hook for finished replies |
| 13 | OpenCode: "A plugin supplies bounded context and the local MCP server provides explicit search." | "A plugin adds memory chosen from the first message of a chat. Use MCP search for later topics." | Live check on OpenCode 2.4.3 |
| 13 | Claude Code: "Native prompt and reply hooks with project-local MCP registration." | Add: "TRACE also reads the current chat's log to save messages sent while Claude is working." | True since 0.1.5. Users should know. |
| 14 | Other stdio clients: "Run `trace init` and use the server command printed by `trace mcp`" | "Run setup, then the full `trace mcp` path it prints, and use that server command" | Run through `uvx`, `trace mcp` prints a temporary Python path that can disappear |
| 15 | "Can TRACE run in a Git worktree? Yes. …" | Add: "For Codex, set up TRACE in the main checkout and in each worktree." | Codex runs the main checkout's hooks in linked worktrees |
| 15 | Privacy: "TRACE stores project history on disk." | "TRACE stores project history on disk without encryption." | Local does not mean encrypted |
| 16 | "Every published benchmark claim is backed by verified runs on external benchmark datasets with pinned revisions and raw manifests." | "The benchmark page lists the version, dataset and limits for each result. We ran the tests ourselves." | Too broad. The repository also has small tests of its own. |

Wait for the release after 0.1.5 before publishing the worktree text (15). That support is not in 0.1.5.

## `/themes.html`

| # | Current | Replace with | Why |
| --- | --- | --- | --- |
| 17 | Footer: "Open source under MIT · Research preview" | "Apache-2.0 · Local-first agent memory" | New releases use Apache 2.0. The other pages already say so. |

## Optional

- `/robots.txt` and `/sitemap.xml` return 404. Search engines can still index the site.
- No page has social preview tags (`og:title`, `og:description`, `og:image`). Shared links will look plain.

## Checked and fine

- The internal pages, the two benchmark data files, and the GitHub and dataset links tested all returned HTTP 200.
- `/benchmarks.html` redirects to `/benchmarks`.
- At 375 px, the home and themes pages fit. The docs page fits too, apart from long code lines inside their own boxes.
- Not checked: other phone sizes, Safari, Firefox, or the interactive walkthrough step by step.
