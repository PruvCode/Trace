# Local retrieval audit

Run from the TRACE checkout with the development dependencies. All paths
below are examples. The two JSON inputs describe expected locations, without
source files. Keep a separate directory with one checkout per project.

```sh
python -m research.audit.expand snapshots first.json
python -m research.audit.expand snapshots second.json --second
python -m research.audit.replay first.json snapshots result.json
python -m research.audit.replay second.json snapshots auto.json --vectors
python -m research.audit.stress stress.json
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
