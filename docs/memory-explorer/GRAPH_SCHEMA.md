# TRACE Memory Explorer — Graph Projection Schema (v2)

**Module:** `trace_memory/explorer_projection.py`
**Storage:** `.trace-graphs/<slug>-<key>/<16-hex-generation>/` (content-addressed, atomic publication via `code_map._publish_bundle`)
**Compatibility:** Additive alongside v1 (`current.json` retains `"version": 1` plus `"explorerVersion": 2` and `"explorerMeta": "explorer-meta.json"`). All v1 files (`catalog.json`, `nodes-*.json`, `links-*.json`, `history.json`) remain untouched.

---

## 1. Bundle Files

| File | Description | Bounded Limit |
|---|---|---|
| `current.json` | Manifest with comment marker (`<!-- TRACE graph <key> <sha256> -->`), `version: 1`, `explorerVersion: 2`, `generation`, `nodeCount`, `edgeCount`, `history`. | 8 MiB max file |
| `explorer-meta.json` | Summary metadata: `schemaVersion: 2`, `projectName`, `projectKey`, `includeHistory`, `layerCounts`, `kindCounts`, `lifecycleCounts`, `nodeShards`, `edgeShards`, `unassignedEventCount`, `unassignedSessionCount`, `timeRange`, `sessions`, `truncated`, `privacyWarning`. | Small JSON |
| `explorer-global.json` | Deduplicated repository-level network: `repository` anchor, `directory`/`package` cluster anchors, unique canonical `file` nodes (no duplicate `file`+`module` pairs) with `dirGroup`, `degree`, per-file `counts`, and `flags`, plus real `CONTAINS` and aggregated dependency edges. | Up to 2,500 files + anchors |
| `explorer-git-history.json` | Independent, bounded local Git commit history index (`totalReachableCommits`, `exportedCommits`, `pageSize: 50`, `truncated`, `commits`) for lazy pagination in Evolution mode. Populated even when SQLite `events` and `transcript_messages` are empty. | Up to 250 recent commits + event-cited commits |
| `explorer-nodes-<hex>.json` | Sharded node dictionaries keyed by `sha256(node.id)[0]`. | 8 MiB/shard |
| `explorer-edges-<hex>.json` | Sharded incident edge arrays (`dir: "in" | "out"`) keyed by `sha256(incident_node_id)[0]`. Expanding any node requires loading at most 1 edge shard. | 8 MiB/shard |
| `explorer-timeline.json` | Chronological index distinguishing `eventTime`, `recordedTime`, and `commitTime` (preserving `null` when unknown). | Bounded |
| `explorer-unassigned.json` | Event IDs (`events`) and session IDs (`sessions`) with no verified structural link. | Bounded |
| `explorer-search.json` | Compact cross-layer search index (`id`, `layer`, `kind`, `label`, `path`, `line`, `freshness`, `lifecycle`, `identityStatus`, `shard`). | Bounded |

---

## 2. Node Categories & Layers

| Layer | Node Kinds | Source Table / Origin |
|---|---|---|
| `structural` | `repository`, `directory`, `package`, `file`, `module`, `namespace`, `class`, `interface`, `function`, `method`, `symbol` | `graph_nodes` |
| `episodic` | `decision`, `investigation`, `attempt`, `observation`, `test_outcome`, `bug`, `fix`, `rejected_approach`, `requirement`, `constraint`, `git_change` | `events` (non-capture + `test_outcome`) |
| `transcript` | `session`, `transcript_message` | `transcript_messages` metadata only (**`content` is never queried or exported**) |
| `git` | `git_commit` | `events.commit_sha`, `event_evidence.git_commit`, local `git show -s` |
| `historical` | `deleted_entity`, `relocated_entity`, `unresolved_reference` | `trace_memory/explorer_integrity.py` |

Every node includes: `id`, `layer`, `kind`, `originalId`, `label`, `path`, `line`, `timestamp`, `provenance`, `freshness`, `identityStatus`, `lifecycle`, `verification`, `availability`, `openable`, `projectId`.

---

## 3. Edge Kinds & Provenance

| Edge Kind | Layer | Meaning |
|---|---|---|
| `CONTAINS` | `structural` | Canonical parent-child containment from `graph_nodes.parent_id`. |
| `IMPORTS` | `structural` | `IMPORTS` / `RE_EXPORTS` from `graph_edges`. |
| `CALLS` | `structural` | Call relationship from `graph_edges`. |
| `REFERENCES` | `structural` / `historical` | Reference from `graph_edges`, or ambiguous candidate link from `unresolved_reference`. |
| `INHERITS` | `structural` | Mapped from `EXTENDS` in `graph_edges`. |
| `IMPLEMENTS` | `structural` | Mapped from `IMPLEMENTS` in `graph_edges`. |
| `AFFECTS` | `episodic` | Decision or attempt targeting a structural entity. |
| `RECORDED_FOR` | `episodic` / `historical` | Investigation/observation/historical reference recorded for an entity. |
| `TESTS` | `episodic` | `test_outcome` event associated with a file or symbol. |
| `SUPPORTED_BY` | `transcript` / `git` | Explicit evidence link from `event_evidence` or `events.commit_sha`. |
| `BELONGS_TO_SESSION` | `transcript` | Transcript message linked to its parent session. |
| `MODIFIED_BY` | `git` | File linked to a recorded Git commit. |
| `SUPERSEDES` | `episodic` | Explicit `payload.supersedes` relationship (`new -> old`). |
| `RELOCATED_TO` | `historical` | Evidence-backed relocation (`relocated_entity -> current structural node`). |
| `CONFLICTS_WITH` | `episodic` | Active decisions on the same target scope without explicit supersession. |

Every edge includes: `id`, `source`, `target`, `kind`, `layer`, `evidenceRef`, `resolutionStatus`, `timestamp`.

---

## 4. Safety & Privacy Guarantees

- All strings pass through `memory.redact.redact_text` / `redact_value`.
- Raw transcript message bodies are never read or serialized.
- Project identity hashes isolate multiple projects inside a single Obsidian vault.
- Bundles are deterministic across unchanged inputs (no wall-clock timestamps inside `current.json`).
