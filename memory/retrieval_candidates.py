"""Unified multi-granularity candidate generation and adaptive fusion.

Channels (exact, stack, definition lexical, file/span lexical, segmented
definition semantic, per-file semantic, bounded graph expansion) contribute
rank evidence per *file*; reciprocal-rank fusion with channel weights
combines them without mixing incomparable raw scores. One representative
node per file is retained for delivery, with every supporting reference.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from memory import engineering_graph, file_index, lookup, query_intelligence, semantic, stacktrace
from memory.entity_graph import exact_nodes

# Channel reliability weights for reciprocal-rank fusion.
WEIGHTS = {
    "exact": 3.0,
    "stack": 2.5,
    "semantic": 1.4,
    "semantic_file": 1.2,
    "lexical_def": 1.0,
    "lexical_file": 1.0,
    "graph": 0.8,
}
_NODE_PRIORITY = {"exact": 0, "stack": 1, "semantic": 2, "semantic_file": 3,
                  "lexical_def": 4, "lexical_file": 5, "graph": 6}


@dataclass(frozen=True)
class RetrievalBudgets:
    semantic_depth: int = 80
    lexical_depth: int = 50
    file_depth: int = 100
    graph_seeds: int = 8
    graph_nodes: int = 120
    final_files: int = 20


@dataclass
class RetrievalCandidate:
    path: str
    node: object = None
    score: float = 0.0
    channels: dict = field(default_factory=dict)
    channel_ranks: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    evidence_refs: list = field(default_factory=list)
    semantic_max: float = 0.0
    granularity: str = "definition"
    graph_depth: int | None = None
    graph_relation: str = ""
    from_anchor_seed: bool = False
    exact_symbols: list = field(default_factory=list)
    verified_exact_symbols: list = field(default_factory=list)
    generic_exact_only: bool = False
    role: str = ""
    features: dict = field(default_factory=dict)
    final_score: float = 0.0
    rrf_rank: int = 0
    extra_nodes: list = field(default_factory=list)

    def add(self, channel: str, rank: int, node=None, reason: str = "", ref: str = ""):
        weight = WEIGHTS.get(channel, 1.0) / (60.0 + rank)
        self.score += weight
        previous = self.channel_ranks.get(channel)
        if previous is None or rank < previous:
            self.channel_ranks[channel] = rank
        self.channels[channel] = self.channels.get(channel, 0.0) + weight
        if node is not None:
            nd = dict(node) if not isinstance(node, dict) else node
            key = (nd.get("id"), nd.get("path"), nd.get("line"), nd.get("end_line"))
            if not any(
                (e.get("id"), e.get("path"), e.get("line"), e.get("end_line")) == key
                for e in self.extra_nodes
            ):
                self.extra_nodes.append(nd)
            current = _NODE_PRIORITY.get(channel, 9)
            existing = _NODE_PRIORITY.get(getattr(self, "_node_channel", ""), 9)
            if self.node is None or current < existing or (
                current == existing and getattr(self.node, "get", lambda k, d=None: None)("line") is None
                and nd.get("line") is not None
            ):
                self.node = nd
                self._node_channel = channel
        if reason and reason not in self.reasons:
            self.reasons.append(reason)
        if ref and ref not in self.evidence_refs:
            self.evidence_refs.append(ref)

    def top_spans(self, max_spans: int = 3) -> list[dict]:
        """Return up to ``max_spans`` distinct non-overlapping nodes/spans for this file."""
        out: list[dict] = []
        pool = []
        if self.node is not None:
            pool.append(dict(self.node) if not isinstance(self.node, dict) else self.node)
        # Prefer nodes with line numbers over line-less file placeholders.
        pool.extend(sorted(
            (dict(n) if not isinstance(n, dict) else n for n in self.extra_nodes),
            key=lambda n: (n.get("line") is None, int(n.get("line") or 0)),
        ))

        def _overlaps(a: dict, b: dict) -> bool:
            if a.get("id") and a.get("id") == b.get("id"):
                return True
            la, ea = a.get("line"), a.get("end_line") or a.get("line")
            lb, eb = b.get("line"), b.get("end_line") or b.get("line")
            if la is None or lb is None:
                return False
            sa, ea_i = int(la), max(int(la), int(ea or la))
            sb, eb_i = int(lb), max(int(lb), int(eb or lb))
            inter = max(0, min(ea_i, eb_i) - max(sa, sb) + 1)
            if inter <= 0:
                return False
            shorter = min(ea_i - sa + 1, eb_i - sb + 1)
            return inter / max(1, shorter) >= 0.50

        for node in pool:
            if any(_overlaps(node, kept) for kept in out):
                continue
            out.append(node)
            if len(out) >= max_spans:
                break
        return out

    _node_channel: str = ""


def _node_dict(row):
    return dict(row) if row is not None else None


def _representative(conn, path, node, symbol=None):
    if node is not None and node.get("line") is not None:
        return node
    rep = file_index.representative_node(conn, path, symbol)
    return _node_dict(rep) if rep is not None else node


def gather(conn, project, eng: query_intelligence.EngineeringQuery, scope: str = "all",
           *, mode: str = "auto", file: str | None = None,
           budgets: RetrievalBudgets | None = None) -> list[RetrievalCandidate]:
    budgets = budgets or RetrievalBudgets()
    effective_scope = scope
    if eng.intent == "test_discovery" and scope == "code" and file is None:
        effective_scope = "all"  # tests must be able to enter the pool
    hard_file = file or eng.explicit_scope
    text = eng.raw_text
    candidates: dict[str, RetrievalCandidate] = {}

    def slot(path, granularity="definition"):
        cand = candidates.get(path)
        if cand is None:
            cand = RetrievalCandidate(path=path, granularity=granularity)
            candidates[path] = cand
        return cand

    def allowed(path):
        if hard_file and path != hard_file:
            return False
        return file_index.scope_allows(path, effective_scope)

    # --- exact symbol channel -------------------------------------------------
    seeds: list[str] = []
    seed_kinds: dict[str, set] = {}

    def add_seed(node_id, kind):
        seed_kinds.setdefault(node_id, set()).add(kind)
        if node_id not in seeds:
            seeds.append(node_id)

    # Per-channel champions are computed at finalization from channel_ranks.
    if mode != "semantic" or True:
        for symbol in dict.fromkeys(list(eng.symbols) + list(eng.trace_identifiers)):
            try:
                rows = exact_nodes(conn, symbol, hard_file, limit=4)
            except Exception:
                rows = []
            if not rows:
                continue
            try:
                sym_df = conn.execute(
                    "SELECT COUNT(DISTINCT path) FROM graph_nodes WHERE name=? OR lower(name)=lower(?)",
                    (symbol, symbol),
                ).fetchone()[0]
            except Exception:
                sym_df = len(rows)
            is_verified_sym = (
                (query_intelligence.is_specific_symbol(symbol) and sym_df <= 10)
                or (len(symbol) >= 4 and symbol.lower() not in query_intelligence._GENERIC_BUILTINS and sym_df <= 3)
            )
            for rank, row in enumerate(rows, 1):
                if not allowed(row["path"]):
                    continue
                cand = slot(row["path"])
                cand.add("exact", rank, _node_dict(row), f"exact symbol {symbol}",
                         f"{row['path']}::{row['name']}")
                if symbol not in cand.exact_symbols:
                    cand.exact_symbols.append(symbol)
                if is_verified_sym and symbol not in cand.verified_exact_symbols:
                    cand.verified_exact_symbols.append(symbol)
                add_seed(row["id"], "exact")
        for cand in candidates.values():
            if "exact" in cand.channel_ranks and not cand.verified_exact_symbols:
                cand.generic_exact_only = True

    # --- stack-trace channel ----------------------------------------------------
    if eng.stack_frames:
        try:
            inventory = [r[0] for r in conn.execute("SELECT path FROM graph_nodes WHERE kind='file'")]
        except Exception:
            inventory = []
        resolved = stacktrace.resolve_frames(eng.stack_frames, inventory)
        fnames = stacktrace.frame_functions(eng.stack_frames)
        for rank, path in enumerate(resolved, 1):
            if not allowed(path):
                continue
            rep = _representative(conn, path, None)
            cand = slot(path, "file")
            cand.add("stack", rank, rep, "mentioned in stack trace", path)
            if rep is not None and rep.get("id"):
                add_seed(rep["id"], "stack")
            # Module seed: callees of one representative function miss most
            # of the file; the module's imports/calls reach the exercised
            # implementation files (symptom -> cause traversal).
            mod = conn.execute(
                "SELECT id FROM graph_nodes WHERE path=? AND kind='module' LIMIT 1", (path,)
            ).fetchone()
            if mod is not None:
                add_seed(mod[0], "stack")
        for name in fnames:
            try:
                rows = exact_nodes(conn, name, hard_file, limit=4)
            except Exception:
                rows = []
            for rank, row in enumerate(rows, 1):
                if not allowed(row["path"]):
                    continue
                cand = slot(row["path"])
                cand.add("stack", rank, _node_dict(row), f"stack frame function {name}",
                         f"{row['path']}::{row['name']}")
                add_seed(row["id"], "stack")

    # --- contextual path anchors (not hard scope) ------------------------------
    for rank, path in enumerate(eng.anchor_paths, 1):
        if not allowed(path):
            continue
        rep = _representative(conn, path, None)
        cand = slot(path, "file")
        cand.add("lexical_file", rank + 40, rep, "file mentioned in the task", path)
        mod = conn.execute(
            "SELECT id FROM graph_nodes WHERE path=? AND kind='module' LIMIT 1", (path,)
        ).fetchone()
        if mod is not None:
            add_seed(mod[0], "anchor")

    from pathlib import PurePosixPath as _PP

    priority = list(eng.symbols) + list(eng.trace_identifiers) + list(eng.error_types) + [
        f.function.rsplit(".", 1)[-1] for f in eng.stack_frames if f.function
    ] + [term for p in eng.mentioned_paths for term in _PP(p).stem.split("_")] + [
        _PP(f.raw_file).stem for f in eng.stack_frames if f.raw_file
    ]

    # --- definition lexical channels -------------------------------------------
    if mode != "semantic":
        try:
            body = lookup.body_nodes(conn, text, effective_scope, hard_file,
                                     limit=budgets.lexical_depth, priority_terms=priority)
        except Exception:
            body = []
        for rank, row in enumerate(body, 1):
            if not allowed(row["path"]):
                continue
            slot(row["path"]).add("lexical_def", rank, _node_dict(row),
                                  "definition body matches task terms", row["path"])
        try:
            meta = lookup.lexical_nodes(conn, text, budgets.lexical_depth, effective_scope, hard_file)
        except Exception:
            meta = []
        for rank, row in enumerate(meta, 1):
            if not allowed(row["path"]):
                continue
            slot(row["path"]).add("lexical_def", rank, _node_dict(row),
                                  "symbol metadata matches task terms", row["path"])

    # --- file / span lexical channel --------------------------------------------
    if file_index.table_ready(conn):
        for rank, hit in enumerate(file_index.search(
                conn, text, effective_scope, limit=budgets.file_depth, priority_terms=priority), 1):
            path = hit["path"]
            if not allowed(path):
                continue
            rep = _representative(conn, path, _node_dict(file_index.representative_node(conn, path, hit.get("symbol"))), hit.get("symbol"))
            chosen_node = rep
            if hit["kind"] == "span" and hit.get("line_start"):
                s_line = int(hit["line_start"])
                e_line = int(hit.get("line_end") or s_line)
                r_line = rep.get("line") if isinstance(rep, dict) else None
                r_end = (rep.get("end_line") or r_line) if isinstance(rep, dict) else None
                overlaps_rep = (
                    r_line is not None and not (e_line < int(r_line) or s_line > int(r_end))
                )
                if not overlaps_rep:
                    chosen_node = {
                        "id": f"span:{path}:{s_line}-{e_line}",
                        "path": path,
                        "name": hit.get("symbol") or _PP(path).name,
                        "kind": "span",
                        "language": rep.get("language") if isinstance(rep, dict) else None,
                        "line": s_line,
                        "end_line": e_line,
                    }
            cand = slot(path, "file" if hit["kind"] == "file" else "span")
            if rep is not None and chosen_node is not rep:
                cand.add("lexical_file", rank, rep,
                         f"{hit['kind']} file context",
                         f"{path}:{hit['line_start']}-{hit['line_end']}")
            cand.add("lexical_file", rank, chosen_node,
                     f"{hit['kind']} text matches task terms",
                     f"{path}:{hit['line_start']}-{hit['line_end']}")

    # --- segmented semantic channels --------------------------------------------
    segments = list(eng.semantic_segments) or [text]
    try:
        rows, scores, _used = semantic.rank_code_segmented(
            conn, segments, effective_scope, file=hard_file, limit=budgets.semantic_depth)
    except Exception:
        rows, scores = [], {}
    for rank, row in enumerate(rows, 1):
        if not allowed(row["path"]):
            continue
        cand = slot(row["path"])
        cand.add("semantic", rank, _node_dict(row), "semantic definition match", row["path"])
        cand.semantic_max = max(cand.semantic_max, float(scores.get(row["id"], 0.0)))
        add_seed(row["id"], "semantic")
    try:
        file_rows = semantic.rank_files_segmented(
            conn, segments, effective_scope, file=hard_file, limit=budgets.file_depth)
    except Exception:
        file_rows = []
    for rank, (path, score) in enumerate(file_rows, 1):
        if not allowed(path):
            continue
        rep = _representative(conn, path, None)
        cand = slot(path, "file")
        cand.add("semantic_file", rank, rep, "semantic file match", path)
        cand.semantic_max = max(cand.semantic_max, float(score))

    # --- test-discovery channel ---------------------------------------------------
    # Verified test relationships (imports/references from test files to seed
    # symbols/files) plus naming-convention siblings. Only for test-oriented
    # tasks or explicit implementation anchors when test scope is enabled;
    # never fabricates associations beyond the recorded inventory and graph.
    anchor_set = set(eng.anchor_paths)
    has_impl_anchors = effective_scope in ("all", "tests") and any(
        not file_index.is_test_path(p) for p in anchor_set
    )
    test_task = (
        eng.intent in ("test_discovery", "mixed")
        or any(file_index.is_test_path(p) for p in eng.mentioned_paths)
        or has_impl_anchors
    )
    if test_task and mode != "exact":
        test_rank = 0
        try:
            inventory = [r[0] for r in conn.execute(
                "SELECT path FROM graph_nodes WHERE kind='file'")]
        except Exception:
            inventory = []
        seed_files = {c.path for c in candidates.values()
                      if c.channel_ranks.keys() & {"exact", "stack"}} | anchor_set
        # Naming siblings (checked strictly against repository inventory).
        inv_set = set(inventory)
        for src in sorted(seed_files):
            stem = _PP(src).stem
            parent = str(_PP(src).parent)
            prefix = f"{parent}/" if parent not in (".", "") else ""
            sibling_candidates = [
                f"{prefix}test_{stem}.py", f"{prefix}{stem}_test.py", f"{prefix}{stem}_test.go",
                f"{prefix}{stem}.test.ts", f"{prefix}{stem}.test.js", f"{prefix}{stem}.spec.ts",
                f"{prefix}{stem}.spec.js", f"{prefix}__tests__/{stem}.test.ts",
                f"{prefix}__tests__/{stem}.spec.ts", f"{prefix}__tests__/{stem}.test.js",
                f"{prefix}__tests__/{stem}.spec.js", f"{prefix}tests/test_{stem}.py",
                f"tests/test_{stem}.py", f"test/test_{stem}.py", f"testing/test_{stem}.py",
                f"testing/{stem}_test.py", f"tests/{stem}_test.go", f"tests/{stem}.rs",
                f"__tests__/{stem}.test.ts", f"__tests__/{stem}.spec.ts", f"__tests__/{stem}.test.js",
            ]
            # Standard src/ -> tests/ directory mirroring (Python/Rust/TS/Java monorepos).
            parts = _PP(src).parts
            suffix = _PP(src).suffix
            is_anchor_src = src in anchor_set
            expand_mirrors = is_anchor_src and not eng.stack_frames
            if expand_mirrors and suffix == ".go":
                sibling_candidates.append(f"{prefix}{stem}_integration_test.go")
            if "src" in parts:
                s_idx = parts.index("src")
                crate_prefix = "/".join(parts[:s_idx])
                crate_lead = f"{crate_prefix}/" if crate_prefix else ""
                after_src = parts[s_idx + 1:-1]
                sub = "/".join(after_src)
                sub_lead = f"{sub}/" if sub else ""
                sibling_candidates.extend([
                    f"{crate_lead}tests/{sub_lead}test_{stem}.py",
                    f"{crate_lead}tests/{sub_lead}{stem}_test.py",
                    f"{crate_lead}tests/{sub_lead}{stem}.rs",
                    f"{crate_lead}tests/{stem}.rs",
                ])
                if expand_mirrors:
                    sibling_candidates.extend([
                        f"{crate_lead}__tests__/{sub_lead}{stem}.spec.ts",
                        f"{crate_lead}__tests__/{sub_lead}{stem}.test.ts",
                        f"{crate_lead}__tests__/{stem}.spec.ts",
                        f"{crate_lead}__tests__/{stem}.test.ts",
                        f"{crate_lead}__tests__/{stem}.spec.js",
                        f"{crate_lead}__tests__/{stem}.test.js",
                    ])
                    if suffix == ".rs" and after_src:
                        sibling_candidates.extend([
                            f"{crate_lead}tests/{'_'.join(after_src)}.rs",
                            f"{crate_lead}tests/{after_src[-1]}_{stem}.rs",
                        ])
                        if "_" in stem:
                            sibling_candidates.append(f"{crate_lead}tests/{stem.split('_')[0]}.rs")
                    if suffix == ".java" and len(after_src) >= 2 and after_src[0] == "main" and after_src[1] == "java":
                        java_pkg = "/".join(after_src[2:])
                        java_lead = f"{java_pkg}/" if java_pkg else ""
                        sibling_candidates.extend([
                            f"{crate_lead}src/test/java/{java_lead}{stem}Tests.java",
                            f"{crate_lead}src/test/java/{java_lead}{stem}Test.java",
                            f"{crate_lead}src/test/java/{java_lead}{stem}IntegrationTests.java",
                        ])
                if len(after_src) >= 2:
                    # Python src/<pkg>/sub/... -> tests/sub/test_<stem>.py
                    pkg_sub = "/".join(after_src[1:])
                    sibling_candidates.extend([
                        f"{crate_lead}tests/{pkg_sub}/test_{stem}.py",
                        f"{crate_lead}tests/{pkg_sub}/{stem}_test.py",
                    ])
                    if expand_mirrors and suffix == ".py":
                        mirror_dir = f"{crate_lead}tests/{pkg_sub}/"
                        dir_tests = sorted(
                            p for p in inv_set
                            if p.startswith(mirror_dir) and "/" not in p[len(mirror_dir):] and file_index.is_test_path(p)
                        )
                        if 1 <= len(dir_tests) <= 4:
                            sibling_candidates.extend(dir_tests)
            if expand_mirrors and len(parts) >= 2 and parts[0] == "playground":
                feat = parts[1]
                sibling_candidates.extend([
                    f"playground/{feat}/__tests__/{feat}.spec.ts",
                    f"playground/{feat}/__tests__/{feat}.test.ts",
                    f"playground/{feat}/__tests__/{feat}.spec.js",
                ])
            if expand_mirrors and suffix == ".go":
                dir_tests = sorted(
                    p for p in inv_set
                    if p.startswith(prefix) and "/" not in p[len(prefix):] and p.endswith("_test.go")
                )
                if 1 <= len(dir_tests) <= 3:
                    sibling_candidates.extend(dir_tests)
            for cand_path in dict.fromkeys(sibling_candidates):
                if cand_path in inv_set and allowed(cand_path):
                    test_rank += 1
                    rep = _representative(conn, cand_path, None)
                    cand = slot(cand_path, "file")
                    cand.add("graph", test_rank, rep, "naming-convention test sibling", cand_path)
                    cand.graph_relation = "TESTS"
                    cand.graph_depth = 1
                    if is_anchor_src:
                        cand.from_anchor_seed = True
        # Verified incoming references from test files to seed/anchor nodes.
        anchor_node_ids = []
        if anchor_set:
            a_marks = ",".join("?" for _ in anchor_set)
            try:
                anchor_node_ids = [
                    r[0] for r in conn.execute(
                        f"SELECT id FROM graph_nodes WHERE path IN ({a_marks}) LIMIT 48",
                        tuple(sorted(anchor_set)),
                    ).fetchall()
                ]
            except Exception:
                anchor_node_ids = []
        anchor_id_set = set(anchor_node_ids)
        target_seeds = list(dict.fromkeys(anchor_node_ids + seeds[:budgets.graph_seeds]))[:56]
        marks = ",".join("?" for _ in target_seeds)
        if marks:
            try:
                rows = conn.execute(
                    "SELECT n.path AS path, n.id AS id, e.target_id AS target_id, e.kind AS relation, "
                    "e.path AS edge_path, e.line AS edge_line "
                    "FROM graph_edges e JOIN graph_nodes n ON n.id=e.source_id "
                    "WHERE e.target_id IN (" + marks + ") AND e.kind IN ('IMPORTS','REFERENCES','CALLS') "
                    "AND (lower(n.path) LIKE '%test%' OR lower(n.path) LIKE '%spec%') "
                    "ORDER BY e.path, e.line LIMIT 80",
                    tuple(target_seeds),
                ).fetchall()
            except Exception:
                rows = []
            for row in rows:
                if not file_index.is_test_path(row["path"]) or not allowed(row["path"]):
                    continue
                test_rank += 1
                rep = _representative(conn, row["path"], None)
                cand = slot(row["path"], "file")
                cand.add("graph", test_rank, rep, "test file references seed evidence",
                         f"{row['edge_path']}:{row['edge_line']}")
                if cand.graph_depth is None or cand.graph_depth > 1:
                    cand.graph_depth = 1
                cand.graph_relation = "TESTS"
                if row["target_id"] in anchor_id_set:
                    cand.from_anchor_seed = True

    # --- bounded graph expansion --------------------------------------------------
    if seeds and mode != "exact":
        max_hops = 1 if eng.intent == "exact_symbol" else 2
        # Anchor seeds (stack frames, exact symbols) expand first: their
        # callees/callers are the symptom->cause evidence that matters most.
        seed_priority = {"stack": 0, "exact": 1, "anchor": 2, "semantic": 3}
        ordered_seeds = sorted(
            seeds, key=lambda s: (min((seed_priority.get(k, 3) for k in seed_kinds.get(s, ())), default=3),
                                  seeds.index(s)))
        try:
            expanded = engineering_graph.expand(
                conn, ordered_seeds[:budgets.graph_seeds], effective_scope,
                max_hops=max_hops, max_nodes=budgets.graph_nodes, intent=eng.intent)
        except Exception:
            expanded = []
        for rank, row in enumerate(expanded, 1):
            if not allowed(row["path"]):
                continue
            relation = row.get("relation") or "REFERENCES"
            depth = int(row.get("depth") or 1)
            cand = slot(row["path"])
            cand.add("graph", rank, _node_dict(row),
                     f"{relation.lower()} relationship ({depth} hop{'s' if depth != 1 else ''})",
                     f"{row.get('edge_path')}:{row.get('edge_line')}")
            if cand.graph_depth is None or depth < cand.graph_depth:
                cand.graph_depth = depth
                cand.graph_relation = relation
            if seed_kinds.get(row.get("seed_id") or ""):
                cand.from_anchor_seed = cand.from_anchor_seed or bool(
                    seed_kinds[row.get("seed_id")] & {"exact", "stack"})

    ranked = sorted(candidates.values(), key=lambda c: (-c.score, c.path))
    for cand in ranked:
        if cand.node is None:
            cand.node = _representative(conn, cand.path, None)
    pool = ranked[:budgets.final_files]
    if len(ranked) > budgets.final_files:
        # Channel champions survive the aggregate cutoff: the top-3 files of
        # every channel keep pool membership (bounded +15% pool growth).
        in_pool = {c.path for c in pool}
        extras = []
        for channel in WEIGHTS:
            ch_ranked = sorted(
                (c for c in ranked if channel in c.channel_ranks),
                key=lambda c: (c.channel_ranks[channel], c.path))
            for cand in ch_ranked[:3]:
                if cand.path not in in_pool and cand.path not in [e.path for e in extras]:
                    extras.append(cand)
        pool = pool + extras[:15]
    return pool


def _contextual_query(eng) -> str:
    parts = []
    if eng.error_messages:
        parts.append(" ".join(list(eng.error_types) + list(eng.error_messages)))
    if eng.symbols:
        parts.append(" ".join(eng.symbols[:10]))
    parts.append(" ".join((eng.raw_text or "").split())[:420])
    return " ".join(parts)


def _evidence_text(conn, project, eng, ranked, depth):
    """Candidate evidence strings: path, symbol, reasons, best lexical span."""
    hits_by_path = {}
    if project is not None and file_index.table_ready(conn):
        try:
            for hit in file_index.search(conn, eng.raw_text, "all", limit=100):
                hits_by_path.setdefault(hit["path"], hit)
        except Exception:
            hits_by_path = {}
    docs = {}
    for cand in ranked[:depth]:
        span = ""
        hit = hits_by_path.get(cand.path)
        if project is not None and hit and hit.get("line_start"):
            from memory import source_files

            try:
                data = source_files.read_source(project, cand.path)
            except Exception:
                data = None
            if data:
                lines = data.decode("utf-8", "replace").splitlines()
                span = "\n".join(lines[hit["line_start"] - 1:(hit["line_end"] or hit["line_start"])])[:1200]
        if not span and project is not None and cand.node is not None:
            try:
                row = conn.execute(
                    "SELECT source_hash FROM structural_fragments WHERE file=?", (cand.path,)).fetchone()
                node = cand.node if isinstance(cand.node, dict) else dict(cand.node)
                if row:
                    code, _clipped = lookup.source_excerpt(project, node, row[0], limit=1200, sources={})
                    span = code or ""
            except Exception:
                span = ""
        bits = [f"Path: {cand.path}"]
        symbol = None
        if cand.node is not None:
            symbol = cand.node.get("name") if isinstance(cand.node, dict) else None
        if symbol:
            bits.append(f"Symbol: {symbol}")
        if cand.reasons:
            bits.append("Evidence: " + "; ".join(cand.reasons[:2]))
        if span:
            bits.append(span)
        docs[cand.path] = "\n".join(bits)
    return docs


def gather_ranked(conn, project, eng, scope="all", *, mode="auto", file=None,
                  budgets: RetrievalBudgets | None = None):
    """gather() plus engineering-aware second-stage reranking.

    The pool is gathered at the internal budget (default 100 files), never
    a repository-wide retrieval; reranking only reorders that pool. When
    verified local cross-encoder assets are configured and the query is a
    complex engineering task, a bounded contextual refinement fuses into
    the deterministic order; any failure falls back to that order.
    """
    from memory import contextual_reranker, engineering_ranker

    pool = gather(conn, project, eng, scope, mode=mode, file=file, budgets=budgets)
    ranked = engineering_ranker.rerank(pool, eng, conn)
    if not eng.is_complex or eng.intent == "exact_symbol":
        return ranked
    try:
        if not contextual_reranker.available():
            return ranked
        depth, weight = contextual_reranker.depth_and_weight()
        docs = _evidence_text(conn, project, eng, ranked, depth)
        query = _contextual_query(eng)
        head = ranked[:depth]
        scores = contextual_reranker.score_pairs([(query, docs[c.path]) for c in head])
        by_path = {c.path: c for c in ranked}
        cross = {}
        for cand, value in zip(head, scores):
            cross[cand.path] = value
            cand.features["cross_score"] = round(value, 4)
        fused_paths = contextual_reranker.fuse([c.path for c in ranked], cross, weight, depth)
        return [by_path[p] for p in fused_paths]
    except Exception:
        return ranked
