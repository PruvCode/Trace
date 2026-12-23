# Launch benchmark

Fresh, frozen test of TRACE 0.1.5 (wheel built from commit `3dbb1ef`). Read the results in
[`launch-readiness/BENCHMARK_REPORT.md`](../../launch-readiness/BENCHMARK_REPORT.md).

| File | What it is |
| --- | --- |
| `scenarios.json` | 3 invented projects, 102 memory questions, 18 isolation questions, 15 coding tasks, structural case rules. Do not edit: the sha256 is in the report |
| `holdout.json` | Second frozen set for testing a later fix: 2 new projects, 66 questions, 10 isolation questions. sha256 `b83a786be283e612f2c5e43c4ad2477fc8d6358f162a92d769de1093aaefc899` |
| `mini_repo/` | Small Python and TypeScript repository with caller traps |
| `memory.py` | Plays the history through the real hooks, asks each question in a new chat on its own copy, scores all memory arms |
| `structural.py` | Definitions and callers: TRACE, Graphify, grep. Truth from Python `ast` and hand labels |
| `tasks.py` | One-shot coding tasks for `qwen3:8b` in Ollama, graded by hidden checks (macOS only: uses `sandbox-exec`) |
| `common.py` | Scoring, isolated TRACE installs, BM25 and MiniLM baselines |
| `results/` | Raw rows and summaries |

A question counts as a hit when every required phrase is in the text the arm would add to the prompt. That is
retrieval, not a correct final answer. `tasks.py` measures the final result.

## The second set

`holdout.json` was written after the first results and before its author saw any fix. The author had already read the
retrieval code of `3dbb1ef`, so it is less independent than the first set. Run it with
`memory.py --scenarios holdout.json --out results/holdout-<wheel>.json`. `memory.py` stops if the `--out` file exists.
`coding_request` rows are ordinary requests that should bring up a recorded decision. They count in `all_positive`.
Run the old and the new wheel on this set, and compare those two results only. After the first run it is no longer unseen.

`results/holdout-base.json` is `3dbb1ef`, `holdout-fix1.json` is a rejected fix (`47dc60f`), and `holdout-after.json` and
`first-set-after.json` are the final build (`6f9e576`).
