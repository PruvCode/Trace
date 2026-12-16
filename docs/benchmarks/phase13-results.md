# Phase 13 Benchmark Results & Methodology

Results below summarize the validated Phase 13 candidate (`memory/`, `trace_memory/` production digest `7563022684936239d0584d7d32beabe7aae39c31a121b90dcce0173e16f9a337`, OpenCode `v2.4.3`, macOS arm64 Apple M5 16 GB).

Machine-readable summary: [`economic-comparison.csv`](economic-comparison.csv).

---

## 1. Deterministic Retrieval & Safety Suites

| Benchmark / Suite | Scope | Result | Notes |
| --- | --- | --- | --- |
| **Deterministic Unit & Integration Suite** | Offline `pytest` suite (excluding live `test_real_opencode_blackbox.py`) | **975 passed, 33 skipped, 0 failed** | Live OpenCode black-box tests skipped offline without `TRACE_LIVE_OPENCODE=1` |
| **Agent Retrieval Bench (ARB)** | 427 queries (345 positive, 82 no-gold incl. 32 wrong-repo counterfactuals) | **119/345** native gold-hit; **51/106** `code2test` | Zero regressions vs Remediation V2 baseline (`85ee112e`) |
| **Wrong-Repo Counterfactual Calibration** | 32 cross-repo / absent-symbol negative queries | **0/32 `SUPPORTED`**, **0/32 `PARTIALLY_SUPPORTED`** | Evidence-witness gating blocks unsupported confident claims |
| **LongMemEval-S (500 queries)** | 419 eligible single/multi-session memory queries | **403/419** Recall-any@5 (**392/419** hook@4) | Preserves Phase 11 memory recall baseline |
| **RepoQA (100 Python / 100 Go)** | Semantic/lexical needle lookup (`Hit@3`) | Python **69.0%** (`File@3=81.0%`), Go **65.0%** | Historical auto-routing baselines: 80–81% Py, 70% Go; difference under shared query-path config noted as a trade-off |

*Note on the rejected representation-only Context Compiler (`_render_compact`, digest `d32c6750`):* Although it preserved 427/427 evidence equivalence, it reduced mean serialized tokens by only **0.964%** and was excluded from production defaults.

---

## 2. Local Causal & Economic Cohort (`ollama/qwen3:8b`, 20 Scenarios × 4 Arms = 80 Runs)

**Configuration:** Ollama `v0.40.22` (`127.0.0.1`), `qwen3:8b` (Q4_K_M, `reasoning_effort=none`, `temperature=0.0`, 16,384-token context), OpenCode `v2.4.3`, adaptive delivery (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`, `R2` concise-notes profile, `TRACE_OPENCODE_TOOL_CATALOG=none`, `240s` per-session wall timeout).

| Arm | Strict Pass (All 20) | 95% Wilson CI | Decision-Dep Pass (19) | Logical Tokens / Success | Uncached Tokens / Success | Ollama Raw / Success | Tool Calls | Total Wall Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`trace_p13_auto`** | **9 / 20 (45%)** | `[0.258, 0.658]` | **8 / 19** | **112,126** | **10,176** | **114,626** | 117 | 1,472.0s |
| `notes` (maintained project notes) | 3 / 20 (15%) | `[0.052, 0.360]` | 2 / 19 | 351,738 | 32,082 | 359,707 | 123 | 1,619.9s |
| `trace_p13_mem_off` | 1 / 20 (5%) | `[0.009, 0.236]` | 0 / 19 | 1,071,683 | 94,769 | 1,094,184 | 119 | 1,474.0s |
| `native` | 1 / 20 (5%) | `[0.009, 0.236]` | 0 / 19 | 983,793 | 92,230 | 1,006,294 | 109 | 1,379.2s |

Key findings:
- **Causal proof (`trace_p13_auto` vs `trace_p13_mem_off`):** Exact two-sided McNemar test shows **8 wins, 0 losses (`p = 0.00781`)**, establishing statistically significant causal benefit from stored TRACE memory under identical host/prompt configuration. Both `native` and `trace_p13_mem_off` scored `0/19` on decision-dependent scenarios, passing only the self-contained negative control (`s18`).
- **Comparison against maintained notes:** `trace_p13_auto` passed 3× as many scenarios (`9/20` vs `3/20`; McNemar 7 wins, 1 loss, `p = 0.07031`) while reducing normalized tokens per successful scenario by **68.1% logical** (`112,126` vs `351,738`) and **68.3% uncached** (`10,176` vs `32,082`).

---

## 3. Cloud Cohort (`opencode/muse-ember-1.1-free`)

### A. Matched Short Multi-Session Cohort (`s01–s04`, 23 Valid Runs before Provider HTTP 429)

Evaluated with opt-in adaptive profile (`R1` atomic constraint packets, `TRACE_OPENCODE_TOOL_CATALOG=none`). Run `s04` on `trace_p13_mem_off` was halted by upstream free-tier rate limits (HTTP 429), leaving 3/4 scenarios on that control arm.

| Arm | Strict Pass | Logical Tokens / Success | Uncached Tokens / Success | Tool Calls | Total Wall Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`trace_p13_auto`** | **4 / 4** | **117,632** | **7,807** | 57 | 125.8s |
| `notes` | 4 / 4 | 127,402 | 8,850 | 63 | 123.1s |
| `trace_p12` | 4 / 4 | 155,212 | 11,046 | 70 | 140.8s |
| `native_resume` | 4 / 4 | 174,134 | 13,542 | 44 | 136.4s |
| `native` | 2 / 4 | 238,846 | 15,804 | 54 | 147.3s |
| `trace_p13_mem_off` | 1 / 3 | 478,682 | 34,366 | 59 | 121.9s |

On `s02` (a non-inferable counterfactual where Phase 12 consumed `379,687` logical tokens across 6 forensic turns inspecting `.agent-memory/` due to an ambiguous synthetic footer), Phase 13 defect fix `D-P13-01` (`BRIEF_FOOTER` in `memory/synthetic.py`) reduced usage to **118,253 logical tokens** (`-68.9%`) and **PASS**. Overall on `s01–s04`, `trace_p13_auto` lowered normalized tokens by **7.7% logical / 11.8% uncached** vs `notes`, **24.2% / 29.3%** vs `trace_p12`, and **32.4% / 42.3%** vs `native_resume`.

### B. 5-Session Long-Horizon Scenario (`long_horizon_5s`, 5/5 Arms Complete)

| Arm | Strict Pass | Logical Total | Uncached Total | MCP Calls | Tool Calls | Wall Time |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **`mode2_p13_r1_nomcp`** | **PASS** | **408,607** | **38,259** | 0 | 46 | 135.6s |
| `notes` | PASS | 421,423 | 38,507 | 0 | 48 | 135.4s |
| `mode1_v4_full_mcp` | PASS | 649,839 | 80,663 | 15 | 62 | 216.0s |
| `mode2_p12_r2_nomcp` | PASS | 726,628 | 71,028 | 0 | 55 | 198.4s |
| `native` | FAIL | 923,705 | 89,069 | 0 | 59 | 360.1s |

---

## 4. Known Limitations & Non-Claims

1. **Scenario structure:** The 20-scenario benchmark contains paired counterfactual tasks (`s01/s02`, `s03/s04`, `s05/s06`, `s07/s08`) sharing scenario templates; per-scenario independence assumptions should be interpreted cautiously.
2. **Small-model execution ceiling:** Even with TRACE active, quantized `qwen3:8b` failed `11/20` scenarios (overwriting preserved code or partial implementations under a `240s` budget). TRACE improves historical requirement delivery but does not compensate for base-model coding limits.
3. **Cloud sample size:** Upstream free-tier rate limits (`HTTP 429`) capped the cloud cohort at 4 matched short counterfactuals plus 1 five-session scenario. A larger independent cloud cohort is needed before claiming statistical superiority or guaranteed `>=20%` token savings over well-maintained notes on frontier models.
4. **Conservatively gated rollout:** Adaptive delivery (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`) and `none`/`minimal` OpenCode tool catalogs are opt-in in this integration; default behavior remains `legacy` and `core`.
