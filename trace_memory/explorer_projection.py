"""Unified, bounded, read-only v2 graph projection for TRACE Memory Explorer.

Projects existing canonical SQLite tables (graph_nodes, graph_edges, events,
event_evidence, transcript_messages metadata, and local Git metadata) into
typed, provenance-backed, sharded JSON artifacts without modifying TRACE's
memory store or exporting raw transcript bodies.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from memory import episodic, redact, task_library
from trace_memory import explorer_integrity

SCHEMA_VERSION = 2
MAX_EXPLORER_EVENTS = 1_500
MAX_EXPLORER_MESSAGES = 1_500
MAX_EXPLORER_COMMITS = 1_000
MAX_GIT_LOG_COMMITS = 250
MAX_CHANGED_FILES_PER_COMMIT = 40
GIT_PAGE_SIZE = 50
MAX_GLOBAL_FILES = 2_500

PRIVACY_WARNING = (
    "Historical metadata exported to an Obsidian vault may be synced to cloud "
    "services configured for that vault. Raw transcript contents and secrets are never exported."
)

_STRUCTURAL_EDGE_MAP = {
    "IMPORTS": "IMPORTS",
    "RE_EXPORTS": "IMPORTS",
    "CALLS": "CALLS",
    "REFERENCES": "REFERENCES",
    "EXTENDS": "INHERITS",
    "IMPLEMENTS": "IMPLEMENTS",
}

_STRUCTURAL_KINDS_ALLOWED = {
    "repository", "directory", "package", "file", "module", "namespace",
    "class", "interface", "function", "method", "symbol",
}

_GLOBAL_KINDS = {"repository", "directory", "package", "file", "module"}


def _shard_key(node_id: str) -> str:
    return hashlib.sha256(node_id.encode("utf-8", errors="replace")).hexdigest()[0]


def _stable_id(prefix: str, *parts: Any) -> str:
    digest = hashlib.sha256(
        json.dumps([prefix, *parts], ensure_ascii=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()[:16]
    return f"{prefix}:{digest}"


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _rtext(value: Any, limit: int = 240) -> str:
    if not isinstance(value, str):
        return ""
    return redact.redact_text(value)[:limit]


def _norm_path(path: str | None) -> str | None:
    if not path or not isinstance(path, str):
        return None
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned or None


def _event_node_kind(event_type: str, payload: dict[str, Any]) -> str:
    if payload.get("kind") == "test_outcome":
        return "test_outcome"
    if event_type == "attempt" and payload.get("outcome") in ("failed", "failure", "rejected"):
        return "rejected_approach"
    if event_type == "observation":
        sub = payload.get("kind")
        if sub in ("bug", "fix", "finding", "requirement", "constraint"):
            return str(sub)
        return "observation"
    if event_type in ("decision", "investigation", "attempt", "git_change"):
        return event_type
    return "engineering_event"


def _event_label(event_id: int, event_type: str, payload: dict[str, Any]) -> str:
    for key in ("summary", "decision", "finding", "title", "subject", "message", "description", "reason"):
        text = payload.get(key)
        if isinstance(text, str) and text.strip():
            return _rtext(text.strip(), 120)
    if payload.get("kind") == "test_outcome":
        outcome = _rtext(str(payload.get("outcome", "reported")), 40)
        return f"Test outcome: {outcome} (#{event_id})"
    return f"{event_type.replace('_', ' ').title()} #{event_id}"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _parse_git_log_output(
    raw: str,
    scope: task_library.GitScope,
) -> list[dict[str, Any]]:
    """Parse unit-separator-delimited `git log --name-status -M` output safely."""
    commits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush() -> None:
        if cur is None:
            return
        if scope.prefix and cur["_saw_outside"]:
            cur["subject"] = "Commit also changes paths outside this project"
            cur["author"] = ""
        cur.pop("_saw_outside", None)
        commits.append(cur)

    for line in raw.splitlines():
        if line.startswith("COMMIT:"):
            flush()
            header = line[7:].split("\x1f", 4)
            if len(header) < 5 or not task_library.is_commit(header[0].strip()):
                cur = None
                continue
            sha = header[0].strip()
            parents = [p for p in header[1].strip().split() if task_library.is_commit(p)]
            cdate = header[2].strip() or None
            author = _rtext(header[3].strip(), 80)
            subject = _rtext(header[4].strip(), 140) or f"Commit {sha[:12]}"
            cur = {
                "sha": sha,
                "parents": parents,
                "commitTime": cdate,
                "author": author,
                "subject": subject,
                "changes": [],
                "renames": [],
                "changedFileCount": 0,
                "renameCount": 0,
                "_saw_outside": False,
            }
            continue
        if cur is None or not line.strip():
            continue
        parts = line.split("\t")
        status_raw = parts[0].strip()
        if not status_raw:
            continue
        code = status_raw[0]
        if code in ("R", "C") and len(parts) >= 3:
            old_p = scope.project_path(parts[1])
            new_p = scope.project_path(parts[2])
            if (scope.prefix and (old_p is None or new_p is None)):
                cur["_saw_outside"] = True
            if new_p is None:
                continue
            try:
                pct = int(status_raw[1:]) if len(status_raw) > 1 else 100
            except ValueError:
                pct = 100
            cur["changedFileCount"] += 1
            if code == "R" and old_p is not None and old_p != new_p:
                cur["renameCount"] += 1
                if len(cur["renames"]) < MAX_CHANGED_FILES_PER_COMMIT:
                    cur["renames"].append({"oldPath": _norm_path(old_p) or old_p, "newPath": _norm_path(new_p) or new_p, "similarity": pct})
            if len(cur["changes"]) < MAX_CHANGED_FILES_PER_COMMIT:
                entry: dict[str, Any] = {"path": _norm_path(new_p) or new_p, "status": code}
                if old_p is not None:
                    entry["oldPath"] = _norm_path(old_p) or old_p
                    entry["similarity"] = pct
                cur["changes"].append(entry)
        elif len(parts) >= 2:
            rel_p = scope.project_path(parts[1])
            if rel_p is None:
                if scope.prefix:
                    cur["_saw_outside"] = True
                continue
            cur["changedFileCount"] += 1
            if len(cur["changes"]) < MAX_CHANGED_FILES_PER_COMMIT:
                cur["changes"].append({"path": _norm_path(rel_p) or rel_p, "status": code})
    flush()
    return commits


def _discover_git_history(
    project: Path | None,
    extra_shas: set[str] | None = None,
    *,
    max_commits: int = MAX_GIT_LOG_COMMITS,
) -> dict[str, Any]:
    """Discover bounded local Git commit history independently of SQLite events."""
    empty = {
        "available": False,
        "totalReachableCommits": 0,
        "commits": [],
        "truncated": False,
    }
    if project is None:
        return empty
    scope = task_library.git_scope(project)
    if scope is None:
        return empty

    total_reachable: int | None = None
    try:
        count_args = ["rev-list", "--count", "HEAD"]
        if scope.prefix:
            count_args.extend(["--", scope.prefix])
        raw_count = task_library.local_git(scope.root, *count_args).decode("ascii", errors="replace").strip()
        if raw_count.isdigit():
            total_reachable = int(raw_count)
    except (ValueError, OSError, RuntimeError):
        total_reachable = None

    commits: list[dict[str, Any]] = []
    seen_shas: set[str] = set()
    fmt = "--format=COMMIT:%H%x1f%P%x1f%cI%x1f%an%x1f%s"
    try:
        log_args = ["log", "--no-ext-diff", "--no-textconv", "--name-status", "-M", fmt, f"-n{max_commits}"]
        if scope.prefix:
            log_args.extend(["--", scope.prefix])
        raw_log = task_library.local_git(scope.root, *log_args).decode("utf-8", errors="replace")
        for item in _parse_git_log_output(raw_log, scope):
            if item["sha"] not in seen_shas:
                seen_shas.add(item["sha"])
                commits.append(item)
    except (ValueError, OSError, RuntimeError):
        pass

    # Include any older commits explicitly cited by recorded events/evidence.
    missing_extra = sorted(
        sha for sha in (extra_shas or set())
        if task_library.is_commit(sha) and sha not in seen_shas
    )
    if missing_extra:
        remaining = max(0, MAX_EXPLORER_COMMITS - len(commits))
        if remaining > 0:
            try:
                raw_extra = task_library.local_git(
                    scope.root, "show", "--no-ext-diff", "--no-textconv", "--name-status", "-M", fmt,
                    *missing_extra[:remaining],
                ).decode("utf-8", errors="replace")
                for item in _parse_git_log_output(raw_extra, scope):
                    if item["sha"] not in seen_shas:
                        seen_shas.add(item["sha"])
                        commits.append(item)
            except (ValueError, OSError, RuntimeError):
                pass

    # Guarantee referenced SHAs appear even if unreachable/missing in local Git.
    for sha in missing_extra:
        if sha not in seen_shas and len(commits) < MAX_EXPLORER_COMMITS:
            seen_shas.add(sha)
            commits.append({
                "sha": sha,
                "parents": [],
                "commitTime": None,
                "author": "",
                "subject": f"Commit {sha[:12]}",
                "changes": [],
                "renames": [],
                "changedFileCount": 0,
                "renameCount": 0,
                "_missing": True,
            })

    total_val = total_reachable if total_reachable is not None else len(commits)
    return {
        "available": bool(commits) or total_val > 0,
        "totalReachableCommits": max(total_val, len(commits)),
        "commits": commits,
        "truncated": bool(total_reachable is not None and total_reachable > len(commits)),
    }


def build_projection(
    conn: sqlite3.Connection,
    project: Path | None,
    project_name: str,
    project_key: str,
    *,
    include_history: bool = False,
) -> dict[str, str]:
    """Build all explorer-*.json files for a content-addressed snapshot bundle."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    truncated: dict[str, bool] = {
        "events": False,
        "messages": False,
        "commits": False,
        "globalFiles": False,
    }

    def add_node(node: dict[str, Any]) -> None:
        nid = node["id"]
        if nid not in nodes:
            nodes[nid] = node

    def add_edge(
        source: str,
        target: str,
        kind: str,
        layer: str,
        evidence_ref: str,
        resolution_status: str = "confirmed",
        timestamp: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if source not in nodes or target not in nodes:
            return
        eid = _stable_id("e", source, target, kind, evidence_ref)
        if eid in edges:
            return
        rec: dict[str, Any] = {
            "id": eid,
            "source": source,
            "target": target,
            "kind": kind,
            "layer": layer,
            "evidenceRef": _rtext(evidence_ref, 200),
            "resolutionStatus": resolution_status,
            "timestamp": timestamp,
        }
        if extra:
            rec.update(extra)
        edges[eid] = rec

    # ------------------------------------------------------------------
    # 1. Structural layer (from canonical graph_nodes / graph_edges)
    # ------------------------------------------------------------------
    file_node_by_path: dict[str, str] = {}
    node_to_file_node: dict[str, str] = {}
    parent_map: dict[str, str | None] = {}
    symbol_count_by_file: Counter[str] = Counter()

    struct_rows = conn.execute(
        "SELECT id, parent_id, kind, name, qualified_name, path, language, line, end_line "
        "FROM graph_nodes ORDER BY kind, name, path, line, id"
    ).fetchall()

    for row in struct_rows:
        kind = row["kind"] if row["kind"] in _STRUCTURAL_KINDS_ALLOWED else "symbol"
        path = _rtext(row["path"], 600)
        norm_p = _norm_path(row["path"])
        label = _rtext(project_name, 100) if row["id"] == "repository" else _rtext(row["name"], 180)
        openable = kind not in ("repository", "directory", "package") and path == row["path"]
        parent_map[row["id"]] = row["parent_id"]
        add_node({
            "id": row["id"],
            "layer": "structural",
            "kind": kind,
            "originalId": row["id"],
            "label": label,
            "path": path,
            "line": row["line"],
            "endLine": row["end_line"],
            "language": row["language"],
            "parentId": row["parent_id"],
            "timestamp": None,
            "provenance": "structural:graph_nodes",
            "freshness": "current",
            "identityStatus": "resolved",
            "lifecycle": "unknown",
            "verification": "observed",
            "availability": "available",
            "openable": openable,
            "projectId": project_key,
        })
        if kind in ("file", "module") and norm_p:
            if norm_p not in file_node_by_path or kind == "file":
                file_node_by_path[norm_p] = row["id"]

    # Map every structural node to its enclosing file node for global aggregation.
    for row in struct_rows:
        nid = row["id"]
        norm_p = _norm_path(row["path"])
        if norm_p and norm_p in file_node_by_path:
            node_to_file_node[nid] = file_node_by_path[norm_p]
            if row["kind"] not in _GLOBAL_KINDS:
                symbol_count_by_file[file_node_by_path[norm_p]] += 1

    # Containment edges.
    for row in struct_rows:
        if row["parent_id"]:
            add_edge(
                row["parent_id"],
                row["id"],
                "CONTAINS",
                "structural",
                f"graph_nodes:{row['id']}",
                "confirmed",
            )

    # Structural dependency / call / reference edges + file-level aggregation.
    file_agg: dict[tuple[str, str, str], int] = Counter()
    for erow in conn.execute(
        "SELECT id, source_id, target_id, kind, confidence, path, line, byte_column, label "
        "FROM graph_edges ORDER BY kind, path, line, byte_column, id"
    ):
        edge_kind = _STRUCTURAL_EDGE_MAP.get(erow["kind"], "REFERENCES")
        res_status = "confirmed" if erow["confidence"] == "explicit" else "resolved"
        loc = f"{_rtext(erow['path'], 400)}" + (f":{erow['line']}" if erow["line"] else "")
        add_edge(
            erow["source_id"],
            erow["target_id"],
            edge_kind,
            "structural",
            f"graph_edges:{loc}",
            res_status,
            extra={"confidence": erow["confidence"], "label": _rtext(erow["label"], 120)},
        )
        sf = node_to_file_node.get(erow["source_id"])
        tf = node_to_file_node.get(erow["target_id"])
        if sf and tf and sf != tf:
            file_agg[(sf, tf, edge_kind)] += 1

    # Per-file overlay counts for the global graph.
    file_events_count: Counter[str] = Counter()
    file_transcripts_count: Counter[str] = Counter()
    file_commits_count: Counter[str] = Counter()
    file_hist_refs_count: Counter[str] = Counter()
    file_flags: dict[str, set[str]] = defaultdict(set)

    timeline_entries: list[dict[str, Any]] = []
    unassigned_event_ids: list[str] = []
    unassigned_session_ids: list[str] = []
    sessions_seen: dict[str, dict[str, Any]] = {}
    commit_shas_needed: set[str] = set()
    commit_node_by_sha: dict[str, str] = {}
    commit_dates: dict[str, str] = {}
    git_history_index: list[dict[str, Any]] = []
    total_reachable_commits = 0

    # ------------------------------------------------------------------
    # 2. Episodic, Transcript, Git & Historical Reference layers (opt-in)
    # ------------------------------------------------------------------
    event_rows: list[sqlite3.Row] = []
    evidence_by_event: dict[int, list[sqlite3.Row]] = defaultdict(list)
    resolutions: dict[int, explorer_integrity.HistoricalResolution] = {}
    msg_meta: dict[int, sqlite3.Row] = {}

    if include_history:
        # 2a. Read episodic events & evidence references (if present).
        if _has_table(conn, "events"):
            resolutions = explorer_integrity.resolve_all(conn, project, limit=MAX_EXPLORER_EVENTS)
            event_rows = conn.execute(
                """
                SELECT id, type, timestamp, source, repo, commit_sha, file, symbol, payload
                FROM events
                WHERE source != 'capture' OR json_extract(payload, '$.kind') = 'test_outcome'
                ORDER BY id DESC
                LIMIT ?
                """,
                (MAX_EXPLORER_EVENTS + 1,),
            ).fetchall()
            if len(event_rows) > MAX_EXPLORER_EVENTS:
                truncated["events"] = True
                event_rows = event_rows[:MAX_EXPLORER_EVENTS]

            ev_ids = [r["id"] for r in event_rows]
            if ev_ids and _has_table(conn, "event_evidence"):
                has_ref_col = "reference" in {
                    col[1] for col in conn.execute("PRAGMA table_info(event_evidence)")
                }
                ref_expr = "reference" if has_ref_col else "NULL AS reference"
                markers = ",".join("?" for _ in ev_ids)
                for lrow in conn.execute(
                    f"SELECT event_id, transcript_id, git_commit, git_path, {ref_expr} "
                    f"FROM event_evidence WHERE event_id IN ({markers}) ORDER BY id",
                    tuple(ev_ids),
                ):
                    evidence_by_event[lrow["event_id"]].append(lrow)
                    if lrow["git_commit"]:
                        commit_shas_needed.add(lrow["git_commit"])

            for row in event_rows:
                if row["commit_sha"]:
                    commit_shas_needed.add(row["commit_sha"])

        # 2b. Collect transcript message metadata independently (NEVER raw content!).
        referenced_msg_ids: set[int] = set()
        for links in evidence_by_event.values():
            for lrow in links:
                if lrow["transcript_id"] is not None:
                    referenced_msg_ids.add(lrow["transcript_id"])

        if _has_table(conn, "transcript_messages"):
            if referenced_msg_ids:
                markers = ",".join("?" for _ in referenced_msg_ids)
                for mrow in conn.execute(
                    f"SELECT id, session_id, role, timestamp FROM transcript_messages WHERE id IN ({markers})",
                    tuple(sorted(referenced_msg_ids)),
                ):
                    msg_meta[mrow["id"]] = mrow
            recent_msgs = conn.execute(
                "SELECT id, session_id, role, timestamp FROM transcript_messages ORDER BY id DESC LIMIT ?",
                (MAX_EXPLORER_MESSAGES + 1,),
            ).fetchall()
            if len(recent_msgs) > MAX_EXPLORER_MESSAGES:
                truncated["messages"] = True
                recent_msgs = recent_msgs[:MAX_EXPLORER_MESSAGES]
            for mrow in recent_msgs:
                msg_meta.setdefault(mrow["id"], mrow)

        # 2c. Independent bounded Git history discovery (works even when SQLite memory is empty!).
        git_hist = _discover_git_history(project, extra_shas=commit_shas_needed)
        total_reachable_commits = git_hist["totalReachableCommits"]
        if git_hist["truncated"]:
            truncated["commits"] = True

        discovered_commits: list[dict[str, Any]] = git_hist["commits"]
        for order_idx, citem in enumerate(discovered_commits):
            sha = citem["sha"]
            cid = f"git:{sha[:16]}"
            commit_node_by_sha[sha] = cid
            cdate = citem["commitTime"]
            if cdate:
                commit_dates[sha] = cdate
            subj = citem["subject"]
            missing_flag = bool(citem.get("_missing"))
            add_node({
                "id": cid,
                "layer": "git",
                "kind": "git_commit",
                "originalId": sha,
                "shortSha": sha[:10],
                "label": subj,
                "author": citem["author"] or None,
                "parents": list(citem["parents"]),
                "changedFiles": list(citem["changes"]),
                "changedFileCount": citem["changedFileCount"],
                "renameCount": citem["renameCount"],
                "commitOrder": order_idx,
                "path": None,
                "line": None,
                "timestamp": cdate,
                "commitTime": cdate,
                "provenance": f"git:{sha[:12]}",
                "freshness": "unknown",
                "identityStatus": "unknown" if missing_flag else "resolved",
                "lifecycle": "unknown",
                "verification": "observed" if missing_flag else "verified",
                "availability": "missing" if missing_flag else "available",
                "openable": False,
                "projectId": project_key,
            })
            timeline_entries.append({
                "nodeId": cid,
                "layer": "git",
                "kind": "git_commit",
                "label": f"{sha[:8]} {subj}",
                "eventTime": None,
                "recordedTime": None,
                "commitTime": cdate,
                "sortTime": cdate,
                "sessionId": None,
            })
            git_history_index.append({
                "id": cid,
                "sha": sha,
                "shortSha": sha[:10],
                "label": subj,
                "author": citem["author"] or None,
                "commitTime": cdate,
                "parents": list(citem["parents"]),
                "changedFileCount": citem["changedFileCount"],
                "renameCount": citem["renameCount"],
            })

        # Wire commit parent-child edges, changed-file edges, and Git-backed rename nodes.
        for citem in discovered_commits:
            sha = citem["sha"]
            cid = commit_node_by_sha[sha]
            cdate = citem["commitTime"]
            for parent_sha in citem["parents"]:
                pid = commit_node_by_sha.get(parent_sha)
                if pid:
                    add_edge(
                        cid,
                        pid,
                        "PARENT_OF",
                        "git",
                        f"git:parent:{parent_sha[:12]}",
                        "confirmed",
                        cdate,
                    )
            for ch in citem["changes"]:
                fnode = file_node_by_path.get(ch["path"])
                if fnode:
                    add_edge(
                        fnode,
                        cid,
                        "MODIFIED_BY",
                        "git",
                        f"git:{sha[:12]}:{ch['path']}",
                        "confirmed",
                        cdate,
                        {"changeType": ch["status"]},
                    )
                    file_commits_count[fnode] += 1
            for ren in citem["renames"]:
                old_p = ren["oldPath"]
                new_p = ren["newPath"]
                if old_p in file_node_by_path:
                    continue
                target_fnode = file_node_by_path.get(new_p)
                if not target_fnode:
                    continue
                hr_id = _stable_id("hist", "relocated_entity", old_p, "")
                ev_ref = f"git_rename:{sha[:12]}({ren['similarity']}%)"
                add_node({
                    "id": hr_id,
                    "layer": "historical",
                    "kind": "relocated_entity",
                    "originalId": old_p,
                    "label": old_p,
                    "path": _rtext(old_p, 600),
                    "originalPath": _rtext(old_p, 600),
                    "resolvedPath": _rtext(new_p, 600),
                    "candidatePaths": [],
                    "line": None,
                    "timestamp": cdate,
                    "commitTime": cdate,
                    "provenance": ev_ref,
                    "freshness": "current" if ren["similarity"] == 100 else "changed",
                    "identityStatus": "relocated",
                    "lifecycle": "unknown",
                    "verification": "verified",
                    "relocationEvidence": ev_ref,
                    "notes": [f"Git rename in {sha[:10]}: {old_p} -> {new_p} ({ren['similarity']}% similarity)."],
                    "availability": "available",
                    "openable": False,
                    "projectId": project_key,
                })
                add_edge(cid, hr_id, "RECORDED_FOR", "historical", ev_ref, "confirmed", cdate)
                add_edge(hr_id, target_fnode, "RELOCATED_TO", "historical", ev_ref, "relocated", cdate, {"isInferred": True})
                file_hist_refs_count[target_fnode] += 1
                file_flags[target_fnode].add("relocated")

        # Build transcript session & message nodes (metadata only, ZERO content).
        msg_linked_to_event: set[int] = set()
        for links in evidence_by_event.values():
            for lrow in links:
                if lrow["transcript_id"] is not None:
                    msg_linked_to_event.add(lrow["transcript_id"])

        for mid, mrow in sorted(msg_meta.items()):
            sid_raw = _rtext(mrow["session_id"], 120) or "unknown"
            sid = _stable_id("session", sid_raw)
            if sid not in sessions_seen:
                sessions_seen[sid] = {
                    "id": sid,
                    "sessionId": sid_raw,
                    "messageCount": 0,
                    "firstTime": mrow["timestamp"],
                    "lastTime": mrow["timestamp"],
                    "linkedToEvent": False,
                }
                add_node({
                    "id": sid,
                    "layer": "transcript",
                    "kind": "session",
                    "originalId": sid_raw,
                    "label": f"Session {sid_raw[:28]}",
                    "path": None,
                    "line": None,
                    "timestamp": mrow["timestamp"],
                    "recordedTime": mrow["timestamp"],
                    "provenance": "transcript_messages",
                    "freshness": "unknown",
                    "identityStatus": "resolved",
                    "lifecycle": "unknown",
                    "verification": "observed",
                    "availability": "available",
                    "openable": False,
                    "projectId": project_key,
                })
            srec = sessions_seen[sid]
            srec["messageCount"] += 1
            if mrow["timestamp"]:
                if not srec["firstTime"] or mrow["timestamp"] < srec["firstTime"]:
                    srec["firstTime"] = mrow["timestamp"]
                if not srec["lastTime"] or mrow["timestamp"] > srec["lastTime"]:
                    srec["lastTime"] = mrow["timestamp"]
            if mid in msg_linked_to_event:
                srec["linkedToEvent"] = True

            # Export metadata-only nodes for messages that support events (keeps graph focused & private).
            if mid in msg_linked_to_event:
                mnid = f"msg:{mid}"
                role = _rtext(mrow["role"], 32) or "message"
                add_node({
                    "id": mnid,
                    "layer": "transcript",
                    "kind": "transcript_message",
                    "originalId": str(mid),
                    "label": f"{role.title()} message #{mid}",
                    "sessionId": sid_raw,
                    "role": role,
                    "path": None,
                    "line": None,
                    "timestamp": mrow["timestamp"],
                    "recordedTime": mrow["timestamp"],
                    "provenance": f"transcript_messages:{mid}",
                    "freshness": "unknown",
                    "identityStatus": "resolved",
                    "lifecycle": "unknown",
                    "verification": "observed",
                    "availability": "available",
                    "openable": False,
                    "projectId": project_key,
                    "contentExported": False,
                })
                add_edge(
                    mnid,
                    sid,
                    "BELONGS_TO_SESSION",
                    "transcript",
                    f"transcript_messages:{mid}",
                    "confirmed",
                    mrow["timestamp"],
                )
                timeline_entries.append({
                    "nodeId": mnid,
                    "layer": "transcript",
                    "kind": "transcript_message",
                    "label": f"{role.title()} message #{mid}",
                    "eventTime": None,
                    "recordedTime": mrow["timestamp"],
                    "commitTime": None,
                    "sortTime": mrow["timestamp"],
                    "sessionId": sid_raw,
                })

        for sid, srec in sorted(sessions_seen.items()):
            nodes[sid]["messageCount"] = srec["messageCount"]
            nodes[sid]["firstTime"] = srec["firstTime"]
            nodes[sid]["lastTime"] = srec["lastTime"]
            if not srec["linkedToEvent"]:
                unassigned_session_ids.append(sid)

        # Build episodic event nodes + historical reference nodes.
        superseded_map = episodic.superseded_map(conn) if event_rows else {}
        event_node_ids_present: set[int] = set()
        for row in event_rows:
            eid = row["id"]
            event_node_ids_present.add(eid)
            try:
                payload = json.loads(row["payload"]) if row["payload"] else {}
            except (ValueError, TypeError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}

            res = resolutions.get(eid)
            nkind = _event_node_kind(row["type"], payload)
            label = _event_label(eid, row["type"], payload)
            ev_nid = f"ev:{eid}"
            ts = row["timestamp"] or None
            orig_p = res.original_path if res else _norm_path(row["file"])
            resolved_p = res.resolved_path if res else None
            ident_status = res.identity_status if res else "unknown"
            fresh_status = res.freshness if res else "unknown"
            life_status = res.lifecycle if res else ("superseded" if eid in superseded_map else "unknown")
            ver_status = res.verification if res else "unknown"

            # Determine event time vs recorded time honestly.
            event_time = payload.get("event_time") if isinstance(payload.get("event_time"), str) else None
            recorded_time = ts
            commit_time = commit_dates.get(row["commit_sha"]) if row["commit_sha"] else None

            add_node({
                "id": ev_nid,
                "layer": "episodic",
                "kind": nkind,
                "eventType": row["type"],
                "originalId": str(eid),
                "label": label,
                "path": _rtext(resolved_p or orig_p, 600) if (resolved_p or orig_p) else None,
                "originalPath": _rtext(orig_p, 600) if orig_p else None,
                "resolvedPath": _rtext(resolved_p, 600) if resolved_p else None,
                "originalSymbol": _rtext(res.original_symbol, 200) if (res and res.original_symbol) else None,
                "line": None,
                "timestamp": ts,
                "eventTime": event_time,
                "recordedTime": recorded_time,
                "commitTime": commit_time,
                "source": row["source"],
                "provenance": f"events:{eid}",
                "freshness": fresh_status,
                "identityStatus": ident_status,
                "lifecycle": life_status,
                "verification": ver_status,
                "relocationEvidence": _rtext(res.relocation_evidence, 200) if (res and res.relocation_evidence) else None,
                "candidatePaths": [_rtext(p, 400) for p in (res.candidate_paths if res else ())],
                "supersededBy": superseded_map.get(eid),
                "conflictsWith": list(res.conflicts_with) if res else [],
                "notes": [_rtext(n, 240) for n in (res.notes if res else ())],
                "availability": "available",
                "openable": False,
                "projectId": project_key,
                "command": f"trace graph --event {eid}",
                "isInferred": False,
            })

            timeline_entries.append({
                "nodeId": ev_nid,
                "layer": "episodic",
                "kind": nkind,
                "label": label,
                "eventTime": event_time,
                "recordedTime": recorded_time,
                "commitTime": commit_time,
                "sortTime": event_time or recorded_time or commit_time,
                "sessionId": None,
            })

            attached_to_structure = False
            # Attach event to structural entity or historical reference node.
            if res and res.resolved_node_id and res.resolved_node_id in nodes:
                rel_kind = "TESTS" if nkind == "test_outcome" else ("AFFECTS" if row["type"] in ("decision", "attempt") else "RECORDED_FOR")
                res_status = "relocated" if ident_status == "relocated" else ("ambiguous" if ident_status == "ambiguous" else "confirmed")
                add_edge(
                    ev_nid,
                    res.resolved_node_id,
                    rel_kind,
                    "episodic",
                    f"events:{eid}",
                    res_status,
                    ts,
                    {"isInferred": ident_status == "relocated"},
                )
                attached_to_structure = True
                fnode = node_to_file_node.get(res.resolved_node_id)
                if fnode:
                    file_events_count[fnode] += 1
                    if life_status == "conflicting":
                        file_flags[fnode].add("conflict")
                    if life_status == "superseded":
                        file_flags[fnode].add("superseded")
                    if fresh_status == "changed":
                        file_flags[fnode].add("changed")

            # Historical reference node for deleted, relocated, or ambiguous references.
            if res and res.reference_kind and orig_p:
                hr_id = _stable_id("hist", res.reference_kind, orig_p, res.original_symbol or "")
                add_node({
                    "id": hr_id,
                    "layer": "historical",
                    "kind": res.reference_kind,
                    "originalId": orig_p,
                    "label": (
                        f"{orig_p}::{res.original_symbol}" if res.original_symbol else orig_p
                    ),
                    "path": _rtext(orig_p, 600),
                    "originalPath": _rtext(orig_p, 600),
                    "resolvedPath": _rtext(resolved_p, 600) if resolved_p else None,
                    "candidatePaths": [_rtext(p, 400) for p in res.candidate_paths],
                    "line": None,
                    "timestamp": ts,
                    "provenance": res.relocation_evidence or f"events:{eid}",
                    "freshness": fresh_status,
                    "identityStatus": ident_status,
                    "lifecycle": life_status,
                    "verification": ver_status,
                    "notes": [_rtext(n, 240) for n in res.notes],
                    "availability": "missing" if res.reference_kind == "deleted_entity" else "available",
                    "openable": False,
                    "projectId": project_key,
                })
                add_edge(
                    ev_nid,
                    hr_id,
                    "RECORDED_FOR",
                    "historical",
                    f"events:{eid}",
                    ident_status,
                    ts,
                )
                if res.reference_kind == "relocated_entity" and res.resolved_node_id and res.resolved_node_id in nodes:
                    add_edge(
                        hr_id,
                        res.resolved_node_id,
                        "RELOCATED_TO",
                        "historical",
                        res.relocation_evidence or f"events:{eid}",
                        "relocated",
                        ts,
                        {"isInferred": True},
                    )
                    fnode = node_to_file_node.get(res.resolved_node_id)
                    if fnode:
                        file_hist_refs_count[fnode] += 1
                        file_flags[fnode].add("relocated")
                elif res.reference_kind == "unresolved_reference":
                    for cand in res.candidate_paths:
                        cand_nid = file_node_by_path.get(cand)
                        if cand_nid:
                            add_edge(
                                hr_id,
                                cand_nid,
                                "REFERENCES",
                                "historical",
                                f"events:{eid}",
                                "ambiguous",
                                ts,
                                {"isInferred": True},
                            )
                            file_hist_refs_count[cand_nid] += 1
                            file_flags[cand_nid].add("ambiguous")
                elif res.reference_kind == "deleted_entity" and res.resolved_node_id:
                    fnode = node_to_file_node.get(res.resolved_node_id)
                    if fnode:
                        file_hist_refs_count[fnode] += 1
                attached_to_structure = True if (res.resolved_node_id or res.reference_kind) else attached_to_structure

            if not attached_to_structure:
                unassigned_event_ids.append(ev_nid)

            # Link commit_sha directly on event.
            if row["commit_sha"] and row["commit_sha"] in commit_node_by_sha:
                cnid = commit_node_by_sha[row["commit_sha"]]
                add_edge(
                    ev_nid,
                    cnid,
                    "SUPPORTED_BY",
                    "git",
                    f"events:{eid}:commit_sha",
                    "confirmed",
                    commit_time or ts,
                )
                if res and res.resolved_node_id:
                    fnode = node_to_file_node.get(res.resolved_node_id)
                    if fnode:
                        add_edge(fnode, cnid, "MODIFIED_BY", "git", f"events:{eid}:commit_sha", "confirmed", commit_time)
                        file_commits_count[fnode] += 1

            # Link explicit event_evidence rows.
            for lrow in evidence_by_event.get(eid, ()):
                ev_ref = lrow["reference"] if "reference" in lrow.keys() else None
                if lrow["transcript_id"] is not None:
                    mnid = f"msg:{lrow['transcript_id']}"
                    if mnid in nodes:
                        add_edge(
                            ev_nid,
                            mnid,
                            "SUPPORTED_BY",
                            "transcript",
                            ev_ref or f"transcript_messages:{lrow['transcript_id']}",
                            "confirmed",
                            nodes[mnid].get("timestamp"),
                            {"evidenceReference": ev_ref, "command": f"trace evidence {ev_ref}" if ev_ref else None},
                        )
                        if res and res.resolved_node_id:
                            fnode = node_to_file_node.get(res.resolved_node_id)
                            if fnode:
                                file_transcripts_count[fnode] += 1
                elif lrow["git_commit"] and lrow["git_commit"] in commit_node_by_sha:
                    cnid = commit_node_by_sha[lrow["git_commit"]]
                    add_edge(
                        ev_nid,
                        cnid,
                        "SUPPORTED_BY",
                        "git",
                        ev_ref or f"git:{lrow['git_commit'][:12]}",
                        "confirmed",
                        commit_dates.get(lrow["git_commit"]),
                        {"evidenceReference": ev_ref, "command": f"trace evidence {ev_ref}" if ev_ref else None},
                    )
                    gp = _norm_path(lrow["git_path"])
                    fnode = file_node_by_path.get(gp) if gp else None
                    if fnode:
                        add_edge(
                            fnode,
                            cnid,
                            "MODIFIED_BY",
                            "git",
                            ev_ref or f"git:{lrow['git_commit'][:12]}",
                            "confirmed",
                            commit_dates.get(lrow["git_commit"]),
                        )
                        file_commits_count[fnode] += 1

        # Supersession & conflict edges between episodic events.
        for row in event_rows:
            eid = row["id"]
            sup_by = superseded_map.get(eid)
            if sup_by is not None and sup_by in event_node_ids_present:
                add_edge(
                    f"ev:{sup_by}",
                    f"ev:{eid}",
                    "SUPERSEDES",
                    "episodic",
                    f"events:{sup_by}:supersedes",
                    "confirmed",
                    nodes[f"ev:{sup_by}"].get("timestamp"),
                )
            res = resolutions.get(eid)
            if res:
                for cid in res.conflicts_with:
                    if cid in event_node_ids_present and eid < cid:
                        add_edge(
                            f"ev:{eid}",
                            f"ev:{cid}",
                            "CONFLICTS_WITH",
                            "episodic",
                            f"integrity:conflict:{eid}:{cid}",
                            "ambiguous",
                            nodes[f"ev:{eid}"].get("timestamp"),
                            {"isInferred": True},
                        )

    # ------------------------------------------------------------------
    # 3. Build sharded node & edge payloads (bounded reads)
    # ------------------------------------------------------------------
    node_shards: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for nid, node in nodes.items():
        node_shards[_shard_key(nid)][nid] = node

    # Index incident edges by BOTH source and target shard so expanding any node loads 1 edge shard.
    edge_shards: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for edge in edges.values():
        sk = _shard_key(edge["source"])
        tk = _shard_key(edge["target"])
        edge_shards[sk][edge["source"]].append({**edge, "dir": "out"})
        if tk != sk or edge["target"] != edge["source"]:
            edge_shards[tk][edge["target"]].append({**edge, "dir": "in"})
        else:
            edge_shards[tk][edge["target"]].append({**edge, "dir": "in"})

    # Global graph: deduplicated repository + directory cluster anchors + unique files.
    # Eliminates duplicate file+module pairs while preserving real CONTAINS & dependency edges.
    global_nodes: list[dict[str, Any]] = []
    global_edges: list[dict[str, Any]] = []
    global_ids: set[str] = set()

    # Select canonical unique file nodes (prefer 'file' over 'module' per path).
    unique_file_ids = list(dict.fromkeys(file_node_by_path.values()))
    file_only_nodes = [nodes[nid] for nid in unique_file_ids if nid in nodes]
    if len(file_only_nodes) > MAX_GLOBAL_FILES:
        truncated["globalFiles"] = True
        file_only_nodes = sorted(
            file_only_nodes,
            key=lambda n: -(file_events_count[n["id"]] + file_commits_count[n["id"]] + symbol_count_by_file[n["id"]]),
        )[:MAX_GLOBAL_FILES]
    selected_file_ids = {n["id"] for n in file_only_nodes}

    # Include repository anchor and ancestor directory/package anchors for selected files.
    anchor_ids: set[str] = set()
    if "repository" in nodes:
        anchor_ids.add("repository")
    for fn in file_only_nodes:
        cur_p = fn.get("parentId")
        hops = 0
        while cur_p and cur_p in nodes and hops < 12:
            pn = nodes[cur_p]
            if pn["kind"] in ("repository", "directory", "package"):
                anchor_ids.add(cur_p)
            cur_p = pn.get("parentId")
            hops += 1

    # Compute connectivity degree on the global graph.
    global_degree: Counter[str] = Counter()
    pending_global_edges: list[dict[str, Any]] = []
    # Real containment edges between anchors and files.
    for nid in sorted(anchor_ids | selected_file_ids):
        pid = nodes[nid].get("parentId")
        if pid and pid in anchor_ids and nid != pid:
            global_degree[pid] += 1
            global_degree[nid] += 1
            pending_global_edges.append({
                "id": _stable_id("ge", pid, nid, "CONTAINS"),
                "source": pid,
                "target": nid,
                "kind": "CONTAINS",
                "layer": "structural",
                "weight": 1,
                "evidenceRef": f"graph_nodes:{nid}",
                "resolutionStatus": "confirmed",
            })

    # Aggregated file-to-file dependency edges.
    for (sf, tf, kind), weight in sorted(file_agg.items()):
        if sf in selected_file_ids and tf in selected_file_ids:
            global_degree[sf] += 1
            global_degree[tf] += 1
            pending_global_edges.append({
                "id": _stable_id("ge", sf, tf, kind),
                "source": sf,
                "target": tf,
                "kind": kind,
                "layer": "structural",
                "weight": weight,
                "evidenceRef": f"aggregated:{weight}",
                "resolutionStatus": "resolved",
            })

    def _dir_group(n: dict[str, Any]) -> str:
        p = _norm_path(n.get("path"))
        if not p or p == ".":
            return "."
        if n["kind"] in ("repository", "directory", "package"):
            return p
        parts = p.split("/")
        return "/".join(parts[:-1]) if len(parts) > 1 else "."

    for aid in sorted(anchor_ids):
        an = nodes[aid]
        global_ids.add(aid)
        global_nodes.append({
            **an,
            "dirGroup": _dir_group(an),
            "degree": global_degree[aid],
            "counts": {
                "symbols": 0,
                "events": 0,
                "transcripts": 0,
                "commits": 0,
                "historicalRefs": 0,
            },
            "flags": [],
        })

    for n in file_only_nodes:
        nid = n["id"]
        global_ids.add(nid)
        global_nodes.append({
            **n,
            "dirGroup": _dir_group(n),
            "degree": global_degree[nid],
            "counts": {
                "symbols": symbol_count_by_file[nid],
                "events": file_events_count[nid],
                "transcripts": file_transcripts_count[nid],
                "commits": file_commits_count[nid],
                "historicalRefs": file_hist_refs_count[nid],
            },
            "flags": sorted(file_flags.get(nid, ())),
        })

    global_edges = pending_global_edges

    # Sort timeline entries chronologically (unknown timestamps placed last).
    timeline_entries.sort(key=lambda item: (item["sortTime"] is None, item["sortTime"] or "", item["nodeId"]))

    layer_counts = Counter(n["layer"] for n in nodes.values())
    kind_counts = Counter(n["kind"] for n in nodes.values())
    status_counts = Counter(
        n["lifecycle"] for n in nodes.values() if n["layer"] == "episodic" and n["lifecycle"] != "unknown"
    )
    known_times = [t["sortTime"] for t in timeline_entries if t["sortTime"]]

    # Search index summary across ALL layers (compact).
    search_index = [
        {
            "id": n["id"],
            "layer": n["layer"],
            "kind": n["kind"],
            "label": n["label"],
            "path": n.get("path"),
            "line": n.get("line"),
            "freshness": n.get("freshness"),
            "lifecycle": n.get("lifecycle"),
            "identityStatus": n.get("identityStatus"),
            "shard": _shard_key(n["id"]),
        }
        for n in sorted(nodes.values(), key=lambda x: (x["layer"], x["kind"], x["label"], x["id"]))
    ]

    meta = {
        "schemaVersion": SCHEMA_VERSION,
        "projectName": _rtext(project_name, 100),
        "projectKey": project_key,
        "includeHistory": include_history,
        "nodeCount": len(nodes),
        "edgeCount": len(edges),
        "globalNodeCount": len(global_nodes),
        "globalEdgeCount": len(global_edges),
        "fileCount": len(file_only_nodes),
        "directoryCount": len(anchor_ids) - (1 if "repository" in anchor_ids else 0),
        "totalReachableCommits": total_reachable_commits,
        "exportedGitCommits": len(git_history_index),
        "layerCounts": dict(sorted(layer_counts.items())),
        "kindCounts": dict(sorted(kind_counts.items())),
        "lifecycleCounts": dict(sorted(status_counts.items())),
        "nodeShards": sorted(node_shards),
        "edgeShards": sorted(edge_shards),
        "unassignedEventCount": len(unassigned_event_ids),
        "unassignedSessionCount": len(unassigned_session_ids),
        "timeRange": {
            "earliest": known_times[0] if known_times else None,
            "latest": known_times[-1] if known_times else None,
        },
        "sessions": sorted({s["sessionId"] for s in sessions_seen.values()}),
        "truncated": truncated,
        "privacyWarning": PRIVACY_WARNING if include_history else None,
    }

    git_history_payload = {
        "totalReachableCommits": total_reachable_commits,
        "exportedCommits": len(git_history_index),
        "pageSize": GIT_PAGE_SIZE,
        "truncated": truncated["commits"],
        "commits": git_history_index,
    }

    output: dict[str, str] = {
        "explorer-meta.json": _json(redact.redact_value(meta)),
        "explorer-global.json": _json(redact.redact_value({"nodes": global_nodes, "edges": global_edges})),
        "explorer-git-history.json": _json(redact.redact_value(git_history_payload)),
        "explorer-timeline.json": _json(redact.redact_value(timeline_entries)),
        "explorer-unassigned.json": _json(redact.redact_value({
            "events": unassigned_event_ids,
            "sessions": unassigned_session_ids,
        })),
        "explorer-search.json": _json(redact.redact_value(search_index)),
    }
    for sk, data in sorted(node_shards.items()):
        output[f"explorer-nodes-{sk}.json"] = _json(redact.redact_value(data))
    for sk, data in sorted(edge_shards.items()):
        output[f"explorer-edges-{sk}.json"] = _json(redact.redact_value(dict(data)))
    return output
