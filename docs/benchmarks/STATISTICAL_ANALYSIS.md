# Statistical Analysis

Evaluated commit: `2e6f0ca765734b2785746f952a705b16f1d513b6` · Generated: `2026-12-17T17:56:18.790357+00:00`

## Methodology
- **Proportions**: Two-sided 95% Wilson score intervals for independent question denominators (LongMemEval-S, MemoryAgentBench splits).
- **Clustered Resampling**: 2,000-iteration cluster bootstrap 95% confidence intervals resampling whole repositories (ContextBench: 27 Stage A repos / 21 Held-Out repos; ARB: per-repo clustering; RepoQA: 10 Python repos / 10 Go repos) or benchmark source datasets (MemoryAgentBench).
- **Paired Comparisons**: Exact paired unit-level deltas over identical frozen task manifests before vs. after remediation (`07e729f` -> `2e6f0ca76573`).

## Summary Table
| Suite | Classification | Result | 95% CI / Paired Delta | Token Accounting |
| --- | --- | --- | --- | --- |
| Agent Retrieval Bench (427 Samples) | CURRENT MAIN VERIFIED | 120/345 (34.8%) | [22.9%, 42.9%] (repo-clustered bootstrap) | 891.5 mean delivered MiniLM reference tokens per positive query |
| RepoQA (Retrieval Adaptation: Python & Go) | CURRENT MAIN VERIFIED | Py 69/100 · Go 64/100 (Hit@3) | Py [53.0%, 84.0%] · Go [54.0%, 74.0%] (repo-clustered) | Bounded discovery cards; lookup_512 strictly <= 512 ref tokens |
| ContextBench Stage A (Retrieval Adaptation, Partial 26/100) | INCOMPLETE | 46.5% delivered recall (partial 26/100) | [20.3%, 58.2%] (paired delta on 23 matched 07e729f tasks: +18.7 pp [+0.0, +31.3]) | 1074.0 mean ref tokens (default); 0/26 overflows at 256/512/1024/2048/4096 budgets |
| ContextBench Stage A Historical Snapshot (7a21708 / 100 Tasks) | HISTORICAL | 34.56% delivered recall vs BM25 24.94% (581.0 ref tok) | N/A | TRACE Production 581.0 mean ref tok (-42.3% vs BM25 1006.3 ref tok); had 95/100 @256 and 56/100 @512 budget overflows prior to Stage C remediation. |
| ContextBench Frozen Held-Out Generalization Cohort (50 Tasks) | NOT EXECUTED | NOT EXECUTED | N/A | N/A |
| LongMemEval-S (Retrieval Adaptation) | CURRENT MAIN VERIFIED | 403/419 (96.18%) Recall-any@5 | [93.9%, 97.6%] (Wilson 95%) | Deterministic local retrieval (no generative LLM tokens) |
| MemoryAgentBench (Conflict Resolution & QA, Default Mode) | CURRENT MAIN VERIFIED | 31/50 (62.0%) Primary | Wilson [48.2%, 74.1%] · Source-clustered [44.0%, 80.0%] | TRACE Primary memory payload: 5,711 ref tok (vs BM25 50,234); Ollama prompt_eval=9,662 |
| Matched Reference-Context & Memory Payload Efficiency | CURRENT MAIN VERIFIED | -88.6% MAB payload vs BM25 | N/A | MAB Primary payload: 5,711 vs BM25 50,234 ref tokens. |
| MemoryAgentBench Experimental Ordered Mode (TRACE_ORDERED_HISTORY=1) | EXPERIMENTAL | 38/50 Primary · 66/100 Extended | N/A | N/A |
| SWE-bench / SWE-bench Verified (End-to-End Patch Evaluation) | NOT EXECUTED | NOT EXECUTED | N/A | N/A |
| LoCoMo | NOT EXECUTED | NOT EXECUTED | N/A | N/A |
| Independent 28Q Historical-Memory Scenarios | DEVELOPMENT-EXPOSED | 24/28 (was 20/28) | N/A | N/A |
| Dec 12 Internal 86-Query & 16-Run OpenCode Study (0.1.1 / 56a1905b) | HISTORICAL | 75/86 queries · 4/4 tasks (HISTORICAL) | N/A | N/A |

Machine-readable source of truth: `BENCHMARK_REGISTRY.json` and `BENCHMARK_RESULTS.csv`.
