# Regression & Test Verification Report

- **Linter (`ruff check memory trace_memory`)**: Passed (0 errors).
- **Test Suite (`pytest tests -q -p no:cacheprovider`)**: 1,092 passed, 33 skipped, 0 failed across unit/integration tests and new regression suites (`test_semantic_fallback_sufficiency.py`, `test_lookup_routing.py`, `test_multispan_delivery.py`, `test_token_budget_strict.py`, `test_file_index_lazy_equivalence.py`, `test_phase15_temporal.py`, `test_memory_intelligence.py`).
- **External Safety & Parity Gates**:
  - Agent Retrieval Bench wrong-repo counterfactuals (32): `0/32 SUPPORTED`, `0/32 PARTIALLY_SUPPORTED`.
  - RepoQA Python Hit@3: `69/100` (baseline parity); RepoQA Go Hit@3: `64/100` (vs `65/100` baseline).
  - LongMemEval-S retrieval Recall-any@5: `403/419`.
