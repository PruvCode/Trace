"""Read-only evidence-based historical integrity resolution for Memory Explorer.

Resolves four independent dimensions for every recorded episodic event without
modifying canonical SQLite memory, rewriting historical paths, expiring old
records, or guessing identity from semantic similarity:

- identityStatus: resolved | relocated | missing | ambiguous | unknown
- freshness:      current | changed | unknown
- lifecycle:      active | superseded | conflicting | unknown
- verification:   observed | verified | hypothesis | unknown

Only classifications supported by recorded SQLite evidence, content digests,
current graph_nodes, or local Git rename history are assigned.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from memory import episodic, evidence, freshness as core_freshness, redact, source_files, task_library

MAX_GIT_COMMITS = 200
MAX_EVENTS = 2_000


def _norm_path(path: str | None) -> str | None:
    if not path or not isinstance(path, str):
        return None
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned or None


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


@dataclass(frozen=True)
class HistoricalResolution:
    event_id: int
    event_type: str
    source: str
    original_path: str | None
    original_symbol: str | None
    resolved_path: str | None
    resolved_node_id: str | None
    identity_status: str  # resolved | relocated | missing | ambiguous | unknown
    freshness: str        # current | changed | unknown
    lifecycle: str        # active | superseded | conflicting | unknown
    verification: str     # observed | verified | hypothesis | unknown
    relocation_evidence: str | None = None
    candidate_paths: list[str] = field(default_factory=list)
    superseded_by: int | None = None
    conflicts_with: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    reference_kind: str | None = None  # deleted_entity | relocated_entity | unresolved_reference | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "eventId": self.event_id,
            "eventType": self.event_type,
            "source": self.source,
            "originalPath": redact.redact_text(self.original_path) if self.original_path else None,
            "originalSymbol": redact.redact_text(self.original_symbol) if self.original_symbol else None,
            "resolvedPath": redact.redact_text(self.resolved_path) if self.resolved_path else None,
            "resolvedNodeId": self.resolved_node_id,
            "identityStatus": self.identity_status,
            "freshness": self.freshness,
            "lifecycle": self.lifecycle,
            "verification": self.verification,
            "relocationEvidence": redact.redact_text(self.relocation_evidence) if self.relocation_evidence else None,
            "candidatePaths": [redact.redact_text(p) for p in self.candidate_paths],
            "supersededBy": self.superseded_by,
            "conflictsWith": list(self.conflicts_with),
            "notes": [redact.redact_text(n) for n in self.notes],
            "referenceKind": self.reference_kind,
        }


def _collect_git_history(project: Path | None) -> tuple[dict[str, list[tuple[str, str, int]]], dict[str, list[str]]]:
    """Read bounded Git rename and delete/recreate events from local history.

    Returns:
      - renames: old_path -> [(new_path, commit_sha, similarity_pct), ...]
      - recreations: path -> [commit_sha, ...] where path was deleted and later re-added
    """
    if project is None:
        return {}, {}
    scope = task_library.git_scope(project)
    if scope is None:
        return {}, {}
    try:
        raw = task_library.local_git(
            scope.root,
            "log",
            "--no-ext-diff",
            "--no-textconv",
            "--name-status",
            "-M",
            "--format=COMMIT:%H",
            f"-n{MAX_GIT_COMMITS}",
        ).decode("utf-8", errors="replace")
    except (ValueError, OSError, RuntimeError):
        return {}, {}

    renames: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    events_by_path: dict[str, list[tuple[str, str]]] = defaultdict(list)  # oldest-first via reverse
    current_commit = ""
    # git log is newest-first
    for line in raw.splitlines():
        if line.startswith("COMMIT:"):
            sha = line[7:].strip()
            current_commit = sha if task_library.is_commit(sha) else ""
            continue
        if not current_commit or not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("R") and len(parts) >= 3:
            try:
                pct = int(status[1:]) if len(status) > 1 else 100
            except ValueError:
                pct = 0
            old_p = scope.project_path(parts[1])
            new_p = scope.project_path(parts[2])
            if old_p and new_p:
                renames[old_p].append((new_p, current_commit, pct))
                events_by_path[old_p].append(("D", current_commit))
                events_by_path[new_p].append(("A", current_commit))
        elif status == "D" and len(parts) >= 2:
            p = scope.project_path(parts[1])
            if p:
                events_by_path[p].append(("D", current_commit))
        elif status == "A" and len(parts) >= 2:
            p = scope.project_path(parts[1])
            if p:
                events_by_path[p].append(("A", current_commit))

    recreations: dict[str, list[str]] = {}
    for path, hist in events_by_path.items():
        # Reverse to chronological order (oldest-first).
        ordered = list(reversed(hist))
        saw_delete = False
        recreate_commits: list[str] = []
        for kind, sha in ordered:
            if kind == "D":
                saw_delete = True
            elif kind == "A" and saw_delete:
                recreate_commits.append(sha)
                saw_delete = False
        if recreate_commits:
            recreations[path] = recreate_commits
    return dict(renames), recreations


def _follow_rename_chain(
    path: str,
    renames: dict[str, list[tuple[str, str, int]]],
    live_files: set[str],
    *,
    max_hops: int = 8,
) -> tuple[list[str], list[tuple[str, str, str, int]]]:
    """Trace rename edges from `path` to live files.

    Returns (live_targets, chain_steps) where chain_steps are (old, new, sha, pct).
    Does not collapse ambiguous branching into a single winner.
    """
    visited = {path}
    queue: list[tuple[str, list[tuple[str, str, str, int]]]] = [(path, [])]
    live_targets: list[str] = []
    evidence_steps: list[tuple[str, str, str, int]] = []
    seen_targets: set[str] = set()
    while queue:
        cur, steps = queue.pop(0)
        if len(steps) >= max_hops:
            continue
        for nxt, sha, pct in renames.get(cur, ()):
            if nxt in visited:
                continue
            visited.add(nxt)
            new_steps = [*steps, (cur, nxt, sha, pct)]
            if nxt in live_files:
                if nxt not in seen_targets:
                    seen_targets.add(nxt)
                    live_targets.append(nxt)
                    evidence_steps.extend(new_steps)
            else:
                queue.append((nxt, new_steps))
    return sorted(live_targets), evidence_steps


def _safe_read_file(root: Path | None, rel_path: str) -> bytes | None:
    if root is None:
        return None
    try:
        return source_files.read_source(root.absolute(), rel_path, raise_missing=False)
    except (ValueError, OSError, RuntimeError):
        return None


def _load_file_nodes(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, list[sqlite3.Row]]]:
    if not _has_table(conn, "graph_nodes"):
        return {}, {}
    file_nodes: dict[str, str] = {}
    symbol_nodes: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute(
        "SELECT id, kind, name, qualified_name, path, line FROM graph_nodes ORDER BY kind, path, line, id"
    ):
        p = _norm_path(row["path"])
        if not p:
            continue
        if row["kind"] in ("file", "module"):
            # Prefer 'file' over 'module' for file-level identity.
            if p not in file_nodes or row["kind"] == "file":
                file_nodes[p] = row["id"]
        elif row["line"] is not None:
            symbol_nodes[p].append(row)
    return file_nodes, symbol_nodes


def _match_symbol_node(
    symbol: str,
    nodes_in_file: list[sqlite3.Row],
) -> tuple[sqlite3.Row | None, str]:
    """Match a recorded symbol against definitions in a single file.

    Returns (node_or_None, status) where status is exact | ambiguous | missing.
    """
    exact_q = [n for n in nodes_in_file if n["qualified_name"] == symbol]
    if len(exact_q) == 1:
        return exact_q[0], "exact"
    if len(exact_q) > 1:
        return None, "ambiguous"
    short = symbol.split("::")[-1].split(".")[-1]
    exact_name = [n for n in nodes_in_file if n["name"] == symbol or n["name"] == short]
    if len(exact_name) == 1:
        return exact_name[0], "exact"
    if len(exact_name) > 1:
        return None, "ambiguous"
    return None, "missing"


def _find_symbol_in_other_files(
    symbol: str,
    exclude_path: str,
    symbol_nodes: dict[str, list[sqlite3.Row]],
) -> list[tuple[str, sqlite3.Row]]:
    """Find exact symbol definition matches in other modules (for R05 move detection)."""
    short = symbol.split("::")[-1].split(".")[-1]
    matches: list[tuple[str, sqlite3.Row]] = []
    for path, rows in sorted(symbol_nodes.items()):
        if path == exclude_path:
            continue
        for row in rows:
            if row["qualified_name"] == symbol or row["name"] == short:
                matches.append((path, row))
    return matches


def resolve_all(
    conn: sqlite3.Connection,
    project: Path | None,
    *,
    limit: int = MAX_EVENTS,
) -> dict[int, HistoricalResolution]:
    """Resolve historical integrity dimensions for recorded non-capture events."""
    if not _has_table(conn, "events"):
        return {}
    rows = conn.execute(
        """
        SELECT id, type, timestamp, source, repo, commit_sha, file, symbol, payload
        FROM events
        WHERE source != 'capture' OR json_extract(payload, '$.kind') = 'test_outcome'
        ORDER BY id DESC
        LIMIT ?
        """,
        (max(1, min(limit, MAX_EVENTS)),),
    ).fetchall()
    if not rows:
        return {}

    file_nodes, symbol_nodes = _load_file_nodes(conn)
    live_files = set(file_nodes)
    renames, recreations = _collect_git_history(project)
    superseded = episodic.superseded_map(conn)

    # Preload content snapshots (if table exists).
    snapshots: dict[int, sqlite3.Row] = {}
    if _has_table(conn, "event_snapshots"):
        for srow in conn.execute("SELECT event_id, digest, symbol, symbol_digest FROM event_snapshots"):
            snapshots[srow["event_id"]] = srow

    # Preload structural fragment hashes for exact content-digest relocation matching.
    hash_to_files: dict[str, list[str]] = defaultdict(list)
    if _has_table(conn, "structural_fragments"):
        for frow in conn.execute("SELECT file, source_hash FROM structural_fragments ORDER BY file"):
            fp = _norm_path(frow["file"])
            if fp and frow["source_hash"]:
                hash_to_files[frow["source_hash"]].append(fp)

    # Preload git evidence freshness per (commit, path).
    ev_by_event: dict[int, list[sqlite3.Row]] = defaultdict(list)
    git_keys: list[tuple[str, str]] = []
    if _has_table(conn, "event_evidence"):
        for erow in conn.execute("SELECT event_id, transcript_id, git_commit, git_path, reference FROM event_evidence"):
            ev_by_event[erow["event_id"]].append(erow)
            if erow["git_commit"] and erow["git_path"]:
                git_keys.append((erow["git_commit"], _norm_path(erow["git_path"]) or erow["git_path"]))
    for row in rows:
        p = _norm_path(row["file"])
        if row["commit_sha"] and p:
            git_keys.append((row["commit_sha"], p))
    git_objs = evidence.git_objects(project, git_keys) if git_keys else {}
    git_freshness = {k: evidence.freshness(project, k[1], v) for k, v in git_objs.items()}

    # First pass: resolve identity, freshness, verification, initial lifecycle.
    provisional: dict[int, dict[str, Any]] = {}
    for row in rows:
        eid = row["id"]
        try:
            payload = json.loads(row["payload"]) if row["payload"] else {}
        except (ValueError, TypeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        orig_path = _norm_path(row["file"])
        orig_symbol = row["symbol"].strip() if isinstance(row["symbol"], str) and row["symbol"].strip() else None
        status_raw = payload.get("status")
        verification = status_raw if status_raw in episodic.STATUSES else "unknown"
        sup_by = superseded.get(eid)
        lifecycle = "superseded" if sup_by is not None else ("active" if row["type"] == "decision" else "unknown")

        identity_status = "unknown"
        freshness_status = "unknown"
        resolved_path: str | None = None
        resolved_node_id: str | None = None
        relocation_evidence: str | None = None
        candidate_paths: list[str] = []
        notes: list[str] = []
        ref_kind: str | None = None

        snap = snapshots.get(eid)
        # Gather Git freshness hints if available.
        git_states: list[str] = []
        if row["commit_sha"] and orig_path:
            st = git_freshness.get((row["commit_sha"], orig_path))
            if st:
                git_states.append(st)
        for ev in ev_by_event.get(eid, ()):
            if ev["git_commit"] and ev["git_path"]:
                gp = _norm_path(ev["git_path"]) or ev["git_path"]
                st = git_freshness.get((ev["git_commit"], gp))
                if st:
                    git_states.append(st)

        if orig_path is None:
            # No file recorded; check if git evidence references a file.
            git_paths = sorted({
                _norm_path(ev["git_path"])
                for ev in ev_by_event.get(eid, ())
                if ev["git_path"] and _norm_path(ev["git_path"])
            })
            if len(git_paths) == 1:
                orig_path = git_paths[0]
            elif len(git_paths) > 1:
                identity_status = "unknown"
                candidate_paths = git_paths
                notes.append("Multiple git evidence paths recorded; no single primary file.")

        if orig_path is not None:
            if orig_path in live_files:
                # Path currently exists in structural graph.
                file_recreated = orig_path in recreations
                content_changed = False
                if snap is not None:
                    cur_data = _safe_read_file(project, orig_path)
                    if cur_data is not None:
                        cur_digest = _sha256_hex(cur_data)
                        if cur_digest == snap["digest"]:
                            freshness_status = "current"
                        elif snap["symbol_digest"] and orig_symbol:
                            sym_hash = core_freshness._symbol_hash(orig_path, cur_data, orig_symbol)
                            if sym_hash == snap["symbol_digest"]:
                                freshness_status = "current"
                            else:
                                freshness_status = "changed"
                                content_changed = True
                        else:
                            freshness_status = "changed"
                            content_changed = True
                    else:
                        freshness_status = "unknown"
                elif git_states:
                    if "stale" in git_states:
                        freshness_status = "changed"
                        content_changed = True
                    elif set(git_states) == {"current"}:
                        freshness_status = "current"

                if file_recreated and content_changed:
                    # R09: deleted and recreated different file at same path.
                    identity_status = "ambiguous"
                    resolved_path = orig_path
                    resolved_node_id = file_nodes[orig_path]
                    ref_kind = "unresolved_reference"
                    candidate_paths = [orig_path]
                    notes.append(
                        f"{orig_path} was deleted and recreated in Git history with different content; "
                        "same path does not confirm same logical entity."
                    )
                elif orig_symbol:
                    sym_node, sym_status = _match_symbol_node(orig_symbol, symbol_nodes.get(orig_path, []))
                    if sym_status == "exact" and sym_node is not None:
                        identity_status = "resolved"
                        resolved_path = orig_path
                        resolved_node_id = sym_node["id"]
                    elif sym_status == "ambiguous":
                        identity_status = "ambiguous"
                        resolved_path = orig_path
                        resolved_node_id = file_nodes[orig_path]
                        ref_kind = "unresolved_reference"
                        notes.append(f"Multiple symbols match '{orig_symbol}' in {orig_path}.")
                    else:
                        # Symbol missing in original file: check if moved to another module (R05).
                        other = _find_symbol_in_other_files(orig_symbol, orig_path, symbol_nodes)
                        if len(other) == 1:
                            new_p, new_node = other[0]
                            identity_status = "relocated"
                            resolved_path = new_p
                            resolved_node_id = new_node["id"]
                            relocation_evidence = f"unique_symbol_match:{orig_symbol}"
                            ref_kind = "relocated_entity"
                            notes.append(
                                f"Symbol '{orig_symbol}' no longer in {orig_path}; unique matching definition found in {new_p}."
                            )
                        elif len(other) > 1:
                            identity_status = "ambiguous"
                            candidate_paths = sorted({p for p, _ in other})
                            ref_kind = "unresolved_reference"
                            notes.append(
                                f"Symbol '{orig_symbol}' missing in {orig_path}; multiple candidate modules exist."
                            )
                        else:
                            identity_status = "missing"
                            resolved_path = orig_path
                            resolved_node_id = file_nodes[orig_path]
                            ref_kind = "deleted_entity"
                            notes.append(
                                f"Symbol '{orig_symbol}' not found in {orig_path} (renamed or removed without exact match)."
                            )
                        if freshness_status == "unknown":
                            freshness_status = "changed"
                else:
                    identity_status = "resolved"
                    resolved_path = orig_path
                    resolved_node_id = file_nodes[orig_path]
            else:
                # Original path does not exist in current graph_nodes.
                digest_candidates: list[str] = []
                if snap is not None:
                    for cand in hash_to_files.get(snap["digest"], ()):
                        if cand != orig_path and cand in live_files:
                            cdata = _safe_read_file(project, cand)
                            if cdata is not None and _sha256_hex(cdata) == snap["digest"]:
                                digest_candidates.append(cand)
                digest_candidates = sorted(set(digest_candidates))

                git_targets, git_steps = _follow_rename_chain(orig_path, renames, live_files)

                if len(digest_candidates) == 1:
                    target = digest_candidates[0]
                    identity_status = "relocated"
                    resolved_path = target
                    resolved_node_id = file_nodes[target]
                    relocation_evidence = f"content_digest:{snap['digest'][:12]}"
                    freshness_status = "current"
                    ref_kind = "relocated_entity"
                    if orig_symbol:
                        sn, ss = _match_symbol_node(orig_symbol, symbol_nodes.get(target, []))
                        if ss == "exact" and sn is not None:
                            resolved_node_id = sn["id"]
                    notes.append(f"Exact content digest match confirms relocation {orig_path} -> {target}.")
                elif len(digest_candidates) > 1:
                    # R14: multiple identical content candidates!
                    identity_status = "ambiguous"
                    candidate_paths = digest_candidates
                    freshness_status = "unknown"
                    ref_kind = "unresolved_reference"
                    notes.append(
                        f"Multiple files match recorded content digest for {orig_path}: {', '.join(digest_candidates)}."
                    )
                elif len(git_targets) == 1:
                    target = git_targets[0]
                    identity_status = "relocated"
                    resolved_path = target
                    resolved_node_id = file_nodes[target]
                    last_step = next((s for s in reversed(git_steps) if s[1] == target), git_steps[-1])
                    relocation_evidence = f"git_rename:{last_step[2][:12]}({last_step[3]}%)"
                    ref_kind = "relocated_entity"
                    # Check freshness via snapshot digest, else recorded Git blob vs target file, else Git similarity.
                    if snap is not None:
                        tdata = _safe_read_file(project, target)
                        if tdata is not None and _sha256_hex(tdata) == snap["digest"]:
                            freshness_status = "current"
                        elif tdata is not None:
                            freshness_status = "changed"
                    elif row["commit_sha"] and (row["commit_sha"], orig_path) in git_objs:
                        recorded_blob = git_objs[(row["commit_sha"], orig_path)][0]
                        tdata = _safe_read_file(project, target)
                        if recorded_blob is not None and tdata is not None:
                            algo = "sha1" if len(recorded_blob[0]) == 40 else "sha256"
                            blob_oid = hashlib.new(
                                algo, f"blob {len(tdata)}\0".encode("ascii") + tdata
                            ).hexdigest()
                            freshness_status = "current" if blob_oid == recorded_blob[0] else "changed"
                        elif last_step[3] == 100:
                            freshness_status = "current"
                        elif last_step[3] < 100:
                            freshness_status = "changed"
                    elif last_step[3] == 100 and not git_states:
                        freshness_status = "current"
                    elif last_step[3] < 100:
                        freshness_status = "changed"
                    if orig_symbol:
                        sn, ss = _match_symbol_node(orig_symbol, symbol_nodes.get(target, []))
                        if ss == "exact" and sn is not None:
                            resolved_node_id = sn["id"]
                        elif ss == "missing":
                            notes.append(f"File relocated to {target}, but symbol '{orig_symbol}' was not found there.")
                    notes.append(
                        f"Git rename history links {orig_path} -> {target} "
                        f"(commit {last_step[2][:12]}, {last_step[3]}% similarity)."
                    )
                elif len(git_targets) > 1:
                    identity_status = "ambiguous"
                    candidate_paths = git_targets
                    freshness_status = "unknown"
                    ref_kind = "unresolved_reference"
                    notes.append(f"Ambiguous Git rename targets from {orig_path}: {', '.join(git_targets)}.")
                else:
                    # Check if symbol exists uniquely in another module even without file rename.
                    if orig_symbol:
                        other = _find_symbol_in_other_files(orig_symbol, orig_path, symbol_nodes)
                        if len(other) == 1:
                            new_p, new_node = other[0]
                            identity_status = "ambiguous"
                            candidate_paths = [new_p]
                            freshness_status = "unknown"
                            ref_kind = "unresolved_reference"
                            notes.append(
                                f"Original file {orig_path} missing; candidate symbol '{orig_symbol}' found in {new_p} "
                                "(insufficient evidence to confirm file relocation)."
                            )
                        elif len(other) > 1:
                            identity_status = "ambiguous"
                            candidate_paths = sorted({p for p, _ in other})
                            freshness_status = "unknown"
                            ref_kind = "unresolved_reference"
                            notes.append(f"Original file {orig_path} missing; multiple symbol candidates exist.")
                        else:
                            identity_status = "missing"
                            freshness_status = "changed" if (snap is not None or git_states) else "unknown"
                            ref_kind = "deleted_entity"
                            notes.append(f"Recorded file {orig_path} no longer exists in the indexed project.")
                    else:
                        identity_status = "missing"
                        freshness_status = "changed" if (snap is not None or git_states) else "unknown"
                        ref_kind = "deleted_entity"
                        notes.append(f"Recorded file {orig_path} no longer exists in the indexed project.")

        provisional[eid] = {
            "event_id": eid,
            "event_type": row["type"],
            "source": row["source"],
            "payload": payload,
            "original_path": orig_path,
            "original_symbol": orig_symbol,
            "resolved_path": resolved_path,
            "resolved_node_id": resolved_node_id,
            "identity_status": identity_status,
            "freshness": freshness_status,
            "lifecycle": lifecycle,
            "verification": verification,
            "relocation_evidence": relocation_evidence,
            "candidate_paths": candidate_paths,
            "superseded_by": sup_by,
            "conflicts_with": [],
            "notes": notes,
            "reference_kind": ref_kind,
        }

    # Second pass: detect conflicting active decisions on same target scope (R12).
    active_decisions_by_scope: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in provisional.values():
        if item["event_type"] == "decision" and item["superseded_by"] is None:
            scope_path = item["resolved_path"] or item["original_path"]
            if scope_path:
                scope_sym = item["original_symbol"] or ""
                active_decisions_by_scope[(scope_path, scope_sym)].append(item)
        # Honor explicit conflicts_with list in payload if present.
        raw_conflicts = item["payload"].get("conflicts_with")
        if isinstance(raw_conflicts, list):
            for cid in raw_conflicts:
                if isinstance(cid, int) and cid in provisional and cid != item["event_id"]:
                    if cid not in item["conflicts_with"]:
                        item["conflicts_with"].append(cid)
                    if item["event_id"] not in provisional[cid]["conflicts_with"]:
                        provisional[cid]["conflicts_with"].append(item["event_id"])
                    item["lifecycle"] = "conflicting"
                    provisional[cid]["lifecycle"] = "conflicting"

    for scope_key, items in active_decisions_by_scope.items():
        if len(items) < 2:
            continue
        texts = set()
        for it in items:
            d = it["payload"].get("decision") or it["payload"].get("summary") or ""
            texts.add(str(d).strip().lower())
        if len(texts) > 1:
            ids = sorted(it["event_id"] for it in items)
            for it in items:
                others = [x for x in ids if x != it["event_id"]]
                for oid in others:
                    if oid not in it["conflicts_with"]:
                        it["conflicts_with"].append(oid)
                it["lifecycle"] = "conflicting"
                it["notes"].append(
                    f"Multiple active decisions target {scope_key[0]}"
                    + (f"::{scope_key[1]}" if scope_key[1] else "")
                    + " without an explicit supersession link."
                )

    results: dict[int, HistoricalResolution] = {}
    for eid, item in provisional.items():
        results[eid] = HistoricalResolution(
            event_id=eid,
            event_type=item["event_type"],
            source=item["source"],
            original_path=item["original_path"],
            original_symbol=item["original_symbol"],
            resolved_path=item["resolved_path"],
            resolved_node_id=item["resolved_node_id"],
            identity_status=item["identity_status"],
            freshness=item["freshness"],
            lifecycle=item["lifecycle"],
            verification=item["verification"],
            relocation_evidence=item["relocation_evidence"],
            candidate_paths=item["candidate_paths"],
            superseded_by=item["superseded_by"],
            conflicts_with=sorted(item["conflicts_with"]),
            notes=item["notes"],
            reference_kind=item["reference_kind"],
        )
    return results
