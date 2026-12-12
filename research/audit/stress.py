"""Local contract checks. Generated changes are scripted, never counted as agent completions."""
from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from memory import change_impact, episodic, session_context, store, task_library, structural
from trace_memory.project import init_project

TOPICS = ("invoices", "shipments", "receipts", "orders", "notices", "refunds", "reports", "receivers",
          "shipyards", "listings", "tickets", "meters", "trains", "buses", "schedules", "providers",
          "laptops", "stations", "screens", "outlets")


def write(root, path, code):
    dest = root / path
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(code, encoding="utf-8")
    return dest


def check(root, topic, i):
    # Dependency depth, import spelling, directory and same-name decoys vary independently.
    depth = 1 + i % 4
    module = "pkg" + str(i)
    entry = f"{module}/base.py"
    prefix = f"from {module}." if i % 2 else "from ."
    original = "def price(x): return x * 3\ndef other(x): return x\n"
    src = write(root, entry, original)
    write(root, f"{module}/__init__.py", "")
    write(root, "noise.py", "def price(x): return 77\n")
    targets = []
    prev, sym = "base", "price"
    for n in range(depth):
        file = f"{module}/step{n}.py"
        alias = f"worker{n}" if (n + i) % 3 else sym
        renamed = " as " + alias if alias != sym else ""
        write(root, file, f"{prefix}{prev} import {sym}{renamed}\ndef apply{n}(x): return {alias}(x)\n")
        targets.append(file)
        prev, sym = f"step{n}", f"apply{n}"
    write(root, "left.py", "from right import go\ndef run(): return go()\n")
    write(root, "right.py", "from left import run\ndef go(): return run()\n")
    init_project(root)
    with closing(store.connect(root / ".agent-memory/memory.db")) as conn:
        def affected(selector, steps=5):
            return [row["path"] for row in change_impact.query(conn, selector, depth=steps)["affected"]]

        def record(token, *, type="decision", task=None, **attrs):
            return episodic.record_event(conn, type=type, repo=topic, file=entry, symbol="price",
                                         payload={"message": token, **attrs}, project_root=root, task_id=task)

        def recall(token):
            return session_context.search_context(conn, token, limit=5, project_root=root)

        def ids(token):
            return [r["id"] for r in recall(token)]

        selector = entry + "::price"
        graph = dict(direct=affected(selector, 1) == targets[:1], chain=affected(selector) == targets,
                     ambiguous=change_impact.query(conn, "price")["status"] == "ambiguous",
                     cycle=["left.py", "right.py"] in getattr(change_impact, "cycles", lambda _: {"groups": []})(conn)["groups"])
        decision = record(f"Round all {topic} at the end")
        failure = record(f"Do not truncate {topic} before the total", type="attempt")
        active = record(f"Use decimal precision for {topic}", supersedes=decision)
        decoy = record(f"Use private precision for {topic}", task=task_library.create_task(conn, "Other task")["id"])
        memory = dict(active=active in ids(f"precision {topic}"), retired=decision not in ids(topic),
                      failed=failure in ids(f"truncate {topic}"), scoped=decoy not in ids(topic),
                      reject=not ids("nonexistentquartz"))
        old = src.stat().st_mtime_ns
        src.write_text(original.replace("* 3", "* 4"))
        os.utime(src, ns=(old, old))
        memory["rapid"] = any("stale" in r.get("freshness", "") for r in recall(topic) if r["id"] == active)
        src.write_text(original.replace("other", "unrelated"))
        memory["unrelated"] = any(not r.get("freshness") for r in recall(topic) if r["id"] == active)
        src.write_text(original.replace("price", "new_price"))
        structural.ensure_structural_memory(root)
        graph["rename"] = change_impact.query(conn, selector)["status"] == "not_found"
        src.write_text(original)
        (root / "right.py").write_text("def go(): return 1\n")
        structural.ensure_structural_memory(root)
        graph["restored"] = affected(selector) == targets and not getattr(
            change_impact, "cycles", lambda _: {"groups": []})(conn)["groups"]
        return dict(topic=topic, graph=graph, memory=memory)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        results = [check(Path(temp).resolve() / topic, topic, i) for i, topic in enumerate(TOPICS)]
    Path(sys.argv[1]).write_text(json.dumps(results, indent=2))
    for kind in ("graph", "memory"):
        print(kind, {k: sum(row[kind][k] for row in results) for k in results[0][kind]})
