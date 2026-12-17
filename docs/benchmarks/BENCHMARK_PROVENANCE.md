# Benchmark Provenance & Artifact Recovery

Every benchmark dataset, pinned revision, evaluator script, and hardware/software configuration recovered and reverified on `MacBook Air (Apple M5, 16.0 GB, macOS 26.6)`.

- **LongMemEval-S**: `longmemeval_s_cleaned.json` (500 loaded; 419 scored; 30 `_abs` + 51 assistant-only-target questions excluded explicitly).
- **Agent Retrieval Bench**: v2 427-sample snapshot release (345 positive across 4 tracks + 50 organic no-gold + 32 wrong-repo counterfactual).
- **RepoQA**: `repoqa-2024-06-23.json.gz` (100 Python + 100 Go needle queries; retrieval Hit@k adaptation).
- **ContextBench**: Revision `1436c28a` / dataset `c2855792` (100 Stage A tasks across 27 repos + frozen disjoint 50-task Held-Out cohort across 21 repos).
- **MemoryAgentBench**: `ai-hyz/MemoryAgentBench` (`5380260` / `7ea0669`) with matched local `ollama/qwen3:8b` (`500a1f067a9f`, Q4_K_M, `think: false`, temp `0.0`, `num_ctx: 16384`).
