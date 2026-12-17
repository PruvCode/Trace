# TRACE Memory Benchmarks

Self-conducted evaluations on externally established datasets against frozen baselines on Apple Silicon (`trace-recall==0.1.2` + `main`-branch Stage C remediations).

## Headline Verified External Suites (`CURRENT MAIN VERIFIED`)

- **LongMemEval-S (Retrieval Adaptation, 419 scored / 500 loaded; 81 excluded)**: `403/419` (**96.18%**) Recall-any@5 (`auto`), `392/419` (**93.56%**) `hook@4`, Wilson 95% CI `[93.9%, 97.6%]` (deterministic retrieval recall, not generated QA accuracy).
- **Agent Retrieval Bench (427 Samples)**: `120/345` (**34.8%**) native gold-hit across positive tracks (`[22.9%, 42.9%]` repo-clustered 95% CI), `0/32` `SUPPORTED` and `0/32` `PARTIALLY_SUPPORTED` on wrong-repo counterfactuals (`16/32` complete native abstention).
- **RepoQA (Retrieval Adaptation: Python & Go, 200 queries)**: Python Hit@3 `69/100` (`[53.0%, 84.0%]` repo-clustered 95% CI), Go Hit@3 `64/100` (`[54.0%, 74.0%]` repo-clustered 95% CI; `Hit@k` retrieval adaptation, not generated-function Pass@1).
- **MemoryAgentBench (Default Mode, Matched `ollama/qwen3:8b`)**: Primary Conflict Resolution `31/50` (`62.0%`, Wilson `[48.2%, 74.1%]`, `5,711` memory ref tokens vs. BM25 `50,234` = `-88.6%` payload on this cohort), Extended `50/100` (`81/150` combined), EventQA `17/25`, DetectiveQA `7/14`.

## Archived, Incomplete, Experimental & Non-Executed Suites

- **ContextBench Stage A**: Partial `26/100` verified on remediated tree (`46.49%` delivered recall vs matched BM25 `28.25%` / MiniLM `31.56%`, `0/26` budget overflows across `256..4096` ref tokens); classified `INCOMPLETE` because remaining large-repo refreshes halted under host battery exhaustion. Historical `100/100` snapshot (`7a21708`) and frozen `50`-task Held-Out manifest (`NOT EXECUTED`) are documented in `BENCHMARK_REGISTRY.json`.
- **Opt-In Experimental Ordered Mode (`TRACE_ORDERED_HISTORY=1`)**: `38/50` Primary / `66/100` Extended on MemoryAgentBench (`EXPERIMENTAL`, disabled by default).
- **SWE-bench / LoCoMo**: `NOT EXECUTED`.
- **28Q Development Cohort & Dec 12 Study**: Segregated in `BENCHMARK_REGISTRY.json` as `DEVELOPMENT-EXPOSED` (`24/28`) and `HISTORICAL` (`56a1905b`).

## Canonical Machine-Readable Files & Reports

- Registry & CSV: [`BENCHMARK_REGISTRY.json`](BENCHMARK_REGISTRY.json) · [`BENCHMARK_RESULTS.csv`](BENCHMARK_RESULTS.csv)
- Reports: [`EXTERNAL_BENCHMARK_FINAL_REPORT.md`](EXTERNAL_BENCHMARK_FINAL_REPORT.md) · [`STATISTICAL_ANALYSIS.md`](STATISTICAL_ANALYSIS.md) · [`REMEDIATION_REPORT.md`](REMEDIATION_REPORT.md) · [`REGRESSION_REPORT.md`](REGRESSION_REPORT.md) · [`TOKEN_ACCOUNTING.md`](TOKEN_ACCOUNTING.md) · [`REPRODUCIBILITY.md`](REPRODUCIBILITY.md)
- Prior archives: [`phase13-results.md`](phase13-results.md) · [`../engineering-audit/FINAL_REPORT.md`](../engineering-audit/FINAL_REPORT.md) · [`../reference.md#measurement`](../reference.md#measurement)
