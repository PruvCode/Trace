"""Collect Python static bindings without executing project code."""

from __future__ import annotations

import ast
from collections import defaultdict
from typing import NamedTuple

from memory.graph_model import ClassMethod, Observation

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITIONS = (*_FUNCTIONS, ast.ClassDef)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class Binding(NamedTuple):
    module: str
    symbol: str | None
    level: int
    line: int
    qualifier: tuple[str, ...] = ()


def _syntax_scopes(tree):
    parents, scopes = {}, {tree: None}
    pending = [(tree, tree)]
    while pending:
        parent, enclosing = pending.pop()
        for field, items in ast.iter_fields(parent):
            if field == "body" and isinstance(parent, (*_DEFINITIONS, ast.Lambda)):
                # Defaults, decorators and annotations stay in the enclosing scope.
                scope = parent
            else:
                scope = parent if isinstance(parent, _COMPREHENSIONS) else enclosing
            for child in items if isinstance(items, list) else (items,):
                if isinstance(child, ast.AST):
                    parents[child], scopes[child] = parent, scope
                    pending.append((child, scope))
    return parents, scopes


def _arguments(node):
    args = node.args
    return [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]


def _receiver(method):
    positional = [*method.args.posonlyargs, *method.args.args]
    if positional and not any(isinstance(item, ast.Name) and item.id == "staticmethod" for item in method.decorator_list):
        return positional[0].arg
    return None


def _attribute_parts(node):
    attributes = []
    while isinstance(node, ast.Attribute):
        attributes.append(node.attr)
        node = node.value
    return (node.id, tuple(reversed(attributes))) if isinstance(node, ast.Name) else ("", ())


def _binding_candidates(name, scope, scopes, bindings, line):
    current = scope
    while current is not None:
        if current == scope or not isinstance(current, ast.ClassDef):
            table = bindings[current]
            if "*" in table:
                return []
            if name in table:
                candidates = table[name]
                if None in candidates or (current == scope and any(binding.line > line for binding in candidates)):
                    return []
                return candidates
        current = scopes[current]
    return []


def _module_class(name, tree, bindings):
    """The class a module-level name always refers to, when it is defined in this module."""
    found = bindings[tree].get(name, ())
    if len(found) == 1 and found[0] and not found[0].module and not found[0].level:
        return next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.lineno == found[0].line), None)
    return None


def _lineage(owner, tree, bindings):
    """A class and its bases. shortcut: single inheritance; resolve the full MRO if multiple bases matter."""
    seen = []
    while owner is not None and owner not in seen:
        seen.append(owner)
        base = owner.bases[0] if len(owner.bases) == 1 else None
        owner = _module_class(base.id, tree, bindings) if isinstance(base, ast.Name) else None
    return seen


def _class_method(owner, member, tree, bindings, written_methods):
    """Line of the method an instance of owner runs, following same-module bases."""
    for owner in _lineage(owner, tree, bindings):
        if (owner, member) in written_methods or "__getattribute__" in bindings[owner]:
            return None
        if member in bindings[owner]:
            break
    candidates = bindings[owner].get(member, ())
    if len(candidates) != 1 or candidates[0] is None or candidates[0].module or candidates[0].level:
        return None
    target = next(
        (
            node
            for node in owner.body
            if isinstance(node, _FUNCTIONS) and node.name == member and node.lineno == candidates[0].line
        ),
        None,
    )
    if target is not None and all(
        isinstance(decorator, ast.Name) and decorator.id in {"classmethod", "staticmethod"}
        for decorator in target.decorator_list
    ):
        return target.lineno
    return None


def _own_method(scope, receiver, member, tree, parents, bindings, written_methods):
    owner = parents.get(scope)
    if not isinstance(scope, _FUNCTIONS) or not isinstance(owner, ast.ClassDef) or _receiver(scope) != receiver:
        return None
    if len(bindings[scope][receiver]) != 1:
        return None
    return _class_method(owner, member, tree, bindings, written_methods)


def _annotated_type(scope, name, bindings):
    """The plain class name annotated on a parameter that is never rebound."""
    if not isinstance(scope, _FUNCTIONS) or len(bindings[scope].get(name, ())) != 1:
        return None
    annotation = next((arg.annotation for arg in _arguments(scope)[:-2] if arg.arg == name), None)
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return annotation.value if annotation.value.isidentifier() else None
    return annotation.id if isinstance(annotation, ast.Name) else None


def facts(tree: ast.Module):
    parents, scopes = _syntax_scopes(tree)
    bindings = defaultdict(lambda: defaultdict(list))
    observations = []
    written_methods = set()
    for node in parents:
        scope = scopes[node]
        direct = parents[node] == scope
        if isinstance(node, ast.Import):
            for item in node.names:
                observations.append(Observation("imports", item.name, node.lineno, node.col_offset + 1, item.name))
                prefix, *rest = item.name.split(".")
                binding = Binding(item.name, None, 0, node.lineno, tuple(rest) if not item.asname else ())
                bindings[scope][item.asname or prefix].append(binding if direct else None)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            observations.append(
                Observation(
                    "imports", "." * node.level + module, node.lineno, node.col_offset + 1, module, level=node.level
                )
            )
            for item in node.names:
                name = item.asname or item.name
                if item.name != "*":
                    observations.append(
                        Observation("references", name, item.lineno, item.col_offset + 1, module, item.name, node.level)
                    )
                bindings[scope][name].append(
                    Binding(module, item.name, node.level, node.lineno) if direct and item.name != "*" else None
                )
        elif isinstance(node, _DEFINITIONS):
            bindings[scope][node.name].append(Binding("", node.name, 0, node.lineno) if direct else None)
        if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
            for arg in _arguments(node):
                if arg is not None:
                    bindings[node][arg.arg].append(None)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if isinstance(parents[node], ast.NamedExpr):
                while isinstance(scope, _COMPREHENSIONS):
                    scope = scopes[scope]
            bindings[scope][node.id].append(None)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                bindings[scope][name].append(None)
                if isinstance(node, ast.Global):
                    bindings[tree][name].append(None)
                else:
                    # Changes through a closure may hit any enclosing function binding.
                    outer = scopes.get(scope)
                    while isinstance(outer, _DEFINITIONS):
                        if isinstance(outer, _FUNCTIONS):
                            bindings[outer][name].append(None)
                        outer = scopes.get(outer)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            bindings[scope][node.name].append(None)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bindings[scope][node.rest].append(None)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            owner = parents.get(scope)
            if (
                isinstance(scope, _FUNCTIONS)
                and isinstance(owner, ast.ClassDef)
                and isinstance(node.value, ast.Name)
                and _receiver(scope) == node.value.id
            ):
                written_methods.add((owner, node.attr))

    exports, reexports, opaque = {}, {}, []
    for name, items in bindings[tree].items():
        if len(items) != 1 or items[0] is None:
            opaque.append(name)
        elif items[0].module or items[0].level:
            item = items[0]
            if item.qualifier:
                opaque.append(name)
            else:
                reexports[name] = [("." * item.level + item.module, item.symbol or "")]
        else:
            exports[name] = [(name, items[0].line)]

    for node in parents:
        scope = scopes[node]
        if isinstance(node, ast.Call):
            candidates, kind = (node.func,), "calls"
        elif isinstance(node, ast.ClassDef):
            candidates, kind = node.bases, "extends"
        else:
            continue
        for value in candidates:
            base, attributes = _attribute_parts(value)
            if not base:
                continue
            label = attributes[-1] if attributes else base
            site = Observation(kind, label, value.lineno, value.col_offset + 1)
            choices = _binding_candidates(base, scope, scopes, bindings, value.lineno)
            if attributes:
                if len(attributes) == 1:
                    function = scope
                    while isinstance(function, _COMPREHENSIONS) and base not in bindings[function]:
                        function = scopes[function]
                    line = _own_method(function, base, label, tree, parents, bindings, written_methods)
                    declared = None if line else _annotated_type(function, base, bindings)
                    if declared:
                        choices = _binding_candidates(declared, scopes[function], scopes, bindings, value.lineno)
                        owner = _module_class(declared, tree, bindings)
                        line = _class_method(owner, label, tree, bindings, written_methods) if owner else None
                    if line:
                        observations.append(site._replace(module="", symbol=label, definition_line=line))
                        continue
                qualifier = attributes[:-1]
                namespaces = {
                    item.module.rsplit(".", len(item.qualifier) - len(qualifier))[0]
                    for item in choices
                    if item.symbol is None and item.qualifier[: len(qualifier)] == qualifier
                }
                if len(namespaces) == 1 and all(item.symbol is None for item in choices):
                    site = site._replace(module=next(iter(namespaces)), symbol=label)
                elif len(choices) == len(attributes) == 1:
                    item = choices[0]
                    if item.symbol and (item.module or item.level):
                        site = site._replace(module=item.module, symbol=item.symbol, level=item.level, member=label)
            elif len(choices) == 1 and choices[0].symbol:
                item = choices[0]
                site = site._replace(
                    module=item.module,
                    symbol=item.symbol,
                    level=item.level,
                    definition_line=item.line if not item.module and not item.level else 0,
                )
            observations.append(site)
    methods = [
        ClassMethod(owner.name, owner.lineno, name, line, False)
        for owner in tree.body if isinstance(owner, ast.ClassDef)
        for name in {node.name for cls in _lineage(owner, tree, bindings) for node in cls.body if isinstance(node, _FUNCTIONS)}
        if (line := _class_method(owner, name, tree, bindings, written_methods))
    ]
    return exports, observations, reexports, opaque, sorted(methods)
