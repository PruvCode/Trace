# TRACE and Scubiee local comparison

The development set contains 44 code location cases on itsdangerous and Ky.
The separate holdout contains 24 cases on Click and Axios. The manifests fix
the Git commits, target source lines and queries. The development cases informed
ranking changes. The holdout was written after the ranking revisions and before
scoring either tool on that set.

An exact lookup passes when the requested declaration appears in the results.
A discovery query passes when any of the first three locations covers the
expected source line. The raw result file keeps ranks, locations, responses,
and tool latency for every arm, including misses. The grader checks Git
revisions and tracked fixture source before running.

Arms are native grep, TRACE's existing exact and symbol APIs, compact lookup
with only symbol metadata, compact lookup with a stemmed code keyword index,
compact lookup with the keyword index and vectors, and Scubiee's production
`map find` or `map focus` handler. Both products use comparable response caps,
and Scubiee runs against its own local engine. The TRACE timings measure
in-process retrieval on an already indexed project, while the Scubiee timings
include localhost tool requests. This is a retrieval comparison with no coding
agent, model-provider requests, or measured agent token consumption.

Prepare two copies of each pinned repository, one for each product. Set up
Scubiee at commit `808610f0e33d0c2a0ff898b4c05727f16fa979ba` in an isolated
virtual environment and home directory, with its model files already present.
Use the same Python major and minor version in both environments.
Run its engine on `127.0.0.1:18765`, and enroll and index its fixture copies.
Install TRACE's optional local models as described in the
[code search guide](../../docs/local-code-search.md). The runner enables Hugging
Face offline mode for its Scubiee worker. Start the isolated Scubiee engine in
offline mode as well.

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
python -m research.scubiee_comparison.run \
  --fixtures /path/to/trace-fixtures \
  --scubiee-fixtures /path/to/scubiee-fixtures \
  --scubiee-venv /path/to/scubiee-venv \
  --scubiee-home /path/to/scubiee-home \
  --out /path/to/results.json
```

Pass `--manifest research/scubiee_comparison/holdout.json` for the holdout trial.
Run `python -m research.scubiee_comparison.memory_eval` for the separate
12-question TRACE memory comparison. That comparison grades the event ID and
evidence reference and checks two unrelated queries and scope isolation.

## Local Mac results

| Arm | Development, 44 cases | Holdout, 24 cases | Total |
|---|---:|---:|---:|
| Native grep | 26 | 12 | 38 |
| Prior TRACE APIs | 24 | 12 | 36 |
| Compact TRACE, symbol metadata | 27 | 14 | 41 |
| Compact TRACE, indexed keywords | 40 | 20 | 60 |
| Compact TRACE, indexed keywords and CodeRankEmbed | 40 | 21 | 61 |
| Scubiee | 35 | 16 | 51 |

Hybrid TRACE and Scubiee both passed all 36 exact lookups. On discovery, hybrid
TRACE passed 25 of 32 and Scubiee passed 15 of 32. Eleven cases passed only with
TRACE and one passed only with Scubiee. That case asked where Axios turns nested
values into multipart upload fields.

The indexed keyword arm had 49 first-result hits across 68 cases. Adding
CodeRankEmbed raised that to 53. In a separate MiniLM run, the vector arm passed
40 development cases and 19 holdout cases, with 52 first-result hits combined.
The keyword index earns default use when present. CodeRankEmbed is optional
because it adds substantial model and indexing cost for a small aggregate gain.

On the synthetic memory corpus, lexical recall surfaced zero of twelve
paraphrased decisions within the first three results. MiniLM surfaced six,
each first and with the original event's evidence reference. Neither arm
returned a match for either unrelated query or surfaced a scoped or superseded
decoy. These small local checks measure retrieval under the specified prompts.
