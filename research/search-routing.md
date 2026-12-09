# Explicit search routing evaluation

Compare lexical-only, semantic-only, always-hybrid and automatic routing on the
same pinned inputs. All modes protect exact code hits and explicit literal queries.
Vector modes fall back to lexical results when vectors are unavailable.

Use the Click and Axios pins in the existing code lookup holdout. The additional
fixtures cover keyword phrasing, file-scoped queries and nonexistent files.
Memory uses the synthetic paraphrases from the prior evaluation, plus scoped and
literal queries with superseded, wrong-task and sibling-file decoys. Only a
result with the correct event ID and evidence reference counts as a memory hit.
Code Recall@5 and MRR are measured on candidates before the CLI's compact
three-location response. The test queries are authored and use public code and
synthetic local findings.

Keep automatic routing when the evaluation shows:

- Every lexical exact code hit is preserved.
- Zero wrong-scope or superseded results on the supplied cases.
- An improvement of at least 10 percentage points in paraphrase Recall@5 over
  lexical in either domain, or an improvement in MRR in both domains.
- Warm p95 below 25 ms and first-search p95 below 400 ms with MiniLM on the
  test Mac. The five cold samples per arm use a new process and a warm OS
  file cache. They are descriptive, including CPU model loading.

Each warm trial runs five shuffled paired repetitions. The report includes
model calls, model disk size, logical SQLite size before and after vector
indexing, peak cold process RSS on supported hosts, and negative-query misses.
The latency budgets apply to retrieval with a current index, before CLI
formatting and any structural refresh.

```sh
TRACE_SEMANTIC_MODEL_DIR=/absolute/path/to/model-files \
python -m research.search_routing_eval --fixtures /absolute/path/to/fixtures \
  --out /absolute/path/to/routing-results.json
```

## Local results

MiniLM on an Apple M5 Mac. MRR@5 counts a missing answer as zero. Warm p95
excludes process startup and index refresh.

| Mode | Code Recall@5 | Code MRR@5 | Code p95 | Memory Recall@5 | Memory MRR@5 | Memory p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 28/30 | 0.767 | 1.30 ms | 2/16 | 0.125 | 0.68 ms |
| Semantic | 25/30 | 0.758 | 5.69 ms | 7/16 | 0.438 | 2.52 ms |
| Hybrid | 27/30 | 0.796 | 5.75 ms | 7/16 | 0.438 | 2.61 ms |
| Automatic | 27/30 | 0.796 | 5.84 ms | 7/16 | 0.438 | 2.64 ms |

Automatic routing preserved 12/12 exact code matches and found 5/12 memory
paraphrases. Lexical search found 0/12 paraphrases. Both automatic and lexical
answered 26/30 code queries within the first three locations. Automatic routing
used the model for 17 code queries and 16 memory queries, compared with 20 and
17 for always-hybrid. The current equal-weight code fusion was tested on the
same cases used to inspect the previous vector-weighted ranking.

No mode returned a wrong-file, wrong-task or superseded result on the supplied
scope cases. All four modes returned irrelevant code for both unscoped
off-topic questions. Both unknown-file code questions and both off-topic
memory questions returned no matches.

Automatic mode took 89 ms for code and 85 ms for memory at first-search p95,
measured inside a fresh process. First-search peak RSS was about 125 MiB for
code and 120 MiB for memory, versus 32 MiB for lexical in both cases. The
model files occupy 22.4 MiB. Vectors added 2.8 MiB to the Click database,
3.8 MiB to Axios, and 60 KiB to the synthetic memory database.

Automatic routing meets the stated gates on this set. These cases measure
retrieval on two public repositories and synthetic findings. Signed-in agent
behavior and larger repositories need separate evaluation.

## Project query fallback evaluation

The memory-only comparison runs five shuffled repetitions against the same
SQLite database and MiniLM model. It compares pre-fallback automatic routing
with the ordered lexical, configured variants, and MiniLM path. The cases
include four explicitly configured aliases, two direct searches, twelve
unlisted paraphrases, and five unrelated questions. The unrelated cases
include a prior message that repeats one of the questions without answering
it. A correct hit requires the expected event ID and linked evidence.

```sh
TRACE_SEMANTIC_MODEL_DIR=/absolute/path/to/model-files \
python -m research.memory_fallback_eval \
  --baseline-context /absolute/path/to/pre-fallback/session_context.py \
  --out /absolute/path/to/fallback-results.json
```

| Apple M5 with local MiniLM | Previous auto | Query fallback |
| --- | ---: | ---: |
| Correct memory in the top five | 8/18 | 12/18 |
| Configured aliases found | 0/4 | 4/4 |
| Unlisted paraphrases found | 6/12 | 6/12 |
| Off-topic questions returning a result | 2/5 | 1/5 |
| Queries that invoked MiniLM | 23/23 | 18/23 |
| Warm retrieval p95 | 3.07 ms | 3.18 ms |

Neither version returned any of the supplied wrong-file, wrong-task or
superseded decoys. All additional hits came from explicitly configured
aliases. The alias results measure a project's ability to teach TRACE
specific vocabulary. They do not estimate improvement on unseen paraphrases.

In a fresh process, a configured alias used 32 MiB peak RSS, down from 121
MiB with the old routing. An unlisted query that still needed MiniLM used
about 120 MiB in both versions. These are individual cold samples. A
long-running MCP process can retain the model after a miss.
