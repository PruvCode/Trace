# TRACE Memory Explorer — Architecture

**Package:** `trace-recall`
**Plugin ID:** `trace-code-graph` (version `0.3.0`)
**Principle:** Strictly read-only observability layer built over TRACE's existing SQLite memory, structural graph, episodic history, transcript evidence, and local Git metadata.

---

## 1. High-Level Architecture

```
Existing TRACE Core (Unchanged)
  ├── memory/store.py (canonical SQLite DB)
  ├── memory/structural.py + entity_graph.py (graph_nodes, graph_edges)
  ├── memory/episodic.py + event_evidence + event_snapshots
  ├── memory/transcript.py (metadata only exported)
  └── memory/evidence.py + freshness.py + task_library.py (local Git)
            │
            ▼ (Read-only URI connection: ?mode=ro)
Observability Projection Layer (New)
  ├── trace_memory/explorer_integrity.py  → 4-dimension historical integrity & rename audit
  ├── trace_memory/explorer_projection.py → sharded v2 typed graph projection
  └── trace_memory/obsidian_graph.py      → atomic v1+v2 bundle publisher + safe plugin upgrader
            │
            ▼ (.trace-graphs/<slug>-<key>/<16-hex-gen>/)
Obsidian Plugin (Upgraded to v0.3.0)
  ├── Explorer Mode (default): 3-panel Swiss-minimal HiDPI Canvas2D force-directed graph
  └── Tree View Mode: preserved v0.1.0 hierarchical DOM/SVG tree view
```

---

## 2. Renderer Decision: Custom Canvas2D vs Cytoscape.js

We evaluated **Cytoscape.js** against a **custom zero-dependency TypeScript HiDPI HTML5 Canvas2D force-directed engine**:

| Criterion | Cytoscape.js | Custom Canvas2D Engine |
|---|---|---|
| Runtime bundle size | ~480 KB minified | **102 KB total plugin** (including Tree View + Inspector) |
| External npm dependencies | Requires bundling `cytoscape` + adding Rollup/esbuild | **Zero runtime dependencies**; compiles directly with existing `tsc -p tsconfig.json` |
| CDN / offline requirement | Must vendor into `main.js` | Fully self-contained, zero network calls |
| Rendering control & Swiss-minimal aesthetic | Good, extra style-sheet overhead | Exact pixel-crisp circles, diamonds, hexagons, dashed rings, thin hairlines |
| Physics & cancellation | Built-in COSE/fcose layouts | Velocity-Verlet warm-start + bounded strided repulsion + immediate `cancelAnimationFrame` cancellation |
| Maintenance & security audit surface | Large third-party codebase | Single auditable TypeScript module (`plugins/trace-code-graph/main.ts`) |

**Decision:** Adopt the zero-dependency HiDPI Canvas2D engine. All node shapes, labels, pan/zoom, dragging, hover highlighting, selection dimming, and layout cancellation are native, lightweight, and deterministic.

---

## 3. Dual-Mode Preservation

- **Explorer Mode** (default when `explorerVersion === 2`): 3-panel collapsible workspace (Left: project, search, layers, levels L1–L5, hop depth 1–5, relationships, statuses, time/session, unassigned memories, stats; Center: interactive Canvas2D force-directed graph, global/local scope, zoom/fit/reset, legend, optional timeline drawer; Right: Evidence Inspector).
- **Tree View Mode**: Preserves the complete v0.1.0 hierarchical structural navigation, breadcrumbs, cross-link pagination, lazy engineering history, and safe source preview modal.
- **Backward Compatibility:** Opening a v1-only snapshot automatically falls back to Tree View with a clear upgrade notice.

---

## 4. Safe Plugin Upgrade Protocol

`obsidian_graph.install(vault)`:
1. Recognizes exact SHA-256 hashes of v0.1.0 released assets (`KNOWN_TRACE_ASSET_HASHES`).
2. Tracks current installed asset hashes in `.obsidian/plugins/trace-code-graph/.trace-install.json`.
3. Validates **every** existing asset before touching disk. Any foreign or user-modified file causes immediate abort with `FileExistsError` and zero writes.
4. Stages all updated assets + stamp to temporary files and replaces them with rollback on any error.
5. Never touches `data.json` (user's connected source roots), `community-plugins.json`, or unrelated vault files.

---

## 5. Protected Core Boundary

Zero files under `memory/` were modified. Users who never invoke `trace obsidian --graph` experience zero runtime, memory, or CPU overhead.
