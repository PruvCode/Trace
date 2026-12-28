"""Every use of one of TRACE's own modules must exist and accept the arguments it is given.

Memory code catches errors so that it never breaks an agent. A misspelled call therefore fails silently: a freshness
check that never existed was read as "nothing changed" from v0.1.2 to v0.1.7.
"""

import ast
import importlib
import inspect
from pathlib import Path

import memory
import trace_memory

ROOTS = [Path(package.__file__).parent for package in (memory, trace_memory)]


def _load(name):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def _modules(tree, path, root):
    """Names in a file that always mean one of TRACE's modules."""
    found, other = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package = [root.name, *path.relative_to(root).parts[:-1]]
                base = ".".join([*package[:len(package) - node.level + 1], *filter(None, [base])])
            for alias in node.names:
                module = _load(f"{base}.{alias.name}") if base.split(".")[0] in ("memory", "trace_memory") else None
                if inspect.ismodule(module):
                    found.setdefault(alias.asname or alias.name, set()).add(module)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            other.add(node.id)
        elif isinstance(node, ast.arg):
            other.add(node.arg)
    return {name: next(iter(modules)) for name, modules in found.items() if len(modules) == 1 and name not in other}


def problems(source, path, root):
    tree = ast.parse(source)
    modules = _modules(tree, path, root)
    calls = {id(node.func): node for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules):
            continue
        module, call = modules[node.value.id], calls.get(id(node))
        if not hasattr(module, node.attr):
            yield f"{path.name}:{node.lineno} {module.__name__}.{node.attr} does not exist"
        elif call and not any(isinstance(a, ast.Starred) for a in call.args) and all(k.arg for k in call.keywords):
            try:
                signature = inspect.signature(getattr(module, node.attr))
            except (TypeError, ValueError):
                continue
            try:
                signature.bind(*call.args, **{k.arg: None for k in call.keywords})
            except TypeError as exc:
                yield f"{path.name}:{node.lineno} {module.__name__}.{node.attr}: {exc}"


def test_every_internal_call_can_work():
    assert [found for root in ROOTS for path in sorted(root.rglob("*.py"))
            for found in problems(path.read_text(encoding="utf-8"), path, root)] == []


def test_the_scan_finds_the_reported_mistakes():
    source = ("from memory import freshness, episodic\n"
              "freshness.check_event_freshness(1, 2)\nepisodic.superseded_ids(1)\nfreshness.check(1)\nfreshness.check(1, 2, 3, 4)\n")
    assert [text.split(" ", 1)[1].split(":")[0] for text in problems(source, ROOTS[0] / "x.py", ROOTS[0])] == [
        "memory.freshness.check_event_freshness does not exist", "memory.episodic.superseded_ids does not exist", "memory.freshness.check"]
