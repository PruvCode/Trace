"""Read-only edit planning from fresh definitions and resolved graph edges."""
import ast
from pathlib import PurePosixPath
import re
from textwrap import dedent

from memory import engineering_graph, file_index, lookup, query_intelligence, redact, search_routing
from memory.entity_graph import exact_nodes


def _links(conn, node, scope, file):
    # Separate limits keep a popular function's callers from hiding its dependencies.
    for incoming in (True, False):
        anchor, peer = ("target_id", "source_id") if incoming else ("source_id", "target_id")
        rows = conn.execute(
            "SELECT n.*, f.source_hash AS stamp, e.line AS site, e.kind AS relation "
            f"FROM graph_edges e JOIN graph_nodes n ON n.id=e.{peer} "
            "JOIN structural_fragments f ON f.file=n.path "
            f"WHERE e.{anchor}=? AND e.kind IN ('CALLS','REFERENCES','EXTENDS','IMPLEMENTS') "
            f"AND n.line IS NOT NULL AND n.id<>? AND {lookup.SCOPE_FILTERS[scope]} "
            "AND (? IS NULL OR n.path=?) ORDER BY e.kind!='CALLS',e.path,e.line,n.id LIMIT 12",
            (node["id"], node["id"], file, file),
        )
        seen = set()
        for row in rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            if row["relation"] == "CALLS":
                role = "caller" if incoming else "callee"
            else:
                role = "dependent" if incoming else "dependency"
            yield row, role, row if incoming else node
            if len(seen) == 3:
                break


def _other_definitions(conn, project, caller_id, peer, scope, file, sources):
    """Same spelling does not imply an edge. Keep alternatives separate."""
    if peer["name"] in {"default", "__init__", "constructor"}:
        return []
    rows = conn.execute(
        f"{lookup.CODE_ROWS} WHERE n.name=? AND n.kind=? AND n.language=? AND n.path<>? "
        "AND NOT EXISTS (SELECT 1 FROM graph_edges e WHERE e.source_id=? AND e.kind='CALLS' AND e.target_id=n.id) "
        f"AND n.line IS NOT NULL AND {lookup.SCOPE_FILTERS[scope]} AND (? IS NULL OR n.path=?) "
        "ORDER BY n.path,n.line,n.id LIMIT 4",
        (peer["name"], peer["kind"], peer["language"], peer["path"], caller_id, file, file),
    )
    result = []
    for row in rows:
        code, clipped = lookup.source_excerpt(project, row, row["stamp"], limit=160, sources=sources)
        if code:
            item = dict(file=row["path"], line=row["line"], code=code)
            if clipped:
                item["code_truncated"] = True
            result.append(item)
            if len(result) == 2:
                break
    return result


def connections(conn, project, node, scope, file, sources):
    """Include one verified example in each direction with its actual use site."""
    shown = set()
    for peer, role, owner in _links(conn, node, scope, file):
        incoming = owner is peer
        if incoming in shown:
            continue
        code, clipped = lookup.source_excerpt(project, peer, peer["stamp"], limit=220, sources=sources)
        lines = sources.get(owner["path"])
        line = peer["site"]
        if not code or not line or not lines or not 1 <= line <= len(lines):
            continue
        shown.add(incoming)
        item = dict(role=role, edge=peer["relation"], symbol=peer["name"], file=peer["path"],
                    lines=[peer["line"], peer["end_line"]], code=code,
                    site=[owner["path"], line, redact.redact_text(lines[line-1]).strip()[:140]])
        if clipped:
            item["code_truncated"] = True
        if role == "callee":
            alternatives = _other_definitions(conn, project, node["id"], peer, scope, file, sources)
            if alternatives:
                item["same_name_not_called_here"] = alternatives
        yield item


def _seeds(conn, query, symbols, task, scope, file, mode):
    if symbols:
        return [row["id"] for target in dict.fromkeys(symbols)
                for row in exact_nodes(conn, target, file, limit=8)], file
    rows = exact_nodes(conn, query or task, file, limit=16)
    if rows or mode == "exact" or "::" in query:
        return [row["id"] for row in rows], file
    # Treat free-form change instructions as prose, even when they mention
    # several files. Only the search query or --file constrains traversal.
    parsed = search_routing.parse(query, file) if query else search_routing.Query(task, file, False)
    if parsed.literal and len(query) > 512:
        cleaned = " ".join(search_routing._MARKUP.sub(" ", query).replace('"', " ").split())
        parsed = search_routing.Query(cleaned, parsed.file, False)
    if parsed.file and not parsed.text:
        rows = conn.execute(
            "SELECT n.* FROM graph_nodes n WHERE n.path=? AND n.line IS NOT NULL "
            "ORDER BY n.line,n.id LIMIT 6", (parsed.file,),
        ).fetchall()
    else:
        rows, _ = lookup.discover(conn, parsed, scope, mode)
        if query and not rows and not parsed.literal and not lookup._anchors(parsed.text):
            rows, _ = lookup.discover(conn, search_routing.Query(task, parsed.file, False), scope, mode)
    return [row["id"] for row in rows[:8]], parsed.file


_PRESERVE = re.compile(
    r"\b(?:leave\s+[^!?\n]{1,100}?\s+(?:alone|unchanged|untouched)|"
    r"(?:preserve|do not (?:edit|change|modify)|don['’]t (?:edit|change|modify))\s+[^,;!?\n]{1,100}?(?=[,;!?\n]|\.(?:\s|$)|$))",
    re.I,
)


def _task_evidence(task):
    # A preservation clause can describe a decoy. Keep the same term when
    # it also occurs in the requested change (e.g. shared API names).
    protected = search_routing.terms(" ".join(_PRESERVE.findall(task)))
    active = _PRESERVE.sub(" ", task)
    terms = search_routing.terms(active)
    groups = lookup._concepts(active, limit=64)
    merged = []
    for group in groups:
        stems = {w[:-3] for w in terms & group if w.endswith("ing") and len(w) >= 6}
        if stems:
            group = group | stems | {s + "e" for s in stems}
        for i, other in enumerate(merged):
            if group & other:
                merged[i] = group | other
                break
        else:
            merged.append(group)
    return merged, terms, protected - terms


def _field_access(code):
    """Literal dictionary fields only. Matching keys suggest a contract, never a graph edge."""
    try:
        tree = ast.parse(dedent(code))
    except (SyntaxError, ValueError, RecursionError):
        return set(), set()
    writes, reads = set(), set()

    def add(target, literal):
        if isinstance(literal, ast.Constant) and isinstance(literal.value, str):
            if re.fullmatch(r"[a-zA-Z_][\w.-]{2,47}", literal.value):
                target.add(literal.value)

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key in node.keys:
                add(writes, key)
        elif isinstance(node, ast.Subscript):
            add(writes if isinstance(node.ctx, ast.Store) else reads, node.slice)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "get" and node.args:
                add(reads, node.args[0])
    return writes, reads


def candidates(conn, project, query, symbols, task, scope, file, mode, sources):
    """Compare a bounded set of definitions and their immediate neighbors by file."""
    ids, file = _seeds(conn, query, symbols, task, scope, file, mode)
    if query and "::" not in query and search_routing.parse(query, file).literal:
        mode = "exact"
    groups, task_terms, protected = _task_evidence(task)
    filenames = set(re.findall(r"[\w./-]+\.\w+", task))
    # Distinct symbols named in the task can be coupled by a data contract
    # even when neither directly calls the other.
    if not symbols and mode != "exact" and "::" not in query:
        names = dict.fromkeys(re.findall(r"\b(?:[a-zA-Z]\w*_\w+|[a-z]+[A-Z]\w+)\b", task))
        for name in list(names)[:4]:
            ids.extend(row["id"] for row in exact_nodes(conn, name, file, limit=4))
        # Multi-part operations may have no direct call between them.
        stems = {t[:-3] for t in task_terms if t.endswith("ing") and len(t) >= 6}
        for stem in sorted(stems)[:4]:
            for form in (stem, stem + "e"):
                ids.extend(row["id"] for row in exact_nodes(conn, form, file, limit=2))
        for path in sorted(filenames)[:4]:
            ids.extend(row[0] for row in conn.execute(
                "SELECT id FROM graph_nodes WHERE path=? AND line IS NOT NULL ORDER BY line,id LIMIT 4", (path,)
            ))
    requested = set(re.findall(r"\b\w+\b", task))
    ranked = {}
    seeds = []

    def consider(node, role):
        code, clipped = lookup.source_excerpt(project, node, node["stamp"], limit=800, sources=sources)
        if not code:
            return False
        name = search_routing.terms(node["name"])
        body = search_routing.terms(code)
        path = PurePosixPath(node["path"])
        named = node["name"] in requested
        explicit_file = path.name in filenames or node["path"] in filenames
        path_terms = search_routing.terms(path.stem)
        path_terms.update(w[:-1] for w in tuple(path_terms) if w.endswith("s"))
        path_match = path_terms & task_terms
        preserve = bool((name | path_terms) & protected)
        role_match = (role != "match" and role.split()[0] in task_terms) or (
            role.startswith("caller") and bool({"calling", "caller", "callers"} & task_terms)
        )
        matches = [sorted(g & name)[0] for g in groups if g & name]
        usage = [sorted(g & body)[0] for g in groups if g & body and not g & name]
        score = (16 * explicit_file + 4 * named + 12 * role_match + 3 * len(matches) + min(4, len(usage))
                 + 2 * (role == "match") + 4 * len(path_match))
        reasons = [role]
        if role.startswith("possible field contract"):
            score += 6
            reasons.append("check both reader and writer")
        if preserve:
            reasons.append("mentioned for preservation")
        if explicit_file:
            reasons.append("file named in task")
        elif path_match:
            reasons.append("file matches " + ", ".join(sorted(path_match)))
        if named:
            reasons.append("symbol named in task")
        if matches:
            reasons.append("name matches " + ", ".join(matches[:5]))
        if usage:
            reasons.append("source matches " + ", ".join(usage[:5]))
        card = lookup._location(node) | dict(reasons=reasons, code=code[:360])
        if clipped or len(code) > 360:
            card["code_truncated"] = True
        if path not in ranked or (not preserve, score) > (not ranked[path][3], ranked[path][0]):
            ranked[path] = (score, card, node, preserve)
        return True

    for key in list(dict.fromkeys(ids))[:32]:
        node = conn.execute(
            f"{lookup.CODE_ROWS} WHERE n.id=? AND {lookup.SCOPE_FILTERS[scope]} "
            "AND (? IS NULL OR n.path=?)", (key, file, file),
        ).fetchone()
        if node and consider(node, "match"):
            seeds.append(node)
    # Test-discovery tasks must be able to see test files even when the
    # caller used the ordinary code scope.
    eng = query_intelligence.analyze(task, explicit_file=file)
    effective_scope = "all" if eng.intent in ("test_discovery", "mixed") and scope == "code" and not file else scope
    for node in seeds[:8]:
        for peer, role, _ in _links(conn, node, effective_scope, file):
            consider(peer, f"{role} of {node['name']}")
    # Bounded second hop: contracts and tests one step beyond direct links,
    # with hub suppression inside the traversal.
    try:
        expanded = engineering_graph.expand(
            conn, [node["id"] for node in seeds[:8]], effective_scope,
            max_hops=2, max_nodes=120, intent=eng.intent)
    except Exception:
        expanded = []
    for peer in expanded:
        if peer["path"] in ranked:
            continue
        row = conn.execute(
            f"{lookup.CODE_ROWS} WHERE n.id=? AND {lookup.SCOPE_FILTERS[effective_scope]} "
            "AND (? IS NULL OR n.path=?)", (peer["id"], file, file),
        ).fetchone()
        if row is not None:
            if row["line"] is None:
                rep = file_index.representative_node(conn, row["path"])
                if rep is not None and rep["line"] is not None:
                    row = conn.execute(
                        f"{lookup.CODE_ROWS} WHERE n.id=?", (rep["id"],)).fetchone() or row
            via = peer.get("via") or ()
            anchor_name = via[0][0] if via else "seed"
            consider(row, f"{(peer.get('relation') or 'references').lower()} via {anchor_name}")
    # When a format changes there may be no call linking its writer and reader.
    # Query only the existing scoped index and confirm both sides from fresh excerpts.
    if mode != "exact" and not file and task_terms & {
        "format", "field", "schema", "payload", "contract", "record", "key", "serialization",
    }:
        for _, card, node, keep in sorted(ranked.values(), key=lambda item: -item[0])[:3]:
            if keep or node["language"] != "python":
                continue
            writes, reads = _field_access(card["code"])
            keys = sorted(writes | reads)[:6]
            if not keys:
                continue
            for peer in lookup.body_nodes(conn, " ".join(keys), scope):
                if peer["path"] == node["path"] or peer["language"] != "python":
                    continue
                known = ranked.get(PurePosixPath(peer["path"]))
                if known and (known[3] or len(known[1]["reasons"]) > 1):
                    continue  # A possible shared key must not replace stronger task evidence.
                code, _ = lookup.source_excerpt(project, peer, peer["stamp"], limit=800, sources=sources)
                if not code:
                    continue
                other_writes, other_reads = _field_access(code)
                shared = sorted((writes & other_reads) | (reads & other_writes))
                if shared:
                    consider(peer, "possible field contract with " + node["path"] + " via " + ", ".join(shared[:3]))

    if not ranked:
        return [{"status": "not_found"}]
    ordered = sorted(ranked.values(), key=lambda entry: (entry[3], -entry[0]))
    top, best, node, protected_best = ordered[0]
    if protected_best:
        return [{"status": "not_found", "reason": "Only files marked for preservation matched."}]
    tied = len(ordered) > 1 and not ordered[1][3] and ordered[1][0] == top
    best["status"] = "ambiguous" if tied else "suggested"
    best["candidate_files"] = len(ordered)
    related_files = [c["file"] for _, c, _, keep in ordered[1:4] if not keep and len(c["reasons"]) > 1]
    if related_files and (not tied or ordered[1][2]["name"] != node["name"]):
        best["review_together"] = [best["file"], *related_files]
        inferred = [
            {"file": c["file"], "line": c["lines"][0], "symbol": c["symbol"], "excerpt": c["code"][:140]}
            for _, c, _, keep in ordered[1:4] if not keep and c["file"] in related_files
            and c["reasons"][0].startswith("possible field contract")
        ]
        if inferred:
            best["peer_context"] = inferred
    if len(ordered) > 4:
        best["more"] = True
    related = list(connections(conn, project, node, scope, file, sources))
    if related:
        best["related"] = related
    return [card for _, card, _, _ in ordered[:4]]
