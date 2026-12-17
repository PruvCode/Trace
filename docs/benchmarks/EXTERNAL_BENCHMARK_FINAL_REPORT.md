# TRACE Memory — External Benchmark Validation Report

- **Repository**: https://github.com/PruvCode/Trace
- **Evaluated Commit SHA**: `2e6f0ca765734b2785746f952a705b16f1d513b6`
- **PyPI Package**: `trace-recall==0.1.2` (`uvx --from trace-recall trace bootstrap`)
- **Classification Standard**: Only externally established datasets executed on the frozen candidate (`CURRENT MAIN VERIFIED` / `CURRENT RELEASE VERIFIED`) appear as headline results; historical runs, opt-in experimental modes (`TRACE_ORDERED_HISTORY=1`), development-exposed probes, and unexecuted suites are strictly separated.

## Verified External Suites Summary
- **Agent Retrieval Bench (427 Samples)** [CURRENT MAIN VERIFIED]: 120/345 (34.8%) (427 tasks (345 positive across 4 tracks + 50 organic no-gold + 32 wrong-repo counterfactual))
- **RepoQA (Retrieval Adaptation: Python & Go)** [CURRENT MAIN VERIFIED]: Py 69/100 · Go 64/100 (Hit@3) (200 needle queries (100 Python + 100 Go across 20 repositories))
- **LongMemEval-S (Retrieval Adaptation)** [CURRENT MAIN VERIFIED]: 403/419 (96.18%) Recall-any@5 (419 eligible scored questions (30 _abs abstention + 51 assistant-only-target questions excluded explicitly))
- **MemoryAgentBench (Conflict Resolution & QA, Default Mode)** [CURRENT MAIN VERIFIED]: 31/50 (62.0%) Primary (Primary 50 (25 SH + 25 MH) + Extended 100 + EventQA 25 + DetectiveQA 14 (matched qwen3:8b Q4_K_M))
- **Matched Reference-Context & Memory Payload Efficiency** [CURRENT MAIN VERIFIED]: -88.6% MAB payload vs BM25 (MemoryAgentBench Primary 50 (matched BM25 comparison; ContextBench 26/100 partial archived separately))

## Non-Current, Experimental & Unexecuted Disclosures
- **ContextBench Stage A (Retrieval Adaptation, Partial 26/100)** [INCOMPLETE]: 46.5% delivered recall (partial 26/100) — Classified INCOMPLETE because 26/100 Stage A tasks completed before battery depletion prevented finishing remaining large-repo worktree refreshes; strictly excluded from headline current external totals.
- **ContextBench Stage A Historical Snapshot (7a21708 / 100 Tasks)** [HISTORICAL]: 34.56% delivered recall vs BM25 24.94% (581.0 ref tok) — Historical commit (18 commits behind pre-remediation main 07e729f); archived for transparency alongside partial current INCOMPLETE verification.
- **ContextBench Frozen Held-Out Generalization Cohort (50 Tasks)** [NOT EXECUTED]: NOT EXECUTED — Deferred due to battery exhaustion; frozen manifest preserved for subsequent full execution.
- **MemoryAgentBench Experimental Ordered Mode (TRACE_ORDERED_HISTORY=1)** [EXPERIMENTAL]: 38/50 Primary · 66/100 Extended — Opt-in experimental behavior ONLY; not default TRACE production performance.
- **SWE-bench / SWE-bench Verified (End-to-End Patch Evaluation)** [NOT EXECUTED]: NOT EXECUTED — No SWE-bench task-resolution claim is made.
- **LoCoMo** [NOT EXECUTED]: NOT EXECUTED — No LoCoMo score claimed.
- **Independent 28Q Historical-Memory Scenarios** [DEVELOPMENT-EXPOSED]: 24/28 (was 20/28) — Internally authored development-exposed fixture; excluded from external benchmark headlines.
- **Dec 12 Internal 86-Query & 16-Run OpenCode Study (0.1.1 / 56a1905b)** [HISTORICAL]: 75/86 queries · 4/4 tasks (HISTORICAL) — Historical internal snapshot (`56a1905b`); not current production release or external certification.
