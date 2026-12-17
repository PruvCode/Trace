# Reproducibility Guide

- **Repository**: https://github.com/PruvCode/Trace (`2e6f0ca765734b2785746f952a705b16f1d513b6`)
- **Environment**: Python `3.12.14`, SQLite `3.53.1` (`FTS5=True`), macOS `26.6` (`arm64` Apple M5, 16.0 GB unified RAM).
- **Deterministic Retrieval Commands**:
  - `python research/audit/longmemeval.py --vectors ~/.cache/longmemeval_s_cleaned.json out/lme.jsonl`
  - `python run_stage_d_batch1.py <TRACE_ROOT> <OUT_DIR>`
  - `python run_contextbench_sharded.py <TRACE_ROOT> out/cb.jsonl out/cb_sum.json <DB_CACHE> stage_a <WORKTREES> 3`
- **Local QA Inference (`ollama/qwen3:8b`)**: `think: false` (top-level JSON), `temperature: 0.0`, `num_ctx: 16384`, `seed: 42`, sequential concurrency `1`.
