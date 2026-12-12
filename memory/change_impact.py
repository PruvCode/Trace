"""Trace bounded, static dependency paths into an indexed change."""

from __future__ import annotations

from collections import deque
from pathlib import PurePosixPath

from memory import entity_graph, store
from memory.web_structure import JS_SUFFIXES, TS_SUFFIXES

MAX_DEPTH = 5
MAX_SEEDS = 256
MAX_EDGES = 2048


def _is_test(path: str) -> bool:
    file = PurePosixPath(path.lower())
    if file.suffix == ".py":
        return file.stem == "test" or file.stem.startswith("test_") or file.stem.endswith("_test")
    if file.suffix in (*JS_SUFFIXES, *TS_SUFFIXES):
        return file.stem.endswith((".test", ".spec")) or any(
            part in {"test", "tests", "__tests__"} for part in file.parts[:-1]
        )
    return False


def _targets(conn, selector: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM graph_nodes WHERE id=? OR (kind='file' AND path=?) LIMIT 2",
        (selector, selector.replace("\\", "/")),
    ).fetchall()
    if not rows:
        rows = entity_graph.exact_nodes(conn, selector, limit=11)
    return [dict(row) for row in rows]


def query(conn, selector: str, depth: int = 2, limit: int = 10) -> dict:
    if not 1 <= depth <= MAX_DEPTH:
        raise ValueError(f"impact depth must be between 1 and {MAX_DEPTH}")
    selector = selector.strip()
    if not selector or len(selector) > 1024:
        raise ValueError("impact target must be a node ID, name or repository-relative path (up to 1024 characters)")
    limit = store.clamp_limit(limit)
    stamp = store.get_structural_fingerprint(conn)
    result = {"index_generation": stamp["file_mtimes"] if stamp else None, "revision_kind": "working-tree",
              "depth": depth, "limit": limit, "affected": [], "truncated": False}
    matches = _targets(conn, selector)
    if len(matches) != 1:
        return {**result, "status": "ambiguous" if matches else "not_found", "matches": matches[:10],
                "truncated": len(matches) > 10}
    target = matches[0]
    if target["kind"] == "file":
        seeds = [row[0] for row in conn.execute(
            "SELECT id FROM graph_nodes WHERE path=? AND (kind='module' OR line IS NOT NULL) "
            "ORDER BY kind != 'module', line, id LIMIT ?", (target["path"], MAX_SEEDS + 1),
        )]
        if not seeds:
            return {**result, "status": "not_indexed", "target": target}
    elif target["kind"] in entity_graph.CONTAINERS - {"package"}:
        return {**result, "status": "not_indexed", "target": target}
    else:
        seeds = [target["id"]]

    result.update(status="ok", target=target, truncated=len(seeds) > MAX_SEEDS)
    seen = set(seeds)
    frontier = deque((node_id, ()) for node_id in seeds[:MAX_SEEDS])
    reported = {target["path"]}
    remaining = MAX_EDGES
    while frontier:
        node_id, chain = frontier.popleft()
        rows = conn.execute(
            "SELECT e.*, n.path AS source_path, n.qualified_name AS source_name FROM graph_edges e "
            "JOIN graph_nodes n ON n.id=e.source_id WHERE e.target_id=? "
            "AND e.kind IN ('CALLS', 'IMPORTS', 'RE_EXPORTS', 'REFERENCES', 'EXTENDS', 'IMPLEMENTS', 'DEPENDS_ON') "
            "ORDER BY e.kind, e.path, e.line, e.byte_column, e.id LIMIT ?", (node_id, remaining + 1),
        ).fetchall()
        for row in rows[:remaining]:
            edge = dict(row)
            dependent = edge["source_id"]
            if dependent in seen:
                continue
            seen.add(dependent)
            route = (*chain, edge)
            if len(route) < depth:
                frontier.append((dependent, route))
            path = edge["source_path"]
            if path in reported:
                continue
            if len(result["affected"]) == limit:
                result["truncated"] = True
                return result
            reported.add(path)
            result["affected"].append({"path": path, "is_test": _is_test(path), "distance": len(route),
                                       "via": list(reversed(route))})
        if len(rows) > remaining:
            result["truncated"] = True
            return result
        remaining -= len(rows)
    return result


def cycles(conn, limit=10):
    """Iterative Kosaraju traversal over resolved inter-file imports and re-exports."""
    limit = store.clamp_limit(limit)
    forward, reverse = {}, {}
    for src, dst in conn.execute("""
        SELECT DISTINCT s.path,t.path FROM graph_edges e
        JOIN graph_nodes s ON s.id=e.source_id JOIN graph_nodes t ON t.id=e.target_id
        WHERE e.kind IN ('IMPORTS','RE_EXPORTS') AND s.path<>t.path
    """):
        forward.setdefault(src, []).append(dst)
        reverse.setdefault(dst, []).append(src)
    seen, order = set(), []
    for start in forward:
        stack = [(start, False)]
        while stack:
            node, completed = stack.pop()
            if completed:
                order.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((child, False) for child in forward.get(node, ()))
    groups = []
    for start in reversed(order):
        if start not in seen:
            continue
        members, pending = [], [start]
        while pending:
            node = pending.pop()
            if node in seen:
                seen.remove(node)
                members.append(node)
                pending.extend(reverse.get(node, ()))
        if len(members) > 1:
            groups.append(sorted(members))
    groups.sort()
    return {"groups": [g[:100] for g in groups[:limit]], "total": len(groups),
            "truncated": len(groups) > limit or any(len(g) > 100 for g in groups[:limit])}
