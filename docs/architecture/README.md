# TRACE architecture

The executable lives in your home directory after bootstrap. The memory lives in
the project. Two projects can use the same executable without sharing a database.

```mermaid
flowchart TD
  U["uvx bootstrap"] --> R["Persistent TRACE runtime"]
  R --> H["Project hooks and OpenCode plugin"]
  R --> M["MCP server"]
  H --> T["Capture conversation turns"]
  CLI["CLI"] --> W["Record a finding"]
  M --> W
  T --> P["Redact sensitive patterns"]
  W --> P
  P --> S[("SQLite + FTS5")]
  I["trace index"] --> G["Parse files and resolve relationships"]
  G --> S
  S --> V["Optional semantic index"]
  S --> Q["Search memory or code"]
  V -.-> Q
  M --> Q
  CLI --> Q
  H --> A["Recall previous context"]
  S --> A
  Q --> E["Rank and check source evidence"]
  E --> O["Results with references"]
  A --> F["Limited context marked as untrusted"]
```

## Follow one request

1. **Save.** An agent hook captures a turn, or you record a decision.
   TRACE stores it in `.agent-memory/memory.db` with its session or event details.
2. **Find.** A fresh chat can receive a short selection of earlier context.
   An explicit search such as `trace context "retry attempts"` can reach older records.
3. **Check.** A finding linked to a file can carry a stale warning after an edit.
   A newer finding can replace an earlier one. Treat recalled text as evidence to check.
4. **Explore.** Run `trace index` after code changes. The code graph links
   definitions, calls and imports. Ambiguous names may need a file path.

## Where the code lives

| Part | Start here | Responsibility |
| --- | --- | --- |
| Installation | [bootstrap](../../trace_memory/bootstrap.py) · [integrations](../../trace_memory/integrations.py) | Verify the runtime, plan project changes and manage agent settings |
| Commands | [CLI](../../trace_memory/cli.py) · [project](../../trace_memory/project.py) | Select the project and run commands |
| Agents | [native hooks](../../trace_memory/native.py) · [OpenCode](../../memory/opencode_plugin.py) · [MCP](../../memory/mcp_server.py) | Handle host events and expose tools through the Model Context Protocol |
| Storage | [store](../../memory/store.py) · [transcripts](../../memory/transcript.py) · [redaction](../../memory/redact.py) | Store project records and search them by word |
| Code | [structure](../../memory/structural.py) · [graph](../../memory/code_graph.py) · [impact](../../memory/change_impact.py) | Parse source and follow dependencies |
| Search | [lookup](../../memory/lookup.py) · [session context](../../memory/session_context.py) · [semantic](../../memory/semantic.py) | Find code, decisions and conversations |
| Delivery | [context engine](../../memory/context_engine.py) · [evidence](../../memory/evidence.py) | Select context and preserve references |

## Runtime choices

- **Default:** SQLite FTS5 handles word search. Code relationships live in SQLite too.
- **Optional:** Local models can rank by meaning. Transcript indexing requires explicit opt-in.
- **Agent context:** The default delivery mode is `legacy`. Set
  `TRACE_CONTEXT_DELIVERY_MODE=adaptive` to apply a context budget and reduce repetition.
  OpenCode uses `TRACE_OPENCODE_TOOL_CATALOG=core` by default.

## Release path

A [version tag](../../.github/workflows/release.yml) triggers the [test matrix](../../.github/workflows/release-candidate.yml).
The workflow checks the wheel and source archive, tests them on TestPyPI,
then publishes the same files to PyPI. Public installation checks precede the GitHub release.

[Search flow](retrieval.md) · [Host behavior](../universal-agents.md) · [Benchmark methods](../benchmarks/README.md) · [Historical diagrams](archive/)
