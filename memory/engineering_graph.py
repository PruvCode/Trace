"""Bounded, task-aware multi-hop traversal over the existing structural graph.

Extends (never replaces) ``graph_edges``: every returned hop carries its
source file/line and the edge confidence recorded at index time. High-degree
hubs are suppressed beyond the first hop so utility functions cannot flood
the candidate pool.
"""

from __future__ import annotations

from memory import file_index

RELATIONS = ("CALLS", "REFERENCES", "EXTENDS", "IMPLEMENTS", "IMPORTS", "RE_EXPORTS", "DEPENDS_ON")
_HUB_DEGREE = 80


def _degree(conn, node_id) -> int:
    row = conn.execute(
        "SELECT (SELECT COUNT(*) FROM graph_edges WHERE source_id=?) "
        "+ (SELECT COUNT(*) FROM graph_edges WHERE target_id=?)",
        (node_id, node_id),
    ).fetchone()
    return row[0] if row else 0


def expand(conn, seed_ids, scope: str = "all", *, max_hops: int = 2,
           max_nodes: int = 120, relations=RELATIONS, intent: str = "") -> list[dict]:
    """Priority BFS from seed nodes; one result per discovered node.

    Returns dicts with node fields plus ``relation``, ``depth``, ``via``
    (explainable path of (path, relation) pairs), ``edge_confidence`` and a
    ``stamp`` joined from structural fragments where available.
    """
    max_hops = max(1, min(int(max_hops or 1), 3))
    max_nodes = max(1, min(int(max_nodes or 1), 500))
    kinds = tuple(r for r in relations if r in RELATIONS) or RELATIONS
    placeholders = ",".join("?" for _ in kinds)
    seeds = [s for s in dict.fromkeys(seed_ids or []) if s]
    seen = set(seeds)
    frontier = [(seed, 0, (), seed) for seed in seeds]
    out: list[dict] = []
    for _depth in range(1, max_hops + 1):
        if not frontier or len(out) >= max_nodes:
            break
        next_frontier = []
        for node_id, _d, via, origin in frontier:
            for incoming in (True, False):
                anchor, peer = ("target_id", "source_id") if incoming else ("source_id", "target_id")
                rows = conn.execute(
                    f"SELECT n.*, f.source_hash AS stamp, e.path AS edge_path, e.line AS edge_line, "
                    f"e.kind AS relation, e.confidence AS edge_confidence "
                    f"FROM graph_edges e JOIN graph_nodes n ON n.id=e.{peer} "
                    f"LEFT JOIN structural_fragments f ON f.file=n.path "
                    f"WHERE e.{anchor}=? AND e.kind IN ({placeholders}) AND n.id<>? "
                    f"ORDER BY e.kind, e.path, e.line, n.id LIMIT 40",
                    (node_id, *kinds, node_id),
                ).fetchall()
                for row in rows:
                    peer_id = row["id"]
                    if peer_id in seen:
                        continue
                    if not file_index.scope_allows(row["path"], scope):
                        continue
                    if _depth > 1 and _degree(conn, peer_id) > _HUB_DEGREE:
                        continue
                    relation = row["relation"]
                    # An import/reference *from* a test file is test evidence
                    # for the production node, kept distinct from CALLS.
                    if incoming and relation in ("IMPORTS", "REFERENCES") and file_index.is_test_path(row["path"]):
                        relation = "TESTS"
                    seen.add(peer_id)
                    item = dict(row)
                    item["seed_id"] = origin
                    item["relation"] = relation
                    item["depth"] = _depth
                    item["via"] = via + ((row["path"], relation, row["edge_path"], row["edge_line"]),)
                    item["edge_confidence"] = row["edge_confidence"] or "resolved"
                    out.append(item)
                    next_frontier.append((peer_id, _depth, item["via"], origin))
                    if len(out) >= max_nodes:
                        break
                if len(out) >= max_nodes:
                    break
        frontier = next_frontier
    # Direct, verified relationships first; deeper hops later. Stable order
    # inside a depth keeps the traversal reproducible.
    out.sort(key=lambda r: (r["depth"], 0 if r["edge_confidence"] in ("resolved", "explicit") else 1,
                            r["path"], r["line"] or 0, r["id"]))
    return out[:max_nodes]
