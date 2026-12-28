# TRACE reference

Detailed commands for memory, evidence, rules, graph browsing, and benchmarks. For setup, see the [README](../README.md#installation).

The examples write `trace` for short. Setup does not add it to your `PATH`, and macOS has
its own `/usr/bin/trace`, which is a different tool. Type `uvx --from trace-recall trace`
instead, or use the full path that setup prints.

[System overview](architecture/README.md) · [Search flow](architecture/retrieval.md) · [Benchmark methods](benchmarks/README.md)

## Memory Storage

- Each initialized project has its own SQLite + FTS5 database at
  `<project>/.agent-memory/memory.db`. Use a separate project root for
  each memory scope.
- Keep `.agent-memory/`, `.trace-service/`, and backups out of Git.
  `trace init` and `trace doctor` flag project storage that Git could stage
  or is already tracking.
- Structural rows are rebuilt deterministically on `trace index`;
  episodic events are append-only until you run `trace reset`.
- Explicit searches bound their results. CLI and MCP context search apply
  an additional size cap.
- Automatic recall selects a bounded set using available request and task
  signals, then uses recency to fill space. Native Codex, Claude Code and
  Antigravity hooks use up to four items and 3,000 characters of project
  context. OpenCode uses a separate budget. Unrelated newer sessions can
  displace older context. Codex, Claude Code and Antigravity check every request and skip
  memory the chat already has. OpenCode chooses memory from the first message. Use explicit search for a specific older record.
- Recorded findings can carry a lifecycle (stored in the event payload; older
  events stay valid): `status` is `hypothesis`, `observed` or `verified`, and
  `supersedes` names earlier event ids a finding replaces
  (`trace record --status verified --supersedes 12`, or the MCP
  `record_event` tool's `status`/`supersedes` arguments). The CLI accepts
  `verified` for user-reviewed records. The MCP tool rejects that status
  and requires `source` to be `agent`. The CLI relies on local access
  controls for who can write records. New sessions are
  shown only current findings, with hypotheses and verified findings
  labeled; superseded ones stay searchable (`superseded_by` in
  `search_events`). A finding linked to a `file` is flagged
  "may be stale" when that file changed or disappeared after it was
  recorded; unrelated changes never flag it. See
  [Is a memory still current?](#is-a-memory-still-current). Earlier transcript messages
  carry no lifecycle: they are shown as history, labeled by session.
- Natural-language event and transcript searches rank qualified partial
  matches. For example, `session timeout bug` can find `timeout for sessions`.
  Identifiers, quoted phrases and explicit search syntax retain literal or
  structured matching.
- Injected synthetic memory is labeled `[TRACE PROJECT MEMORY - ...]` and
  is never re-captured as ordinary transcript memory. Engineering briefs use a
  targeted historical-context footer (`BRIEF_FOOTER`) preserving current-request
  precedence without triggering internal storage inspection, while raw
  transcripts retain `SYNTHETIC_FOOTER`.
- Adaptive context management (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`, opt-in;
  default `legacy`) uses `trace brief` / `memory.context_engine` to assess task
  necessity, preserve mandatory constraints, format per-model briefs, and
  deduplicate repeat deliveries only within verified `(project, session, epoch)`
  and SHA-256 `content_hash` receipts.
- Inspect with `trace status` / `trace report`, or open the SQLite file
  with any SQLite browser.

## Project rules (approved engineering notes)

Approved rules live in `.trace/RULES.md`, in Git, next to the code they govern:

```markdown
## memory/store.py :: clamp_limit
- Reject fractional floats in clamp_limit by returning DEFAULT_LIMIT.
  checks:
    - py: clamp_limit(8.5) == DEFAULT_LIMIT
    - pytest: tests/memory/test_store.py::test_clamp_limit
  <!-- why: trace:event=42 -->
```

- **Approval.** TRACE takes rule definitions from the committed
  `.trace/RULES.md` at the selected approval ref, scoped to the project.
  It tries the ref supplied by `--ref` or `TRACE_RULES_REF` first. By
  default it tries the local remote-tracking default branch, then local
  `main` or `master`. Working-tree-only changes are proposals. Local and
  remote-tracking refs are mutable, and TRACE cannot verify GitHub protection,
  the identity of an approver, or how the ref was populated.
- **CI trust.** To enforce a reviewed policy, fetch the trusted base commit
  and pass its full SHA to
  `trace rules check --all --strict --ref APPROVED_COMMIT --json`. Obtain
  that SHA from the protected base in trusted workflow metadata. Strict
  mode checks whether TRACE can read the selected authority. Review and
  protection are repository controls. Without them, approval means only
  that a rule was found at the selected Git revision. Check for covered
  executable rules where verification is required, since
  `nothing to check` also exits zero. TRACE's CI runs its own tests
  and wheel checks. It has no approved-rule enforcement job.
- **What the agent sees.** When a request names a rule's function (or a
  file-level rule's file), the session-start hook injects the bare approved
  sentence, exactly as a maintained notes file would give it, instead of the
  recall block. One rule is one sentence; several are a bullet list. No title,
  scope or check lines are added: on TRACE's development tasks every such
  addition cost the agent tasks. With no matching rule, recall is unchanged.
  Deeper memory (task context, evidence, events, graph, transcripts) stays
  available through the MCP tools and CLI. MCP `get_rules` shows scope,
  checks and proposed rules.
- **What checks verify.** `trace rules check` runs the checks of approved
  rules for files changed since `HEAD` (`--all` in CI) with the project's
  interpreter, in a subprocess with a timeout and a minimal environment.
  A check can import or run code from the working tree under test. Run
  checks in an environment appropriate for that code. The subprocess is
  not a security sandbox. TRACE ordinarily retries an executable failure
  once and classifies the result:
  - `regression_in_progress`: an uncommitted change fails the check.
  - `stale_or_regression`: committed code fails; a person decides whether the
    rule or the code is wrong.
  - `missing_check`, `flaky` and `environment` are inconclusive. Skipped
    and expected-failure pytest cases cannot verify a rule.

  Every run prints a `verdict`: `verified`, `failing`, `inconclusive` or
  `nothing to check`. Exit codes:

  | Exit code | Meaning |
  |---|---|
  | 0 | verified, nothing to check, or an explicitly overridden inconclusive run |
  | 1 | failing |
  | 3 | inconclusive |

  `--allow-inconclusive` can override an inconclusive execution outcome.
  Failures and approval-source errors retain their nonzero exits. JSON
  includes the verdict, executed and skipped counts, and override status.

  Each failure carries:
  - a `next:` step;
  - the commits touching the file since approval;
  - the rule's provenance;
  - `repeated`, when the same file content already failed the same check
    (state in `.agent-memory/rule-checks.json`).

  Rules with no checks are listed as not verified. Write one bullet per
  requirement so each clause has its own checks.
- **What checks are not.** A check result is evidence, not a verdict on
  correctness:
  - TRACE reports; it never edits code.
  - Its guidance never asks for code to be bent to fit a disputed rule. If the
    rule is wrong for a change, propose a rule change for review.
  - A repeated identical failure says stop and escalate to a person.
  - Repair loops belong to the agent, under its own budget.
  - A rule can be withdrawn or replaced only by a reviewed change to
    `.trace/RULES.md`.
  - Lessons that don't reduce to a reliable check stay plain notes, with no
    check.
- **Propose from a fix (prototype).** `trace rules propose <commit>
  [--pythonpath src] [--later 5] [--learn] [--write]` turns a fix commit that changed
  code and tests into a proposed rule:
  - Its checks are the test functions the commit added or changed.
  - It is scoped to the changed function.
  - Its sentence is the commit subject, to be reworded in review.
  - Each check is run in a temporary worktree. It must **fail** (not error) on
    the parent with the new tests present, and pass on the fix. Checks that
    don't are dropped and listed.
  - Up to `--later` subsequent commits touching the file are checked. Each
    failure there is reported as a possible false alarm, a vanished test or
    an environment problem.
  - On a trusted project, `--learn` records the verified test transition
    in local TRACE memory with Git references to the source and tests.
    Initialize TRACE first. The fix must be an ancestor of HEAD, the source
    and kept tests must match the fix, and no later check may have failed.
    A repeat returns the same event ID. This records what the tests did.
    Approval of the rule still requires review. The model cannot use
    `record_event` to grant itself verification.
  - `--write` appends the block to `.trace/RULES.md` as a *proposed* rule, with
    `fails-before`/`passes-after` provenance, and keeps the full report in
    `.agent-memory/guardrails/<sha>.json`. Approval is still a reviewed merge.
  - An approved check whose test was later renamed or removed is reported as
    `missing_check` and makes the verdict inconclusive.
- **Inspect.** `trace rules list [--file PATH] [--json]`,
  `trace rules check [--all] [--json]`, `trace preview --query-stdin` (what would be
  injected).
- **Disable.** `TRACE_NOTES_FIRST=0` switches automatic delivery back to
  ordinary memory context. To withdraw an executable rule, change it in the
  selected approval source through your review process. Deleting the
  working-tree copy leaves committed checks at that source in effect.

## Task library

Give an investigation a stable ID and optionally group it by subsystem. The
commands below use the current project. Use `--project` to select a different
project for `trace task`.

```text
trace task create --title "Login timeout" --subsystem auth
trace task list --subsystem auth
trace record --type attempt --task TASK_ID --message "Increasing the timeout did not fix login"
trace events --task TASK_ID --query timeout
trace task show TASK_ID
```

Use the ID returned by `trace task create`. `trace task link TASK_ID EVENT_ID`
assigns an existing unassigned event to the task. Use `trace events` to find
legacy event IDs. Existing event searches without a task filter still search
the project. OpenCode uses an explicit session binding to select task context.
Bound sessions can also receive up to two matching messages from prior sessions assigned to that task.
Unbound sessions receive general findings and unassigned conversations.

Attach evidence when recording an event:

- `--transcript-evidence MESSAGE_ID` links a message in this project's TRACE
  database. Find its ID with `trace transcript search`.
- `--git-evidence FULL_COMMIT:project/relative/file.py` links a file at a commit
  already present in the local Git repository. Resolve the path from the
  TRACE project root, including when TRACE is initialized within a Git
  worktree subfolder.

Both flags are repeatable, up to ten references total. TRACE stores links
without copying transcript text or Git file contents into the event. A link
identifies a source and does not verify the finding. In MCP, use the optional
`task_id` on `record_event` and `search_events` and pass references in
`record_event.evidence` as objects with `type: "transcript"` and
`message_id`, or `type: "git"`, `commit` and `path`.

## Opt-in pytest outcomes

After setting up automatic OpenCode capture, enable structured test evidence for
this project with `trace test-capture on`. Use `trace test-capture status` to
inspect the setting and `trace test-capture off` to stop collecting new outcomes.
Only tool records created after opt-in are eligible. Turning it off preserves
previous evidence.

TRACE recognizes direct `pytest` and `python -m pytest` calls, including common
short options and simple test paths. Compound shell commands, other runners,
unfinished calls, and tool results with neither a recognizable summary nor an
exit code are skipped. The evidence contains an outcome, available counts,
and OpenCode source IDs. When pytest reports a failure, TRACE can recover up
to four project-local failing test identifiers in the bound task's context.
These identify historical checks to rerun. Raw shell commands, arguments,
assertion values, and error text stay in OpenCode. The outcome reflects the
tool's report.

When a verified decision names functions or methods, TRACE can show their
indexed definitions and the parts of the decision that name them. These links
help an agent check the definition and its callers before editing. TRACE
omits ambiguous names and definitions whose source has changed since indexing.
Run `trace index` after moving or editing code to refresh the locations.
Agents connected to the full TRACE MCP server can request the same task context
on demand using `get_task_context` with the task ID and the current query.
Pass a repository-relative `file` to retrieve only findings recorded for that
file. The CLI equivalent is `trace context "query" --task TASK_ID --file path/to/file`.

Use `trace transcript sessions` to find a captured OpenCode session and
`trace task bind-session TASK_ID SESSION_ID` to assign its future captured
outcomes explicitly. Without a binding the outcomes remain unassigned.
Use `trace events --query pytest` or the task's event history to inspect them.
Re-run `trace setup opencode --transparent` on upgrade to install the updated
plugin that passes the first prompt to the retrieval helper over standard input.
Restart OpenCode to load the plugin. If the TRACE monitor was already running
when you upgraded, run `trace service restart` to load the new capture code.

## Automatic decisions and reviews

You do not have to file decisions. There are two ways they get saved while you work:

- The agent records one with the `record_event` tool. TRACE tells it to do so at the start of each chat.
- When a turn ends, TRACE looks in it for plain statements such as "let's use Postgres" or "don't retry POST
  requests". It works offline with fixed patterns, so it misses some decisions and saves some that are not.
  What an agent stated by itself is saved only if files changed in that turn.

**Short answers.** People answer an agent with "option 2", "build it" or "the free one". TRACE treats such a reply like a
search: the options in the agent's message are the candidates, and it combines several clues.

1. **Number, order or name** in your reply, such as "2 for the first" or "the latter".
2. **Words and meaning** you share with one option, such as "the smaller download".
3. **What the agent said next**, such as "I set up Postgres, JWT and Fly.io".
4. **What changed** in that turn: files, functions and commit titles.

The last two separate replies that look the same. If you say "option 2" three times after four questions, the three whose
second option shows up in the agent's work are saved. They also stop a wrong save: if you say "option 2" and the agent
does option 1, nothing is saved. Options can be numbered, lettered, bullets, rows of a table, or two alternatives in a sentence.

TRACE saves the question, the full option, the options you did not pick and the agent's reason if it gave one, and links
both messages. "Yes" is saved with the one design question it answers. Permission for a step, such as "merge it", is not
a decision and is not saved. A new answer to the same question replaces the old one unless that one is verified. In
Claude Code, answers from its question window are read from the chat log.

If your reply points at an option and the match is not certain, TRACE lists the possible options to the agent. It is told
to ask you if more than one fits, and to record the full choice. `record_event` refuses a decision that only says
"option 2". OpenCode gives TRACE no chance to do this at that moment, so there the agent only has its instruction to record choices.

*How well it works:* in 20 conversations written for a final test and not used while building it, TRACE saved 15 of 18
choices and no wrong one. It missed three alternatives in one sentence, a plain "ok" to a recommendation, and "rate
limiting" as the answer to "I can add A, and I can add B". The conversations are in `tests/memory/choice_cases.py`.

TRACE adds the evidence it can check: the message, up to eight changed files, the functions and classes on the changed
lines, and up to three commits. It judges by time, so another program that changed a file in the same minutes is
included too. If two chats are active and TRACE cannot tell which one the agent's record belongs to, it adds nothing.

These decisions are **unconfirmed** until you review them. At most five wait at a time. How many call for a review
depends on the tasks finished since the last one. A task is a turn that changed the project.

| Finished tasks | Decisions that call for a review |
|---|---|
| 0 or 1 | 5 |
| 2 | 4 |
| 3 | 3 |
| 4 | 2 |
| 5 or more | 1 |

TRACE then tells the agent, once per chat, to finish your request and ask which to keep, reword or drop. It applies
your answer with the `review_decisions` tool. A decision confirmed this way is not marked verified, because TRACE only
has the agent's word for it. Accept it yourself with the command below to mark it verified. While five wait, no more are saved.

```bash
trace decisions
trace decisions accept ID --message "Optional clearer wording"
trace decisions reject ID
```

The list shows saved decisions first, then suggestions found in older chats. Suggestions are not recorded until you
accept them. Nothing is deleted: a dropped decision stays in the history but is left out of recall and is not saved again.

Long pasted documents, quotes, code and private task conversations are skipped. Chats from before you installed or
updated are not read automatically. OpenCode does not report the end of a turn, so its chats are read when the next
chat starts, and the review request comes at the start of a chat or in the result of `record_event`.

Set `TRACE_AUTO_DECISIONS=0` in the environment of the agent program to turn this off.

## Task context and evidence

Use `trace task bind-session TASK_ID SESSION_ID` to give a captured OpenCode
session its task context. Updated plugins refresh their cached context after
the binding changes. The task context prefers current findings and linked
test outcomes. If the task has no usable findings, TRACE searches unassigned
history for matches to the prompt. It excludes findings and conversations
assigned to other tasks.

```text
trace context "login timeout" --task TASK_ID
trace task show TASK_ID
trace evidence EVIDENCE_REF --task TASK_ID
```

Use a reference from the context block or `evidence_refs` in an event search.
The MCP tool `get_evidence` takes the same reference and optional task ID.
Expansion returns a redacted, framed page. Use its `next_offset` with
`--offset` or the MCP `offset` argument to continue. Source bodies over 64 KiB
and non-UTF-8 Git blobs receive a status instead of text.

Git freshness compares the recorded blob with HEAD and the checked-out file.
TRACE marks a changed or missing path stale and leaves freshness unknown when
it cannot establish a comparison. The startup block keeps superseded claims
out and shows up to two references per finding. Explicit expansion still
shows the original evidence with its supersession label. Freshness reflects
the files at context assembly or expansion time.

## Is a memory still current?

Each time TRACE delivers a decision or finding, it compares the code that memory is about with your files on disk.
Uncommitted changes count, and each branch or worktree is judged by its own files.

| State | Meaning | What the agent reads |
|---|---|---|
| Current | Everything TRACE can compare is unchanged | The memory without a warning |
| Stale | A linked file changed, moved or is gone | `STALE - check current code` on the same line as the decision |
| Unknown | There is nothing to compare with, or the check failed | `FRESHNESS UNKNOWN - check current code` on the same line |
| Not applicable | The memory names no file | The memory without a warning |

A stale decision is still delivered, because it may hold while the code moved away from it. A stale finding only
describes old code, so the brief leaves it out. Putting the file back makes the memory current again, and a chat hears
about each change. Confirming a decision does not make it current.

TRACE compares the saved copy of a linked file, or of one function when the decision names a unique symbol. For a
decision it saved by itself, it compares up to eight files changed in that turn. If there were more, the state
is unknown unless one of the eight changed. It cannot tell whether a change matters to the decision. Memories saved before TRACE kept snapshots
are stale if their file is newer or gone, and unknown otherwise. In OpenCode, a chat that is already open can keep the
memory it started with.

If a check fails, TRACE prints the kind of error to standard error, without saved text or paths.

## Browse the code graph

Use `trace graph` in an initialized project to start at the repository root.
Search by exact name, qualified name, or repository-relative path, then use
the returned entity ID to follow its parent, children and code relationships.

```text
trace graph --find apps/web/src/lib/media-gallery.ts.mountMedia
trace graph --node ENTITY_ID --limit 20
```

The graph stores resolved static links and reads unresolved observations from
the selected file's parser cache. It records working-tree generations, source file
hashes and one-based line and UTF-8 byte column locations for definitions.

Use `trace callers src/auth/tokens.ts.refreshToken` for resolved call sites.
If the name is ambiguous, choose a qualified name or graph ID. The CLI reports
truncation on stderr and supports `--offset` for the next page. Calls that share
the name but could not be tied to the definition are listed on stderr as
unconfirmed. Add `--include-unresolved` to repeat them on later pages. With MCP,
pass `detailed: true` to `find_callers` for totals, `next_offset`, and
disambiguation candidates. The default MCP result is a list of resolved callers.
When there are none, it lists the name matches with `unconfirmed: true`.
Web call resolution follows named and star re-exports, respects lexical
shadowing, and can map a package's build output back to source when a local
TypeScript config declares a unique `rootDir` and `outDir` mapping.

Use impact analysis to find files that may be affected by a change and
identify tests to inspect or rerun. It follows resolved static dependencies
and includes the source location of each step.

```text
trace graph --impact src/auth/tokens.ts --depth 2 --limit 20
```

Impact results are formatted for people in a terminal and emitted as JSON
when piped. Use `--format text` or `--format json` to choose explicitly.

Coding agents can call the same query with the `find_change_impact` MCP tool.
Targets can be repository-relative files, exact symbol names, `path::name`, or graph IDs.
Use `trace graph --cycles` or MCP `find_import_cycles` for groups of files
that can reach each other via imports and re-exports. Groups are capped at
100 paths each. A group lists members in alphabetical order.
For an ambiguous name, retry with a returned ID. Results are bounded and
include a `truncated` flag. Python `test_*.py` and `*_test.py` files and
JavaScript/TypeScript `*.test.*`, `*.spec.*`, and `__tests__/` files are marked
with `is_test`. These links describe static dependencies. They do not measure
runtime test coverage or account for unresolved dynamic references.

TypeScript imports can resolve through the nearest `tsconfig.json` using
`compilerOptions.paths` and `baseUrl`, including local relative `extends`
and JSON comments and trailing commas. This is a static subset of TypeScript
resolution. Package-provided configs and project references are outside it.

Automatic context uses task scope, exact indexed code entities and lexical
search. Context, event, and transcript searches handle focused questions,
contractions, possessives, and common variants such as `expired`. They also
match split identifiers such as `SignatureExpired` and repository-relative
paths such as `src/auth.py` or `src\auth.py`. A value such as `30` can
rank a matching decision higher. Explicit Boolean operators, quoted phrases,
prefix wildcards and field selectors keep strict matching. A colon after a
heading can be ordinary punctuation. With a local model, opt into conversation
vectors using [the transcript indexing option](local-code-search.md).

Recall prioritizes relevant decisions and linked evidence. It excludes
superseded events and transcript messages referenced only by superseded
events in the active task. Stale findings carry a revalidation flag.
When active decisions in the retrieved set give competing numeric or boolean
values for the same named setting in one scope, `conflicts_with` points to
the other event IDs. Confirm the current value and explicitly supersede the
outdated event. This heuristic does not resolve arbitrary prose. Use
`trace evidence` to open the original evidence.

Agents can record a finding with `record_event` by supplying its `type` and
`message`. The repository defaults to the configured project, and existing
`payload` objects remain supported. Agent findings can be `hypothesis` or
`observed`. Verification requires the trusted CLI or captured test evidence.

When recording a verified decision with a transcript or Git reference, add
one `--acceptance "Expected behavior"` flag per requirement that an agent
should verify. TRACE carries these checks into relevant, bounded recall.
A decision can be recalled from another file when it explicitly names a
current, indexed definition there. TRACE groups checks that call one named
function beside its source location and keeps cross-function checks with the
decision. The checks are stored as text. Use the project's tests to verify
the patch.

### Open the recursive graph in Obsidian

On Obsidian Desktop, create or choose a local vault outside the project.
Run this from your initialized project with the updated TRACE build.

```powershell
trace obsidian --vault "C:\path\to\my-vault" --graph --install-view
```

Enable **TRACE Memory Explorer** in Obsidian's Community plugins, then run
**Open TRACE Memory Explorer** from the command palette. For more space between nodes, increase **Display → Node spacing**. Switch to **Tree View** and use the **+** control
to expand a node, its label to select it, and the breadcrumbs to return
to a parent. Drag the graph background to pan. Search accepts a symbol
name or path. Use **Cross-links** to show relationships for the selected
entity, including clickable related entities and source locations.

**Open source** asks for the local repository folder on first use.
The view opens the current file in a bounded, read-only text preview.
The graph reflects the exported working-tree snapshot. Re-run
`trace obsidian --vault "C:\path\to\my-vault" --graph` and select **Refresh**
in Obsidian after the code changes. Each project keeps its own snapshot
and source-folder binding. Only use a vault where you're comfortable
storing the graph's relative paths, identifiers, and structural links.
The export contains no file contents or engineering history.

The installer uses the standard `.obsidian` configuration directory
and copies plugin assets without enabling plugins or changing existing
notes. The `--map` export still provides the linked Markdown and native
Canvas views. The plugin runs without a server or Node installation.
Use `--graph --include-history` for a private local vault to include
event IDs, lifecycle labels and source references. Select a code entity
and expand **Engineering history**. Run the displayed `trace graph --event ID`
or `trace evidence REFERENCE` from the associated project to inspect the
actual record. The export keeps transcript text, Git blobs and finding
summaries in TRACE's project store. Exported reference metadata can
remain in earlier generations after a later refresh.
To rebuild its packaged JavaScript, run `npm ci` followed by `npm run build`
in `plugins/trace-code-graph`.

IDs are scoped to the project index and survive line movement. File renames
create new path-based identities. Repeated declarations under the same owner
are distinguished by source order.

TRACE reuses parsed facts for unchanged source contents and updates graph
records transactionally. Cross-file resolution runs over the cached facts
after a change so an unedited caller can follow a moved or updated definition.
The graph follows Python package re-exports, lexically scoped imports and
same-class method calls. JavaScript and TypeScript also link constructor calls,
class-qualified static method calls and calls through a directly constructed
local receiver when TRACE can resolve its class and method.
Go, Rust, Java, C, C++ and SQL contribute declarations. Markdown adds
section headings. Additional links include unqualified local calls, Rust
module files, local quoted includes and unique SQL table references.
Coverage varies with the language and dialect. Macros are not expanded.
Unsupported files remain in the inventory. Call resolution is conservative,
especially for runtime dispatch, custom aliases and ambiguous bindings.

## Browse memory in Obsidian

From the project folder, export a snapshot to an existing local Obsidian vault.
No Obsidian plugin is required.

```text
trace obsidian --vault "C:\path\to\my-vault"
```

Open the `TRACE …` note in Obsidian. It links to tasks, recent findings and
test outcomes, session metadata, the code index, and Git history. Superseded
events are marked. Linked Git evidence shows whether the file has changed.
Evidence references can be opened on demand with `trace evidence` from the
same project. Full transcripts and source excerpts stay in TRACE.

Run the same command again to refresh the generated note. TRACE keeps an
existing note if its contents have been edited. Keep private observations
in a separate note. Choose the destination deliberately because a synced
vault can copy the exported summaries to other devices.

For a visual code map, use the same command with `--map`. Choose a file
with `--focus` or let TRACE pick the most connected source file.

```text
trace obsidian --vault "C:\path\to\my-vault" --map --focus apps/web/src/lib/media-gallery.ts
```

Open the generated `TRACE … Code Map` note. The Folder Tree Canvas links
to the repository inventory. The Relationships Canvas shows the selected
file's immediate neighbors. Source notes show definitions, incoming and
outgoing references, and any TRACE task records explicitly attached to
that path. Links show the relevant source lines. Evidence stays available
through `trace evidence` and records with no matching revision are marked
as unknown.

TRACE builds these views from its own SQLite index. It supports Python,
JavaScript, TypeScript, and Astro frontmatter and script blocks. Resolved
links cover supported static imports, local package exports, and explicit
imported calls. Dynamic targets, arbitrary TypeScript resolver plugins,
and ambiguous names may be absent. The folder inventory also includes
visible project files in unsupported languages. Dependencies, TRACE
storage, redirected paths, and common credential files are excluded.

Export into a vault outside the project. Re-run the command to refresh
after working-tree edits. TRACE moves the map entry to the newest complete
snapshot and retains earlier generated maps. A vault can contain local
file links and redacted task summaries, so choose its sharing settings
accordingly.

## Measurement

See [Phase 13 benchmarks & methodology](benchmarks/README.md) for current deterministic retrieval evaluations, local causal/economic comparisons (`ollama/qwen3:8b`), and hosted comparisons (`opencode/muse-ember-1.1-free`). See the [local search evaluation](../research/search-routing.md#project-query-fallback-evaluation) for earlier routing accuracy, inference usage, and limits.

TRACE measures token usage so you can evaluate whether memory helps your
workflow. Per-run accounting (input/output/total tokens, turns, tool
calls, memory tool calls, latency) is recorded by the benchmark runner,
and summarized descriptively:

```powershell
python -m benchmark.runner --task tasks/A_control/task_01_timeout_fix --config configs/baseline.yaml
python -m benchmark.analyze --results runs/workspaces/<exp_id>/results.jsonl --tasks-root tasks
```

Token counts come from exact provider `usage`, never estimates. TRACE
makes no claim that memory saves tokens — it gives you the numbers to
compare baseline vs. memory runs yourself.

A preregistered two-session comparison (10 synthetic tasks, one free model,
two runs) found that on tasks needing earlier-session knowledge, memory beat
no memory (83% vs 38% pooled), but **TRACE did not beat a plain AGENTS.md
notes file** (83% vs 83%, inconclusive at this sample size) and used about
twice the input tokens. A later held-out test on longer histories, cut short by
a usage limit (30 valid runs on four tasks), found notes and current TRACE tied
(8/8 and 7/7) with TRACE using about 14% fewer input tokens. The two tests disagree, so neither supports a general claim. The later six-task controlled comparison measured 0/6 without
memory or notes, 4/6 with a supplied handoff, 3/6 with audited TRACE, and
2/6 with enhanced TRACE. Enhanced TRACE surfaced the prior decision in
all six tasks. This is a small synthetic sample with one local model.
See [the comparison protocol](../research/phase5/COMPARISON.md).

In a newer matched pilot, TRACE passed 7 of 8 synthetic coding tasks and
maintained notes passed 3 of 8. The same two arms each passed 1 of 6 tasks
on functions from Rubaru, WISIT, and TRACE. On a separate Rubaru browser task,
TRACE passed 2 of 3 checks in the fresh trial and 3 of 3 on replay. Notes
passed 1 of 3 and 2 of 3. Both arms received the same retry feedback on replay.
These small, single-model trials leave broader coding effectiveness open.
See the [effectiveness protocol](../research/preview/EFFECTIVENESS.md).

Separately, the automatic retrieval path itself has bounded experimental
evidence: 9/9 valid single-fact recall trials succeeded under the tested
conditions (OpenCode 1.18.32, `opencode/big-pickle`, zero-tool clean
attribution, disposable projects). This says nothing about coding
performance and must not be read as a reliability percentage.

## Benchmark / Research

`benchmark/` is experimental research infrastructure for the question
"does memory help?": a task corpus (`tasks/`), baseline-vs-memory configs
(`configs/`), an isolated runner, and descriptive analysis. Pilot and
calibration results apply to the tested tasks and conditions. The
SWE-bench/Django corpus work in the tree is unfinished and does not affect
daily TRACE use.
