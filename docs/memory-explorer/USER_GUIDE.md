# TRACE Memory Explorer — User Guide

TRACE Memory Explorer adds an interactive, multilayer engineering knowledge graph to TRACE's optional Obsidian integration. It is completely local-first, read-only, and never changes TRACE's normal retrieval behavior.

---

## 1. Quick Start

```bash
# Install or run TRACE normally
uvx --from trace-recall trace bootstrap

# Initialize TRACE in your project (if not already initialized)
uvx --from trace-recall trace init /path/to/your/project

# Export the unified graph + install/upgrade the Obsidian plugin (vault must be OUTSIDE the project)
uvx --from trace-recall trace obsidian --project /path/to/your/project \
               --vault /path/to/obsidian-vault \
               --graph \
               --include-history \
               --install-view
```

Open Obsidian → **Settings → Community plugins → Enable `TRACE Memory Explorer`**, then run the command **Open TRACE Memory Explorer** (or click the fork icon in the ribbon).

> **Privacy note:** Exporting with `--include-history` writes redacted engineering metadata (event summaries, file paths, commit subjects, session IDs) to the vault. The exporter omits raw transcript bodies. Review metadata before sharing a vault. Redaction is best effort. If your Obsidian vault is synced through iCloud, Dropbox, OneDrive, or Obsidian Sync, that metadata will be synced too.

---

## 2. Two Modes

- **Explorer (default):** Three-panel interactive force-directed graph showing structural, episodic, transcript metadata, Git commit, and historical-reference layers.
- **Tree View:** Preserves the original hierarchical structural code graph, breadcrumbs, cross-link pagination, and lazy engineering history view.

Switch between modes at any time from the top bar.

---

## 3. Presets, Settings & Navigation

- **4 Exploration Presets:**
  - **Architecture:** Repository anchor, directory clusters, unique files, and dependencies (`L2+` adds symbols).
  - **Memory:** Recorded decisions, investigations, transcript sessions, and supporting evidence.
  - **Evolution:** Independently discovered Git commits (lazy-paginated with `+ Load commits`), changed files, renames, and superseded decisions.
  - **Complete:** All available layers bounded by `Max visible nodes`.
- **Spacing and colours.** Increase **Display → Node spacing** to separate nearby nodes. Adjust **Forces → Repulsion** to spread out the graph. Use **Colours** to distinguish layers. The plugin saves these settings in `data.json`.
- **Full-canvas mode:** Click **Full** or press `F11` to collapse all sidebars and inspect the full graph; press `Escape` to exit.
- **Auto-collapsed Inspector:** Opens on node selection and closes when deselected unless **Pin** is active.
- **Keyboard shortcuts:** `/` focus search, `f` fit to view, `r` reset layout, `F11` full-canvas, `Escape` clear selection/exit full-canvas, `1`–`5` switch expansion level.

---

## 4. Node Shapes & Colours

| Entity | Shape | Colour |
|---|---|---|
| File / module | Circle | Off-white (dark) / Charcoal (light) |
| Function / class / symbol | Small circle | Neutral grey |
| Episodic event | Diamond | Muted amber |
| Verified decision | Diamond | Green accent |
| Superseded decision | Diamond | Muted red |
| Conflicting decision | Diamond | Muted terracotta |
| Transcript message / session | Circle | Muted blue |
| Git commit | Hexagon | Muted purple |
| Deleted / relocated / unresolved ref | Dashed circle | Grey outline |

---

## 5. Refreshing & Safe Upgrades

- Re-run `trace obsidian --project ... --vault ... --graph --include-history` to publish a new content-addressed snapshot generation, then click **Refresh** in the plugin toolbar.
- Re-running with `--install-view` safely upgrades unmodified TRACE-owned plugin assets while preserving `data.json` (your connected source folders) and refusing to overwrite user-modified or foreign files.
