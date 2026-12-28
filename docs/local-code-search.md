# Local code lookup and semantic search

The examples write `trace` for short. Setup does not add it to your `PATH`, and macOS has
its own `/usr/bin/trace`, which is a different tool. Type `uvx --from trace-recall trace`
instead, or use the full path that setup prints.

`trace lookup --symbol refresh_token` returns an excerpt, source location, and resolved
calls for a known symbol. Repeat `--symbol` up to four times to look up several
definitions at once. Use `path::name` or a returned graph ID to resolve duplicate
names. Caller entries contain the calling symbol, path and call line. Callee entries
contain the target symbol, its definition path and line, and the call line.
`decisions` lists the IDs of active unassigned project decisions recorded against that
symbol, and `decision_text` gives a short, redacted version of each in the same order.
Open the full decision with `trace graph --event ID`.

`trace lookup "describe the code here"` returns a short list of locations, with an
excerpt and relationships for the first result. Its `also` list names further
candidates that were not shown. These commands are available to
MCP clients through `lookup_code`, with either `symbols` or `query`.
Run `trace lookup-index .` for stemmed keyword search over code excerpts. It
needs no model or extra dependencies. Rerun it after source changes to include
new and changed excerpts. The default discovery scope is production code.
Use `--scope tests` or `--scope all` to include tests in discovery.

File queries such as `trace lookup src/main.ts` show a short inventory.
To select a specific declaration, use `trace lookup --symbol src/main.ts::run`.
For impact, use `trace graph --impact src/main.ts::run`. Inspect circular
imports with `trace graph --cycles`.

## Finding where to make a change

```sh
trace lookup --symbol calculate
trace lookup calculate --edit "Fix the caller that renders the preview"
trace lookup --edit "Increase session lifetime"
```

A single definition can include a `related` section with a caller and a
dependency. Each includes its definition and the source line where the
relationship occurs. For example, when an import renames a function, the
call site shows the alias that appears in the file. TRACE follows resolved
graph edges and checks the file contents against the index before quoting
them. Missing links can mean a dynamic call could not be resolved.
When a dependency has another definition with the same name, the
`same_name_not_called_here` list shows up to two alternatives. TRACE found
no resolved call from this function to those definitions. Check the import
and the call site before choosing which implementation to change.

Use `--edit` to describe the intended change, or pass `edit_task` to MCP
`lookup_code`. This only suggests files. You can provide the task alone, a
query plus a task, or exact symbols plus a task. For questions in everyday
language, run `trace lookup-index .` after changing source files.

TRACE compares the matching definitions with nearby callers and dependencies.
Files and identifiers named in the task can also connect two sides of a
contract. Results show up to four files, one example per file, and reasons
for each choice. The first result reports `suggested` or `ambiguous` for a tie.
A missing match returns `not_found`. The ranking is a heuristic. Verify the
proposed location before editing, especially when several files share a policy.

For a change like “Update packing and unpacking. Leave inventory alone”,
`review_together` can suggest both sides of the exchange even when the
functions never call one another. TRACE ranks files mentioned only for
preservation last. If those are the only matches it returns `not_found`.
For Python dictionary formats the local keyword index can identify a
possible reader of a literal key written in another file, including
`record.get("field")`. TRACE checks both excerpts and labels this as a
possible contract. Shared names alone do not prove a runtime connection.
Run `trace lookup-index .` first and check the proposed files before editing.

Use `--file` to restrict the whole edit lookup. Use `--symbol path::name`
to choose a starting definition while allowing callers in other files.
The default edit scope excludes tests. Use `--scope all` to include them.
The response has a 4,200-character limit and can omit additional connections.

## Search modes

See the [retrieval architecture](architecture/retrieval.md) for the
end-to-end flow.

Explicit CLI and MCP searches route automatically. A known symbol resolves
against the code graph. Short keyword searches start with SQLite. Meaningful
code questions and keyword misses can also use local vectors when the model
and vector index are available. On weak matches, prompt recall can also use opt-in transcript vectors.

```sh
trace lookup refresh_token
trace lookup "where in src/auth.py do we renew a session?"
trace lookup --exact --file src/auth.py refresh_token
trace lookup --lexical "token refresh failure"
trace context --file src/auth.py "why did we cap retries?"
```

Use `--lexical` for keyword ranking, `--exact` for exact code lookup or
literal memory search, and `--semantic` to request both keyword and vector
ranking. `--mode semantic` shows vector-ranked discovery with lexical fallback
when vectors yield no match. Code lookup checks exact symbols first in every
mode. The equivalent MCP `mode` values are `auto`,
`exact`, `lexical`, `hybrid`, and `semantic`. Existing callers can still pass
`semantic: true` for hybrid or `semantic: false` for lexical lookup.

A repository-relative source path in a question or an explicit `--file` option
constrains both search channels. File-scoped memory searches return findings
 linked to that file. To scope a quoted phrase or Boolean query, supply
`--file`. Findings linked to changed or missing files carry a freshness warning.

For indexed questions, TRACE also checks the words in declaration names.
For example, `initialise configuration` can locate `init_config`. Related
words count once, so repeating synonyms cannot supply multiple pieces of
evidence. This route uses SQLite, respects file and test filters and needs no
new model. It also works alongside optional automatic and hybrid search.
Exact symbols, explicit literal queries and vector-only ranking skip this route.

For short questions, TRACE also looks for pairs of ideas in a single
indexed excerpt. For example, “Where are we saving configuration?” can
find a call to `persist_config` inside a helper named `flush`. The words
“save” and “persist” count as one idea. The second idea is “configuration”.
This check uses the existing local keyword index. For detailed descriptions
of 32 words or more, automatic search can try local vectors first. When
the model or index is unavailable, it falls back to keyword search.

Search also indexes up to 480 characters of nearby `//` or `/* ... */` comments
directly above non-Python functions and methods. Comments go through the same
redaction as code. Results still show the declaration's original lines.
After upgrading, run `trace lookup-index .` for keyword search or
`trace semantic-index .` to update both indexes. TRACE checks the indexed
text before reusing vectors from an older index.

Hybrid ranking normally keeps the combined winner and the best match from
each search method in the first three results. When keyword search has just
one match and vector search finds other candidates but misses that match,
TRACE lists the vector results first.

In short questions, a capitalized product name in the middle of a sentence
can require evidence in the selected files. Some multiword
requests also need two concepts in a declaration or two matching words in a
single indexed excerpt. These checks reduce unrelated answers but can miss
paraphrases. Try a shorter question or use an exact symbol when available.

Retrieval confidence is calibrated separately from candidate similarity using
`SUPPORTED`, `PARTIALLY_SUPPORTED`, `RELATED_CANDIDATE`, `CONFLICTING_EVIDENCE`,
`AMBIGUOUS`, and `INSUFFICIENT_EVIDENCE` outcomes (`memory/retrieval_confidence.py`).
Queries naming symbols absent from the current workspace or lacking verified
witness edges are capped below `SUPPORTED`, and stack traces are parsed directly
to anchor failing paths (`memory/stacktrace.py`). Use `--brief` (with `--budget`)
on `trace lookup` to synthesize a compact engineering brief when needed.

New agent findings linked to a working file can use a saved content hash.
When a unique symbol is known, edits to unrelated functions can leave that
finding current. Reindexing can identify a move to a single identical file.
Older records without snapshots are stale if their file is newer or gone, and unknown otherwise. See
[Is a memory still current?](reference.md#is-a-memory-still-current).

## Memory query fallback

For automatic `trace context` and MCP `search_context`, TRACE tries the
original keyword query, project-specific variants, then optional MiniLM for
an unresolved query. A match on only some query terms leaves the fallback
eligible. When asking a question, a prior question alone also leaves the
fallback eligible. An exact identifier such as
`max_age` can establish a lexical match even in a longer question.

Create `.trace/memory-fallback.toml` to teach the project its vocabulary.

```toml
[variants]
"when do workers give up" = ["retry ceiling", "maximum attempts"]
"how do we resume an export" = ["persist pagination cursor", "export checkpoint"]
```

Use up to 64 query keys and five keyword variants per key. Keys ignore case,
spacing and trailing sentence punctuation. You can include a path in the
configured question or use a general question and scope it with `--file`.
The original file and memory scope apply to every attempt.
Variants run in order, with every keyword required for a match. Explicit
search mode overrides and literal queries bypass the automatic fallback.

On an exhausted search, the CLI shows `No relevant memory found`. MCP returns
the message and a structured `no_relevant_memory` status with empty results,
so the agent can report that it has no TRACE evidence. MiniLM loads only
when needed by an automatic memory query. The MCP process can reuse the
loaded model on later misses.

## Packaged word vectors

`python -m pip install 'trace-recall[static]'` adds word vectors that ship inside the
`wordllama` wheel. There is nothing to download or configure afterwards, and nothing
leaves the machine. Recall can then match a question to a past conversation that uses
different words, and the lookup index includes vectors.

Recall compares the newest 4,000 messages by meaning. Older ones are still found by
their words. If `TRACE_SEMANTIC_MODEL_DIR` is set, MiniLM is used instead. It matches
rewording better but needs a download, an index and more time per prompt.

`wordllama` 0.4 has no prebuilt wheel for ARM Linux, musl Linux, macOS 13 on Apple
silicon or Python 3.14. `trace bootstrap` adds this extra where a wheel exists and
otherwise keeps keyword recall.

## Optional semantic search

The simplest way is `trace bootstrap --minilm`. It installs a separate runtime, downloads
the pinned model once (22 MB) into `~/.trace-memory/models`, and checks its hash. Hooks,
the CLI and MCP in that runtime use it without environment variables. Each finished reply
starts a short background run that embeds new conversation messages, so prompts never wait
for it. Project setup leaves code vectors to `trace semantic-index`.

To manage the files yourself, use a dedicated virtual environment for the CLI and its `semantic` extra. Prepare the two files from
the [pinned MiniLM revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41).
Place `tokenizer.json` and `onnx/model_quint8_avx2.onnx` together in one local directory.
Keep the model files inside the configured directory, including when copying
from a download cache. TRACE loads a private copy after checking both file
hashes, and uses ONNX Runtime's CPU provider. The runtime has
no model downloader or hosted inference path.

```sh
python -m pip install 'trace-recall[semantic]'
export TRACE_SEMANTIC_MODEL_DIR=/absolute/path/to/model-files
trace semantic-index .
trace lookup "where do we stop retrying?"
trace context "why did we stop rerunning failed requests?"
```

For higher-quality code ranking on the comparison set, optionally set
`TRACE_CODE_MODEL_DIR` to the directory containing `tokenizer.json` and
`onnx/model.onnx` from the
[pinned CodeRankEmbed ONNX revision](https://huggingface.co/jamie8johnson/CodeRankEmbed-onnx/tree/151669b173750250e611e1be00c812f112ea6020).
CodeRankEmbed uses more disk space and runs solely on CPU in TRACE.
Rerun `trace semantic-index .` after changing the configured model.
Finding recall continues to use MiniLM.

Use `trace semantic-index . --background` to start a local worker. Read
its reported log in `.agent-memory` to confirm completion or see errors.
The default inference thread count is four. Set `TRACE_EMBED_THREADS`
to an integer from 1 through 8 to adjust it. SQLite 3.43 and later can
reuse unchanged keyword rows on indexes built with contentless deletion.
Older indexes still rebuild their keyword rows.

For MCP set `TRACE_SEMANTIC_MODEL_DIR` in the server process environment.
The model is loaded on the first query that needs it in each process. A missing
model or index leaves lexical lookup available.

Both indexes live in the project SQLite database, and semantic indexing also
refreshes the code keyword index. The vector index
indexes up to 10,000 code definitions and 10,000 recent unassigned findings.
Task-bound findings stay outside the semantic index. Transcript indexing
is opt-in. Run `trace semantic-index . --transcripts` to include up to
10,000 recent unassigned conversational turns. Only complete, redacted
user and assistant turns qualify. Tool output, subagents and synthetic
recall blocks are excluded. This is a local derived index in SQLite.
Run the same command after capture to include new turns. Rebuilding
without the flag removes transcript vectors and leaves the messages intact.

With that index and the MiniLM directory configured, automatic context
search and prompt recall can use transcript vectors on weak keyword
matches. Literal searches, scoped file lookups and bound-task searches
do not expand into this index. Results retain the original session and
message IDs in explicit search. With no vectors or model, partial keyword
hits remain available. Explicit `--mode lexical` never needs a model.
Superseded, deleted, and newly task-bound findings are filtered at query time.
Code vectors and keyword postings for changed files are ignored until refreshed. Run
`trace semantic-index .` (include `--transcripts` to retain conversation vectors) after edits and new findings. It reuses unchanged
vectors. Model files stay separate from project backups. A model-connected
agent can still forward excerpts and recalled records to its configured provider.

The local benchmark in
[`research/scubiee_comparison`](../research/scubiee_comparison) measures shared
code location against Scubiee and compares TRACE's lexical and semantic routes.
The [routing evaluation](../research/search-routing.md) compares the explicit
retrieval modes on pinned code and memory cases.
