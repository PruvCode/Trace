# TRACE changelog

## Unreleased (main-branch Stage C & external benchmark validation)

- **Temporal & Evidence Sufficiency (`memory/transcript_evidence.py`, `memory/session_context.py`, `memory/semantic.py`)**: Enforce verified chronology, scope parity, and conflict preservation; add bounded read-only unindexed MiniLM fallback (`allow_unindexed=True`) and multi-term query-coverage gating while preserving `(0.45, 0.55)` lexical/dense fusion weights. Keep `TRACE_ORDERED_HISTORY=1` strictly opt-in experimental.
- **Conceptual Query Routing & Multi-Span Delivery (`memory/query_intelligence.py`, `memory/retrieval_candidates.py`, `memory/lookup.py`)**: Route conceptual engineering queries (`is_unified_task()`) through unified candidate ranking and deliver up to three non-overlapping spans per file.
- **Strict Serialized Token Budgets & Bounded Indexing (`memory/context_optimizer.py`, `memory/file_index.py`)**: Enforce `estimate_tokens(output) <= token_budget` in `enforce_serialized_budget()` and switch `file_index._documents()` to lazy round-robin chunk evaluation bounded by `MAX_SPAN_DOCUMENTS`.
- **External Benchmark Registry & Reports (`docs/benchmarks/`)**: Publish canonical sanitized `BENCHMARK_REGISTRY.json`, `BENCHMARK_RESULTS.csv`, and stage verification reports.

## [v0.1.2](https://github.com/PruvCode/Trace/releases/tag/v0.1.2) · Beta

- Transition TRACE to Apache License 2.0 for new releases and contributions.
  Preserve the original MIT license and copyright notice in `LICENSE-MIT`,
  retain third-party licensing, and include `LICENSE`, `LICENSE-MIT` and `NOTICE`
  in distribution artifacts. Earlier MIT releases retain their original terms.

- Use trace-recall as the distribution name. Keep the trace CLI, Python imports
  and host registration keys stable.
- Add PyPI and reviewed-wheel bootstrap with persistent per-user runtimes, project previews,
  recovery checks and release validation. The OpenAI SDK is available through
  the optional provider extra for the hosted benchmark client.
- Refuse newer SQLite schemas and detect missing rollback interpreters.

- Hierarchical code indexing (`memory/file_index.py`, `memory/engineering_graph.py`),
  query-obligation classification (`memory/query_intelligence.py`), stack-trace parsing
  (`memory/stacktrace.py`), multi-channel retrieval & reranking
  (`memory/retrieval_candidates.py`, `memory/engineering_ranker.py`,
  `memory/contextual_reranker.py`), and evidence-support calibration
  (`memory/retrieval_confidence.py`: `SUPPORTED`, `PARTIALLY_SUPPORTED`,
  `RELATED_CANDIDATE`, `CONFLICTING_EVIDENCE`, `AMBIGUOUS`, `INSUFFICIENT_EVIDENCE`).
- Adaptive context management (`memory/context_engine.py`, `memory/context_manager.py`,
  `memory/context_optimizer.py`, `memory/engineering_brief.py`), including necessity
  assessment, Canonical IR (`MemoryItem` / `RequirementAtom`), opt-in model-adaptive
  renderers (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`, defaulting to `legacy`),
  content-hash + verified-epoch `DeliveryReceipt` deduplication (`D-P13-02`), and
  targeted engineering-brief framing (`BRIEF_FOOTER`, `D-P13-01`).
- OpenCode MCP tool catalog options (`TRACE_OPENCODE_TOOL_CATALOG=core|minimal|none`,
  defaulting to `core`) and read-only `expand_memory` tool, plus `trace brief` CLI.
- Explicit CLI and MCP code lookup and memory search route automatically.
  Exact and lexical overrides and the existing semantic switch are available.
- Automatic memory search tries project-local query variants before optional
  MiniLM. An exhausted search reports a clear miss in the CLI and MCP.
  Startup recall continues to use lexical retrieval.
- The local routing and fallback evaluations record retrieval accuracy,
  off-topic matches, latency, and MiniLM calls.

## v0.1.1 · Experimental preview

- Compact code lookup returns source excerpts, resolved calls, and related
  decision IDs through the CLI and MCP. The optional code keyword index
  requires no model. Local embeddings add code and decision retrieval by
  meaning when enabled.
- The structural graph resolves more Python imports, package re-exports, and
  methods, along with JavaScript and TypeScript constructor and method calls.
  Existing projects refresh their structural index on the next graph query.
- SQLite backups use a size-based deadline with progress-aware stall
  detection. Set `trace backup --timeout` to override the overall allowance.

- Git history, reports, and evidence work from TRACE projects inside Git
  worktrees, including linked worktrees. History lists project-relative paths
  and limits commit details that also concern sibling projects.
- CLI and MCP context search return active events and transcript matches
  together. Natural-language search ranks relevant partial matches and
  keeps literal syntax for precise lookups.
- Rule verification reports skipped, expected-failure, flaky, and unavailable
  checks as inconclusive. Strict mode identifies missing or unreadable
  approval sources. Repository review and protection establish trust in
  the chosen approval commit.
- Project storage checks protect against redirected or shared SQLite files.
  Native capture retries transient lock contention, commits related records
  together, deduplicates replays, and reports persistent write failures.
- Windows, macOS, and Linux install instructions and the offline auth
  walkthrough now match the current CLI. The suite and installed-wheel smoke
  checks passed on all three systems for the [audited revision].
- Signed-in Antigravity App 2.34.0 on Windows verified explicit MCP search
  and recording, native prompt capture, and tool-free context delivery in a
  fresh chat. See the [host guide] for separate native CLI evidence and the
  tested lifecycle controls.

Automatic context is bounded. Recent unrelated sessions can displace older
items. Explicit search can recover saved records. Antigravity App delivery
uses a deprecated host field and should be verified against new host versions.

[audited revision]: https://github.com/PruvCode/Trace/actions/runs/45384510737
[host guide]: docs/universal-agents.md#antigravity-verification
