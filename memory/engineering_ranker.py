"""Engineering-aware second-stage reranking over the unified candidate pool.

Answers "how useful is this file for the requested engineering task?" using
normalized, interpretable features — never by adding raw BM25/cosine/graph
distances on incompatible scales. Deterministic; weights are documented
constants chosen from synthetic tasks and development-subset reasoning, not
fitted to benchmark gold.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from memory import file_index, search_routing

# Feature weights (see research/engineering_retrieval/PHASE_3_REPORT.md).
W = {
    "rrf": 1.00,
    "exact_anchor": 0.35,
    "stack_evidence": 0.30,
    "error_match": 0.20,
    "named_anchor": 0.15,
    "semantic": 0.18,
    "agreement": 0.12,
    "graph_direct": 0.15,
    "graph_indirect": 0.05,
    "tests_relation": 0.25,
    "graph_from_anchor": 0.35,
    "role_compat": 0.30,   # scaled by matrix value in [-1, 1]
    "stale": -0.10,
    "doc_mismatch": -0.10,
    "graph_only_indirect": -0.05,
}
_GROUPS = (
    {"exact", "stack"},
    {"lexical_def", "lexical_file"},
    {"semantic", "semantic_file"},
    {"graph"},
)
_CONFIG_SUFFIXES = {".toml", ".yaml", ".yml", ".ini", ".cfg", ".json", ".xml", ".properties"}
_DOC_SUFFIXES = {".md", ".rst", ".txt"}


def classify_role(path: str, node=None) -> str:
    p = (path or "").casefold()
    suffix = PurePosixPath(p).suffix
    if file_index.is_test_path(path):
        return "regression_test"
    if suffix in _CONFIG_SUFFIXES or "/config" in p or p.startswith("config"):
        return "configuration"
    if suffix in _DOC_SUFFIXES or "/docs/" in p or p.startswith("docs/"):
        return "documentation"
    if node is not None:
        kind = node.get("kind") if isinstance(node, dict) else node["kind"] if node else None
        if kind in ("interface", "protocol", "class") and "abstract" in p:
            return "public_interface"
    return "implementation"


def _role_compat(role: str, intent: str, channels: set) -> float:
    """Task-role compatibility in [-1, 1]."""
    if intent == "test_discovery":
        return {"regression_test": 1.0, "configuration": -0.2, "documentation": -0.3}.get(role, -0.1)
    if intent == "failure_localization":
        # Tests appearing in a failure log are symptom evidence; the fix
        # usually lives in implementation or configuration they exercise.
        return {"configuration": 0.35, "regression_test": -0.4, "documentation": -0.3,
                "implementation": 0.3}.get(role, 0.0)
    if intent == "mixed":
        return {"implementation": 0.3, "regression_test": 0.15, "configuration": 0.2,
                "documentation": -0.2}.get(role, 0.05)
    if intent in ("change_impact", "refactoring"):
        return {"regression_test": 0.25, "public_interface": 0.4, "configuration": 0.2,
                "documentation": -0.2}.get(role, 0.1)
    if intent == "review":
        return {"documentation": -0.1}.get(role, 0.15)
    if intent == "config":
        return {"configuration": 1.0, "documentation": -0.2}.get(role, 0.0)
    return 0.0


def _error_terms(eng) -> set:
    text = " ".join(list(eng.error_types or ()) + list(eng.error_messages or ()))
    return search_routing.terms(text) if text else set()


def _freshness_map(conn, paths):
    if conn is None or not paths:
        return {}
    out = {}
    for start in range(0, len(paths), 256):
        chunk = paths[start:start + 256]
        marks = ",".join("?" for _ in chunk)
        try:
            for row in conn.execute(
                f"SELECT file, source_hash FROM structural_fragments WHERE file IN ({marks})", chunk
            ):
                out[row[0]] = row[1]
        except Exception:
            return {}
    return out


def rerank(candidates, eng, conn=None) -> list:
    """Rescore and reorder candidates in place; returns the same objects."""
    if not candidates:
        return candidates
    max_score = max((c.score for c in candidates), default=0.0) or 1.0
    err_terms = _error_terms(eng)
    fresh = _freshness_map(conn, [c.path for c in candidates])
    anchors = set(eng.anchor_paths or ())
    for rank, cand in enumerate(candidates, 1):
        cand.rrf_rank = rank
    for cand in candidates:
        node = cand.node
        channels = set(cand.channel_ranks)
        role = classify_role(cand.path, node)
        cand.role = role
        groups = sum(1 for group in _GROUPS if channels & group)
        node_name = ""
        if node is not None:
            try:
                node_name = node.get("name") or ""
            except Exception:
                node_name = node["name"] if "name" in node.keys() else ""
        haystack = search_routing.terms(f"{cand.path} {node_name} {' '.join(cand.reasons)}")
        error_match = (len(err_terms & haystack) / min(3, len(err_terms))) if err_terms else 0.0
        stale = 0.0
        stamp = None
        if node is not None:
            try:
                stamp = node.get("stamp") if isinstance(node, dict) else (
                    node["stamp"] if "stamp" in node.keys() else None)
            except Exception:
                stamp = None
        if stamp and cand.path in fresh and fresh[cand.path] != stamp:
            stale = 1.0
        graph_direct = 1.0 if (getattr(cand, "graph_depth", None) == 1) else 0.0
        graph_indirect = 1.0 if (getattr(cand, "graph_depth", None) or 99) > 1 else 0.0
        tests_rel = 0.0
        if getattr(cand, "graph_relation", "") == "TESTS":
            if eng.intent == "test_discovery":
                tests_rel = 1.0
            elif eng.intent in ("failure_localization", "mixed"):
                tests_rel = 0.32  # scaled: tests support, but do not lead, failure work
            elif getattr(cand, "from_anchor_seed", False):
                tests_rel = 0.45  # verified test sibling/caller of an explicit anchor file
        feats = {
            "rrf_norm": cand.score / max_score,
            "exact_anchor": 1.0 if "exact" in channels else 0.0,
            "stack_evidence": 1.0 if "stack" in channels else 0.0,
            "error_match": round(error_match, 4),
            "named_anchor": 1.0 if cand.path in anchors else 0.0,
            "semantic": max(0.0, min(1.0, cand.semantic_max or 0.0)),
            "agreement_groups": groups,
            "graph_direct": graph_direct,
            "graph_indirect": graph_indirect,
            "tests_relation": tests_rel,
            "graph_from_anchor": 1.0 if getattr(cand, "from_anchor_seed", False) and graph_direct else 0.0,
            "role": role,
            "role_compat": _role_compat(role, eng.intent, channels),
            "stale": stale,
        }
        # Symptom gating: on failure/mixed tasks, exact/stack hits on a
        # regression-test file identify where it failed, not the fix
        # location, so those bonuses are discounted for that role.
        symptom_role = role == "regression_test" and eng.intent in ("failure_localization", "mixed")
        anchor_scale = 0.25 if symptom_role else 1.0
        score = (
            W["rrf"] * (feats["rrf_norm"] ** 0.5)
            + W["exact_anchor"] * feats["exact_anchor"] * anchor_scale
            + W["stack_evidence"] * feats["stack_evidence"] * anchor_scale
            + W["error_match"] * feats["error_match"]
            + W["named_anchor"] * feats["named_anchor"]
            + W["semantic"] * feats["semantic"]
            + W["agreement"] * max(0, groups - 1)
            + W["graph_direct"] * graph_direct
            + W["graph_indirect"] * graph_indirect
            + W["tests_relation"] * tests_rel
            + W["graph_from_anchor"] * feats["graph_from_anchor"]
            + W["role_compat"] * feats["role_compat"]
            + W["stale"] * stale
        )
        if role == "documentation" and eng.intent not in ("review", "historical", "config"):
            score += W["doc_mismatch"]
        if channels == {"graph"} and graph_indirect:
            score += W["graph_only_indirect"]
        # Symptom penalty: on failure/mixed tasks, a test file that merely
        # appears in the trace is evidence of where it failed, not where
        # the fix belongs. Implementation candidates reachable from it are
        # boosted via graph_from_anchor instead.
        if role == "regression_test" and "stack" in channels and eng.intent in ("failure_localization", "mixed"):
            score -= 0.25
            feats["symptom_test"] = 1.0
        cand.final_score = round(score, 6)
        cand.features = feats
    ordered = sorted(candidates, key=lambda c: (-c.final_score, c.rrf_rank, c.path))
    return _diversify(ordered)


def _diversify(ordered, window=20):
    """Mild greedy diversification of the head: same-directory repeats are
    lightly penalized unless roles differ. Order beyond the window and the
    underlying scores are unchanged."""
    if len(ordered) < 3:
        return ordered
    head = list(ordered[:window])
    tail = list(ordered[window:])
    result = []
    remaining = list(head)
    dir_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {}
    while remaining:
        def adjusted(cand):
            directory = str(PurePosixPath(cand.path).parent)
            repeat = dir_counts.get(directory, 0)
            role_bonus = 1.0 if any(r.role != cand.role for r in result[-3:]) else 0.0
            penalty = 0.03 * repeat * (1.0 - 0.5 * role_bonus)
            # Role diversity: a head full of one role (e.g. all tests from a
            # failure log) wastes delivered slots; lightly prefer the first
            # candidate of a complementary role.
            penalty += 0.04 * role_counts.get(cand.role, 0)
            return cand.final_score - penalty

        best = max(remaining, key=lambda c: (adjusted(c), -remaining.index(c)))
        remaining.remove(best)
        result.append(best)
        directory = str(PurePosixPath(best.path).parent)
        dir_counts[directory] = dir_counts.get(directory, 0) + 1
        role_counts[best.role] = role_counts.get(best.role, 0) + 1
    return result + tail
