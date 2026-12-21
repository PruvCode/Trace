"""Publish bounded, read-only views of the canonical graph for Obsidian."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import sqlite3
import tempfile

from memory import entity_graph, entity_history, redact, store, structural
from memory.opencode_files import require_local_paths
from trace_memory import code_map, explorer_projection, obsidian, project as project_mod

DATA_DIR = ".trace-graphs"
PLUGIN_ID = "trace-code-graph"
INSTALL_STAMP = ".trace-install.json"
MAX_NODES = 50_000
MAX_EDGES = 200_000
MAX_FILE_BYTES = 8 * 1024 * 1024
ASSETS = ("manifest.json", "main.js", "styles.css")

# Exact SHA-256 hashes of previously released TRACE-owned plugin assets
# so safe upgrades can replace unmodified v0.1.0 / v0.2.0 / v0.2.1 installations automatically.
KNOWN_TRACE_ASSET_HASHES: dict[str, set[str]] = {
    "manifest.json": {
        "f5d6d318d7cdbf35ac8acde16f8c6feffc7539cc0a54afcf6d59e3faf3ddace3",  # v0.1.0
        "3cfd4c8f2a1607884958b7e45267c53a588cf55dd9da22d80071c458bfcf1633",  # v0.2.0
        "424f22fac742ed17c9fc5b13c46b3b6a1b08e06d9102bec61ab9627f9a12d7f6",  # v0.2.1
    },
    "main.js": {
        "b7d47324292ad2ee4aa666ed33c35f5c142cb35b6ba443c0e15281a9af8f1d22",  # v0.1.0
        "4433b679d1fc07d5dfcf4a78fa7a3a48676fcffd72e5e0374e56f6b599a04de3",  # v0.2.0
        "ad95b21d00cf7fca1938bd63602e6cc9793d12aa57c0648f0ec84e4b178a7bb6",  # v0.2.1
    },
    "styles.css": {
        "76a970b6647c856970eede0bf78b65a91eb47e29c61a13835d19557a9c8eb29c",  # v0.1.0
        "bc92f5c2f826961cb6d8fad29e5a3fff13c6902fedb4611f0cb5422b5efd93ae",  # v0.2.0
        "48a589871df561e130d4b4f870ea5b4f71cb843e6256761aee897ab28ed94f59",  # v0.2.1
    },
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _node(row) -> dict:
    path = redact.redact_text(row["path"])
    return {
        "id": row["id"], "parent": row["parent_id"], "kind": row["kind"],
        "name": redact.redact_text(row["name"])[:180], "path": path,
        "line": row["line"],
        "openable": row["kind"] not in entity_graph.CONTAINERS and path == row["path"],
    }


def _snapshot(conn: sqlite3.Connection, name: str) -> tuple[dict, dict[str, str]]:
    rows = conn.execute(
        "SELECT * FROM graph_nodes ORDER BY kind, name, path, line, id LIMIT ?", (MAX_NODES + 1,),
    ).fetchall()
    if not rows or len(rows) > MAX_NODES:
        raise ValueError(f"the Obsidian view needs a graph with 1 to {MAX_NODES:,} nodes")
    nodes = {row["id"]: _node(row) for row in rows}
    children = defaultdict(list)
    for node in nodes.values():
        if node["parent"] is not None:
            children[node["parent"]].append(node["id"])
    for node in nodes.values():
        node["children"] = len(children.get(node["id"], ()))
    shards = defaultdict(dict)
    for node_id, node in nodes.items():
        shards[node_id[0]][node_id] = {
            "node": node, "children": [nodes[child] for child in children.get(node_id, ())],
        }
    incoming, outgoing = defaultdict(list), defaultdict(list)
    count = 0
    for row in conn.execute(
        "SELECT * FROM graph_edges ORDER BY kind, path, line, byte_column, id LIMIT ?", (MAX_EDGES + 1,),
    ):
        count += 1
        if count > MAX_EDGES:
            raise ValueError(f"the Obsidian view supports up to {MAX_EDGES:,} resolved relationships")
        location = redact.redact_text(row["path"])
        link = [row["kind"], row["confidence"], location, row["line"], row["byte_column"], location == row["path"]]
        source, target = nodes[row["source_id"]], nodes[row["target_id"]]
        outgoing[source["id"]].append([target["id"], *link, target["name"]])
        incoming[target["id"]].append([source["id"], *link, source["name"]])
    links = defaultdict(dict)
    for node_id in incoming.keys() | outgoing.keys():
        links[node_id[0]][node_id] = {"incoming": incoming[node_id], "outgoing": outgoing[node_id]}
    root = entity_graph.ROOT
    metadata = {
        "version": 1, "name": name, "root": root, "nodeCount": len(nodes), "edgeCount": count,
        "links": sorted(links), "indexGeneration": store.get_structural_fingerprint(conn)["file_mtimes"],
    }
    # Search summaries carry names and locations. Branch and relationship details stay in their own shards.
    catalog = [[redact.redact_text(row["qualified_name"])[:600], nodes[row["id"]]]
               for row in rows]
    output = {"catalog.json": _json(catalog)}
    output.update({f"nodes-{key}.json": _json(data) for key, data in shards.items()})
    output.update({f"links-{key}.json": _json(data) for key, data in links.items()})
    return metadata, output


def export(project: Path, vault: Path, *, include_history: bool = False) -> Path:
    if vault.is_relative_to(project):
        raise ValueError("choose an Obsidian vault outside the indexed project")
    database = project_mod.require_db(project)
    structural.ensure_structural_memory(project)
    slug, key = obsidian.project_identity(project)
    project_name = redact.redact_text(project.name)[:100]
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        metadata, output = _snapshot(conn, project_name)
        if include_history:
            attached, records = entity_history.export(conn, project)
            output["history.json"] = _json(redact.redact_value({"attached": attached, "records": records}))
        metadata["history"] = include_history
        # Unified v2 explorer projection (additive, backward-compatible with v1).
        explorer_files = explorer_projection.build_projection(
            conn, project, project_name, key, include_history=include_history,
        )
        output.update(explorer_files)
        metadata["explorerVersion"] = explorer_projection.SCHEMA_VERSION
        metadata["explorerMeta"] = "explorer-meta.json"
    base = f"{DATA_DIR}/{slug}-{key}"
    generation = code_map._publish_bundle(vault, base, output, max_file_bytes=MAX_FILE_BYTES).rsplit("/", 1)[1]
    entry = vault / base / "current.json"
    obsidian.publish_note(vault, entry, f"<!-- TRACE graph {key} ", _json({**metadata, "generation": generation}) + "\n")
    return entry


def _read_install_stamp(target: Path) -> dict[str, str]:
    stamp_path = target / INSTALL_STAMP
    if not stamp_path.is_file():
        return {}
    try:
        raw = json.loads(stamp_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    hashes = raw.get("hashes") if isinstance(raw, dict) else None
    if not isinstance(hashes, dict):
        return {}
    return {k: v for k, v in hashes.items() if isinstance(k, str) and isinstance(v, str)}


def _write_stamp_bytes(version: str, hashes: dict[str, str]) -> bytes:
    return (json.dumps({"pluginId": PLUGIN_ID, "version": version, "hashes": hashes}, sort_keys=True) + "\n").encode("utf-8")


def _asset_is_trace_owned(name: str, existing_hash: str, new_hash: str, stamp: dict[str, str]) -> bool:
    if existing_hash == new_hash:
        return True
    if stamp.get(name) == existing_hash:
        return True
    return existing_hash in KNOWN_TRACE_ASSET_HASHES.get(name, set())


def install(vault: Path) -> Path:
    """Install or safely upgrade packaged plugin files while preserving vault settings.

    Refuses to overwrite any foreign or user-modified asset. Upgrades cleanly
    when existing files match the packaged bytes, `.trace-install.json`, or
    known prior TRACE release asset hashes.
    """
    parent = vault / ".obsidian" / "plugins"
    target = parent / PLUGIN_ID
    require_local_paths(vault, parent, target)
    parent.mkdir(parents=True, exist_ok=True)
    assets = files("trace_memory").joinpath("obsidian_graph_plugin")
    content = {name: assets.joinpath(name).read_bytes() for name in ASSETS}
    new_hashes = {name: _sha256(data) for name, data in content.items()}
    try:
        manifest_version = str(json.loads(content["manifest.json"].decode("utf-8")).get("version", "0.2.0"))
    except (ValueError, UnicodeDecodeError):
        manifest_version = "0.2.0"
    stamp_bytes = _write_stamp_bytes(manifest_version, new_hashes)

    if not target.exists():
        with tempfile.TemporaryDirectory(dir=parent, prefix=".trace-plugin-") as temp:
            stage = Path(temp) / PLUGIN_ID
            stage.mkdir()
            for name, data in content.items():
                (stage / name).write_bytes(data)
            (stage / INSTALL_STAMP).write_bytes(stamp_bytes)
            require_local_paths(vault, target)
            try:
                stage.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
        return target

    # Validate ALL existing assets before touching any file (preserves user edits & foreign files).
    if not target.is_dir():
        raise FileExistsError(f"existing plugin path is not a directory: {target.name}")
    stamp = _read_install_stamp(target)
    all_match = True
    for name, data in content.items():
        path = target / name
        require_local_paths(vault, path)
        if not path.exists():
            all_match = False
            continue
        if not path.is_file():
            raise FileExistsError(f"existing plugin files were kept: {target.name}/{name}")
        existing_bytes = path.read_bytes()
        existing_hash = _sha256(existing_bytes)
        if existing_hash != new_hashes[name]:
            all_match = False
        if not _asset_is_trace_owned(name, existing_hash, new_hashes[name], stamp):
            raise FileExistsError(f"existing plugin files were kept: {target.name}/{name}")

    if all_match:
        # Ensure install stamp exists on already-current TRACE-owned directories.
        stamp_path = target / INSTALL_STAMP
        if not stamp_path.exists():
            require_local_paths(vault, stamp_path)
            with tempfile.NamedTemporaryFile(dir=target, prefix=".trace-stamp-", delete=False) as handle:
                tmp_stamp = Path(handle.name)
                handle.write(stamp_bytes)
            try:
                tmp_stamp.replace(stamp_path)
            finally:
                tmp_stamp.unlink(missing_ok=True)
        return target

    # Safe atomic upgrade with backup/rollback on failure. Preserves data.json and unrelated files.
    backups: dict[str, bytes | None] = {}
    staged: dict[str, Path] = {}
    stamp_path = target / INSTALL_STAMP
    require_local_paths(vault, stamp_path)
    try:
        for name in (*ASSETS, INSTALL_STAMP):
            dest = target / name
            require_local_paths(vault, dest)
            backups[name] = dest.read_bytes() if dest.is_file() else None
            payload = stamp_bytes if name == INSTALL_STAMP else content[name]
            with tempfile.NamedTemporaryFile(dir=target, prefix=f".trace-upd-{name}-", delete=False) as handle:
                tmp = Path(handle.name)
                handle.write(payload)
            staged[name] = tmp
        for name, tmp in staged.items():
            tmp.replace(target / name)
    except Exception:
        for name, old_data in backups.items():
            dest = target / name
            try:
                if old_data is None:
                    dest.unlink(missing_ok=True)
                else:
                    dest.write_bytes(old_data)
            except OSError:
                pass
        raise
    finally:
        for tmp in staged.values():
            tmp.unlink(missing_ok=True)
    return target
