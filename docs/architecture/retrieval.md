# TRACE retrieval architecture

[System overview](README.md) · [Search modes](../local-code-search.md#search-modes)

TRACE keeps one SQLite database per project. The database holds the code
graph, saved findings, conversation turns, task bindings, evidence references,
and derived indexes. SQLite FTS5 provides word search. Local model files are
separate from the database and optional.

```mermaid
flowchart TD
    CLI["Terminal: trace lookup or trace context"] --> ROUTE["Shared query parsing and explicit search mode"]
    MCP["Local MCP: lookup_code or search_context"] --> ROUTE
    ROUTE --> CODE["Code lookup"]
    ROUTE --> MEMORY["Memory search"]
    CODE --> EXACT{"Exact symbol or file?"}
    EXACT -->|Yes| CARD["Source card, ambiguity, or file inventory"]
    EXACT -->|Discovery| FTS["Code term and symbol search"]
    FTS -->|Eligible or requested| VCODE["Optional local code vectors"]
    EXACT -->|Detailed description| VCODE
    VCODE -->|Unavailable or weak results| FTS
    FTS --> CARD
    VCODE --> CARD
    CARD -->|Single definition| SITE["Show resolved calls and dependencies"]
    CARD -->|Edit request| EDIT["Rank candidate files using the task and resolved neighbors"]
    EDIT --> SITE
    MEMORY --> WORDS["Word search in active findings and conversations"]
    WORDS -->|Credible match| RESULT["Scoped result with source references"]
    WORDS -->|Automatic miss| VARIANTS["Configured project query variants"]
    VARIANTS -->|Match| RESULT
    VARIANTS -->|Miss| MINI["MiniLM over indexed findings and opt-in transcripts"]
    MINI -->|Match| RESULT
    MINI -->|Partial keyword hits| PARTIAL["Return weaker matches"]
    MINI -->|No remaining hits| EMPTY["No relevant memory found"]
    HOST["Host prompt or session event"] --> RECALL["Search prior project context"]
    RECALL -->|Words do not settle it| TV["Optional packaged or MiniLM vectors"]
    TV --> CONTEXT
    RECALL --> CONTEXT["Prior context labeled as data"]
```

## Where to read the code

| Job | Files |
| --- | --- |
| CLI and MCP entry points | [cli.py](../../trace_memory/cli.py), [project.py](../../trace_memory/project.py), [mcp_server.py](../../memory/mcp_server.py) |
| Interpret paths, modes, obligations, and stack traces | [search_routing.py](../../memory/search_routing.py), [query_intelligence.py](../../memory/query_intelligence.py), [stacktrace.py](../../memory/stacktrace.py) |
| Create and refresh hierarchical structural indexes | [structural.py](../../memory/structural.py), [entity_graph.py](../../memory/entity_graph.py), [code_graph.py](../../memory/code_graph.py), [file_index.py](../../memory/file_index.py), [engineering_graph.py](../../memory/engineering_graph.py) |
| Extract additional languages and trace dependencies | [polyglot.py](../../memory/polyglot.py), [change_impact.py](../../memory/change_impact.py) |
| Check saved file and symbol snapshots | [freshness.py](../../memory/freshness.py) |
| Multi-channel candidate fusion, ranking, and evidence calibration | [lookup.py](../../memory/lookup.py), [retrieval_candidates.py](../../memory/retrieval_candidates.py), [engineering_ranker.py](../../memory/engineering_ranker.py), [contextual_reranker.py](../../memory/contextual_reranker.py), [retrieval_confidence.py](../../memory/retrieval_confidence.py) |
| Compare edit locations and verify call sites | [edit_context.py](../../memory/edit_context.py) |
| Rank explicit memory results, brief synthesis, and startup context | [session_context.py](../../memory/session_context.py), [dialogue.py](../../memory/dialogue.py), [engineering_brief.py](../../memory/engineering_brief.py), [message_context.py](../../memory/message_context.py) |
| Necessity routing, budget optimization, and adaptive delivery | [context_manager.py](../../memory/context_manager.py), [context_optimizer.py](../../memory/context_optimizer.py), [context_engine.py](../../memory/context_engine.py) |
| Validate and read project query variants | [search_fallback.py](../../memory/search_fallback.py) |
| Build and query local vectors | [semantic.py](../../memory/semantic.py) |
| Keep project data, lifecycle, and evidence in scope | [store.py](../../memory/store.py), [episodic.py](../../memory/episodic.py), [task_library.py](../../memory/task_library.py), [evidence.py](../../memory/evidence.py) |

Automatic recall works on turns: a request together with its reply. A turn must cover
enough of the question's informative words, or be close in meaning when a local model is
installed. Otherwise recall stays silent. Turns found by meaning alone rank below recorded
findings, and turns that a later one replaced come last with a label.

Exact and literal searches preserve their scope and skip model inference.
Evidence support is calibrated separately from candidate relevance (`SUPPORTED`,
`PARTIALLY_SUPPORTED`, `RELATED_CANDIDATE`, `CONFLICTING_EVIDENCE`, `AMBIGUOUS`,
`INSUFFICIENT_EVIDENCE`) so unrelated or unverified matches are not marked as
established support. Automatic session context uses necessity routing and
remains opt-in for model-adaptive formatting (`TRACE_CONTEXT_DELIVERY_MODE=adaptive`,
default `legacy`). Evidence references can be opened separately, and findings
linked to changed or missing files carry a freshness warning.

See the [configuration guide](../local-code-search.md), the [host integration
guide](../universal-agents.md), and the [Phase 13 benchmarks](../benchmarks/README.md).
