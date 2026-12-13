# TRACE retrieval architecture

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
    CARD -->|Single definition| SITE["Show verified caller and dependency examples"]
    CARD -->|Edit request| EDIT["Rank candidate files using the task and resolved neighbors"]
    EDIT --> SITE
    MEMORY --> WORDS["Word search in active findings and conversations"]
    WORDS -->|Credible match| RESULT["Scoped result with source references"]
    WORDS -->|Automatic miss| VARIANTS["Configured project query variants"]
    VARIANTS -->|Match| RESULT
    VARIANTS -->|Miss| MINI["Optional local MiniLM over indexed findings"]
    MINI -->|Match| RESULT
    MINI -->|Unavailable or no match| EMPTY["No relevant memory found"]
    HOST["Host prompt or session event"] --> RECALL["Bounded lexical startup recall"]
    RECALL --> CONTEXT["Prior context labeled as data"]
```

## Where to read the code

| Job | Files |
| --- | --- |
| CLI and MCP entry points | [cli.py](../../trace_memory/cli.py), [project.py](../../trace_memory/project.py), [mcp_server.py](../../memory/mcp_server.py) |
| Interpret paths, modes, and literal search syntax | [search_routing.py](../../memory/search_routing.py) |
| Create and refresh the structural index | [structural.py](../../memory/structural.py), [entity_graph.py](../../memory/entity_graph.py), [code_graph.py](../../memory/code_graph.py) |
| Extract additional languages and trace dependencies | [polyglot.py](../../memory/polyglot.py), [change_impact.py](../../memory/change_impact.py) |
| Check saved file and symbol snapshots | [freshness.py](../../memory/freshness.py) |
| Rank code and verify excerpts against current source | [lookup.py](../../memory/lookup.py) |
| Compare edit locations and verify call sites | [edit_context.py](../../memory/edit_context.py) |
| Rank explicit memory results and assemble startup context | [session_context.py](../../memory/session_context.py), [dialogue.py](../../memory/dialogue.py) |
| Validate and read project query variants | [search_fallback.py](../../memory/search_fallback.py) |
| Build and query local vectors | [semantic.py](../../memory/semantic.py) |
| Keep project data, lifecycle, and evidence in scope | [store.py](../../memory/store.py), [episodic.py](../../memory/episodic.py), [task_library.py](../../memory/task_library.py), [evidence.py](../../memory/evidence.py) |

Exact and literal searches preserve their scope and skip model inference.
Mode overrides apply to explicit search. Explicit hybrid mode can combine
keyword and vector ranks, and semantic mode can fall back to keywords when
vectors are unavailable. Task-bound context uses its own entry point.
Evidence references can be opened separately, and findings linked to changed
or missing files carry a freshness warning.

See the [configuration guide](../local-code-search.md), the [host integration
guide](../universal-agents.md), and the [local evaluation](../../research/search-routing.md).
