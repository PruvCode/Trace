# TRACE Benchmarks

This directory documents TRACE Memory's reproducible deterministic retrieval evaluations and multi-session coding-agent economic comparisons.

## Reports & Data

- [**Phase 13 Evaluation Report**](phase13-results.md) — Deterministic retrieval suites (`pytest`, ARB, LongMemEval-S, RepoQA), local `ollama/qwen3:8b` 20-scenario causality cohort, and cloud `opencode/muse-ember-1.1-free` counterfactual & 5-session long-horizon results.
- [**Economic Comparison Table (CSV)**](economic-comparison.csv) — Machine-readable summary across cohorts and comparison arms.

## Evaluation Principles

1. **Separated model cohorts:** Results from local quantized models (`ollama/qwen3:8b`) and hosted cloud models (`opencode/muse-ember-1.1-free`) are never pooled into a single aggregate number.
2. **Causal memory-off control:** Automatic TRACE arms (`trace_p13_auto`) are paired against an otherwise identical `trace_p13_mem_off` arm whose project memory tables (`transcript_messages`, `events`, `rules`) are cleared right before the target implementation session.
3. **Strict correctness grading:** Scenarios must pass both visible and hidden executable checks without overwriting preserved existing behavior.
4. **Separate token accounting:** Logical input tokens (including cached reads) and uncached input tokens are reported separately so prompt-prefix cache effects remain explicit.
5. **Opt-in adaptive features:** Adaptive representation rendering (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`) and reduced OpenCode tool catalogs (`TRACE_OPENCODE_TOOL_CATALOG=minimal|none`) were evaluated explicitly against `legacy` / `core` defaults and remain opt-in while cloud sample sizes are small.

## Earlier Historical Audits

Earlier Phase 5–10 baseline evaluations remain archived in [`docs/engineering-audit/FINAL_REPORT.md`](../engineering-audit/FINAL_REPORT.md) and [`docs/reference.md#measurement`](../reference.md#measurement).
