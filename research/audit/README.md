# Local retrieval audit

Run from the TRACE checkout with the development dependencies. All paths
below are examples. The two JSON inputs describe expected locations, without
source files. Keep a separate directory with one checkout per project.

```sh
python -m research.audit.expand snapshots first.json
python -m research.audit.expand snapshots second.json --second
python -m research.audit.replay first.json snapshots result.json
python -m research.audit.replay second.json snapshots auto.json --vectors
python -m research.audit.stress > stress.json
python -m research.audit.controls plan.json
```

Build the snapshot directory using the exact revisions and cone-mode Git
sparse checkouts in [snapshots.json](snapshots.json). Include Git's default
root files. Keep the directory free of other projects. The generator uses
Python's AST or source patterns to sample declarations, and adds hand-written
questions and absent features. The second set uses different declaration
positions and questions on the same checkouts. Labels can be ambiguous.
Freeze both input files before running a comparison.

Each replay copies projects to a disposable directory. Use trusted local
fixtures. Never use a personal workspace containing credentials or private
history. A row in `code` needs repo, query, kind (exact or discover), file and
line. Optional negative rows need repo and query. Impact rows need repo,
target and expected paths. Run the default lexical pass first. The vector pass
uses automatic routing and requires the [local model setup](../../docs/local-code-search.md).
To test older checkouts, invoke this script by absolute path and set PYTHONPATH
to the checkout being tested. Pass `--allow-unindexed` only when counting an
unsupported language as misses. Verify index counts in the result.

Scoring counts each repository and whitespace-normalized query once. A location
must include the labeled line in the expected file. MRR@3 averages the reciprocal
of the first correct rank with zero for a miss. Impact checks require all expected
paths and do not penalize extra paths. Stress checks are scripted edits across
20 generated Python packages. The controls command runs the repository's
trusted local graders on untouched fixtures. It records expected failures
and schedules four configurations in a deterministic order for three repetitions.
It never launches a model. Keep prompts, evidence, runtime budgets, model and
tool permissions equal across configurations. Remove visible tests from the
agent workspace and grade on an isolated copy. Report failed exits separately
from failing patches. Planned rows cannot count as completed runs.

## Held-out natural-language questions

Ask a reviewer to write questions before seeing the retrieval results.
Freeze the expected source file and line for each question. Use the same
JSON structure as the other inputs, with only `discover` rows in `code`.
Include absent features in `negative`. Keep the corpus outside the projects
being indexed. Supply earlier question sets when replaying it.

```sh
python -m research.audit.replay unseen.json snapshots unseen-results.json \
  --held-out-from first.json --held-out-from second.json
```

This rejects repeats after case, punctuation and whitespace normalization,
exact selectors, and negative rows for repositories outside the evaluation.
The output includes a SHA-256 digest of the held-out corpus. Use the same
digest when comparing lexical and automatic search. The check cannot
establish authorship or detect every reworded question. Keep developer-written
regression checks separate from independent evaluation results.

## Proposed score out of ten

Each metric is a fraction in [0, 1]. The weights below are points. This is an
explicit proposal for subsequent trials. Historical manual scores cannot be
reproduced from the five category weights alone.

| Category | Points |
| --- | --- |
| Execution | 1.5 passing patches, 1 passing with exit zero, 1 fraction of checks passed |
| Retrieval | 1 top one, 1 top three, 0.5 correct rejections |
| Graph | 1 complete impact targets, 0.5 cycles |
| Memory | 0.75 evidence-backed hits, 0.5 freshness checks, 0.25 isolation |
| Operations | 0.5 language probes, 0.5 performance targets met |

Use one frozen evaluation protocol and keep all failed runs. If any input is
absent, `rating` returns no score. Do not substitute synthetic edits for coding
runs or combine a previous build's agent score with new retrieval results.

## Local live agent comparison on Apple silicon

Use a dedicated audit environment with `mlx-lm==0.32.2` and a local copy of
`mlx-community/Qwen2.5-Coder-3B-Instruct-4bit` at revision
`3dd939c621c08e5753d5b89f35a2642cd83b98ca`. The worker checks the weights
against a pinned SHA-256 hash. By default it runs in isolated mode
with the runner’s Python. To keep MLX in a separate environment, add
`--worker-python /absolute/path/to/mlx-env/bin/python`. The runner still
needs the MCP Python client and the audit setup for the three tools below.
The local runner does not use OpenCode. Run only on the trusted fixtures.

```sh
mkdir -p results
python -m research.audit.controls results/controls.json
python -m research.audit.local_agent "$BASE" results/controls.json "$MODEL_DIR" results/graded.jsonl
```

Each task gets three sampled queries from the model. Each query is shared
by the four systems. The native baseline runs a literal case-insensitive
line search. Other systems receive one MCP call each. The model sees up to
1,200 characters of results, selects one Python file from the list, reads it
and generates a replacement with up to 600 tokens. The same notes are given
to all four systems. This tests one-shot editing, including its failures
on multi-file tasks. It does not test automatic memory injection.
Each task uses fresh indexes. Separate model inputs run in a batch, so
the recorded times cannot rank agent speed. Session IDs are local trial IDs.
The script resumes at complete 12-row task boundaries, retries setup failures
before editing and records failed edits. Keep local and hosted runs separate.

### Larger local model

For the same tasks with [Qwen2.5-Coder 7B](https://huggingface.co/mlx-community/Qwen2.5-Coder-7B-Instruct-4bit/tree/019cc73c45c770444708a6dd8690c66243cc5c80),
use that revision as `MODEL_DIR` and add `--model-size 7b`. The default is
`3b`. Keep a separate output directory per model. The isolated worker verifies
the weight digest and the runner rejects a resume with a different model.

## LongMemEval-S conversation retrieval

Download [the pinned cleaned S split](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f)
separately. Set `TRACE_SEMANTIC_MODEL_DIR` to the local MiniLM folder.
The runner verifies the dataset digest and requires a new results file.

```sh
python -m research.audit.longmemeval longmemeval_s_cleaned.json native.jsonl --vectors
```

Each question gets an isolated database. Only user messages enter TRACE.
Neutral IDs hide the labels. The evaluator reports counts for the top
distinct evidence sessions after delivery. It excludes abstentions and
questions without a supporting user turn, as in the
[upstream retrieval protocol](https://github.com/xiaowu0162/LongMemEval/blob/9e0b455f4ef0e2ab8f2e582289761153549043fc/src/retrieval/run_retrieval.py).
There are 419 scored questions out of 500. Empty results count across all
500. Hook coverage uses the four delivered records as a set, since the
block is ordered by time. It exercises the prompt context builder with
synthetic sessions. The unfiltered dense diagnostic reuses the same
redacted embeddings without a delivery budget. It is a comparison within
this run. No model answers are generated or graded.

## Optional hosted agent comparison

The standalone live runner is intended for the local macOS audit setup.
It submits synthetic task prompts, past project notes and requested code
excerpts to the OpenCode provider. Run only with permission for hosted
sessions and only with trusted fixtures. Normal tests never start these runs.
Use the checkout's TRACE environment with semantic extras and a pinned
MiniLM directory in `$BASE/models/minilm`. The external audit setup provides
`graphify-venv`, `scubiee-venv`, Scubiee's CPU settings in
`.scubiee_home`, a cached FastEmbed model and the OpenCode executable.
The command below starts 264 sessions. A partial JSONL file can resume
from the recorded prefix. Keep the same code, configuration and plan.

```sh
python -m research.audit.controls controls.json
python -m research.audit.live "$BASE" controls.json graded.jsonl --workers 6
```

Each slot gets a new checkout, private home and standalone server. Agent
workspaces exclude the test directories and Git history. The benchmark asks
each agent to use its assigned search tool first. Native read, edit, glob
and grep are available to all four. The runner counts actual calls separately.
Agents cannot use shell or web tools through this configuration. The grader
copies existing Python files back into a separate clean checkout. It runs the
original evaluator with network and write restrictions. The runner records
hashes, outcomes and call metadata, excluding private reasoning and tool bodies.

`balanced.json` pairs one new exact request with one description for each of
21 targets. It includes 21 absent features. Use the same snapshot revisions
as above. Use `python -m research.audit.score_live RESULTS` on the extracted
audit evidence folder containing the matrix and the component inputs. Run
from its parent directory and keep the input files inside the results folder. The
scorer checks the trial order, duplicates, model consistency, grading evidence
and denominators before calculating a rating. A completed tool call proves
the tool responded. It does not demonstrate that the model used the answer.

## Multi-file trials

Use a fresh directory for each file budget. The default is one file. Pass
`--max-files 2` or `--max-files 3` to the local runner with the existing
22 controls, or use the two dedicated contract tasks below. The contract
tasks change a wire format and a function signature. Each requires two
coordinated updates and has an unrelated file to preserve.

```sh
mkdir -p contracts
python -m research.audit.contracts contracts/controls.json
python -m research.audit.local_agent "$BASE" contracts/controls.json "$MODEL_DIR" contracts/graded.jsonl --max-files 2
python -m research.audit.score_live contracts
```

The plan checks both untouched fixtures before scheduling 24 local trials.
All arms share the generated query per repetition, the same task description,
1,200 characters of search results, and 600 generation tokens per allowed
file. TRACE also passes that description as the tool's edit_task input.
Other tools use their existing search arguments. This compares the configured
workflows. It cannot isolate the effect of ranking alone.

For multi-file runs (`sequential-v3`), the model selects paths using search
results. It then sees the task and selected files, and rewrites one at a time.
Where imports can be resolved, the runner asks for the dependency first
and shows its updated contents when editing the caller. Duplicate or unknown
paths, empty edits, Python syntax errors and truncated responses invalidate
the whole group. The isolated grader evaluates the combined result. The
scorer counts selection, changes and passing tests separately. It rejects
mixed budgets or editing protocols and leaves the historical rating unset.
