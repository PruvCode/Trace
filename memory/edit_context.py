"""Read-only edit planning from fresh definitions and resolved graph edges."""
from pathlib import PurePosixPath
import re

from memory import lookup, redact, search_routing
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
        raise ValueError("Explicit full-text expressions may contain up to 512 characters.")
    if parsed.file and not parsed.text:
        rows = conn.execute(
            "SELECT n.* FROM graph_nodes n WHERE n.path=? AND n.line IS NOT NULL "
            "ORDER BY n.line,n.id LIMIT 6", (parsed.file,),
        ).fetchall()
    else:
        rows, _ = lookup.discover(conn, parsed, scope, mode)
        if query and not rows and not parsed.literal and not lookup._anchors(parsed.text):
            rows, _ = lookup.discover(conn, search_routing.Query(task, parsed.file, False), scope, mode)
    return [row["id"] for row in rows[:6]], parsed.file


def candidates(conn, project, query, symbols, task, scope, file, mode, sources):
    """Compare a bounded set of definitions and their immediate neighbors by file."""
    ids, file = _seeds(conn, query, symbols, task, scope, file, mode)
    if query and "::" not in query and search_routing.parse(query, file).literal:
        mode = "exact"
    groups = lookup._concepts(task, limit=64)
    filenames = set(re.findall(r"[\w./-]+\.\w+", task))
    # Distinct symbols named in the task can be coupled by a data contract
    # even when neither directly calls the other.
    if not symbols and mode != "exact" and "::" not in query:
        names = dict.fromkeys(re.findall(r"\b(?:[a-zA-Z]\w*_\w+|[a-z]+[A-Z]\w+)\b", task))
        for name in list(names)[:4]:
            ids.extend(row["id"] for row in exact_nodes(conn, name, file, limit=4))
        for path in sorted(filenames)[:4]:
            ids.extend(row[0] for row in conn.execute(
                "SELECT id FROM graph_nodes WHERE path=? AND line IS NOT NULL ORDER BY line,id LIMIT 4", (path,)
            ))
    requested = set(re.findall(r"\b\w+\b", task))
    task_terms = search_routing.terms(task)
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
        role_match = (role != "match" and role.split()[0] in task_terms) or (
            role.startswith("caller") and bool({"calling", "caller", "callers"} & task_terms)
        )
        matches = [sorted(g & name)[0] for g in groups if g & name]
        usage = [sorted(g & body)[0] for g in groups if g & body and not g & name]
        score = (16 * explicit_file + 4 * named + 12 * role_match + 3 * len(matches) + min(4, len(usage))
                 + 2 * (role == "match") + 4 * len(path_match))
        reasons = [role]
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
        if path not in ranked or score > ranked[path][0]:
            ranked[path] = (score, card, node)
        return True

    for key in list(dict.fromkeys(ids))[:32]:
        node = conn.execute(
            f"{lookup.CODE_ROWS} WHERE n.id=? AND {lookup.SCOPE_FILTERS[scope]} "
            "AND (? IS NULL OR n.path=?)", (key, file, file),
        ).fetchone()
        if node and consider(node, "match"):
            seeds.append(node)
    for node in seeds[:4]:
        for peer, role, _ in _links(conn, node, scope, file):
            consider(peer, f"{role} of {node['name']}")
    if not ranked:
        return [{"status": "not_found"}]
    ordered = sorted(ranked.values(), key=lambda entry: -entry[0])
    top, best, node = ordered[0]
    tied = len(ordered) > 1 and ordered[1][0] == top
    best["status"] = "ambiguous" if tied else "suggested"
    best["candidate_files"] = len(ordered)
    if len(ordered) > 4:
        best["more"] = True
    related = list(connections(conn, project, node, scope, file, sources))
    if related:
        best["related"] = related
    return [card for _, card, _ in ordered[:4]]
