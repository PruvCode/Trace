"""Tree-sitter extraction for JavaScript, TypeScript and Astro script sections."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

import tree_sitter_html
import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser

from memory.graph_model import ClassMethod, Definition, Fragment, Observation

JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".gs")
TS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
WEB_SUFFIXES = JS_SUFFIXES + TS_SUFFIXES + (".astro",)
DECLARATIONS = {
    "function_declaration": "function", "generator_function_declaration": "function",
    "class_declaration": "class", "interface_declaration": "interface", "type_alias_declaration": "type",
    "enum_declaration": "enum", "variable_declarator": "variable", "method_definition": "method",
}


@dataclass
class WebFile:
    symbols: list[tuple[str, str, int]] = field(default_factory=list)
    imports: list[tuple[str, str, int]] = field(default_factory=list)
    exports: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    calls: list[tuple[str, str, int]] = field(default_factory=list)
    definitions: list[Definition] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)
    reexports: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    class_methods: list[ClassMethod] = field(default_factory=list)


@lru_cache(maxsize=4)
def _language(dialect: str) -> Language:
    grammars = {
        "html": tree_sitter_html.language, "js": tree_sitter_javascript.language,
        "ts": tree_sitter_typescript.language_typescript, "tsx": tree_sitter_typescript.language_tsx,
    }
    return Language(grammars[dialect]())


def _walk(node):
    stack = [node]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(item.named_children))


def _text(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _sections(source: bytes, suffix: str):
    if suffix != ".astro":
        dialect = "tsx" if suffix == ".tsx" else "ts" if suffix in TS_SUFFIXES else "js"
        yield source, 0, 0, dialect
        return
    frontmatter = re.match(rb"(?:\xef\xbb\xbf)?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", source, re.S | re.M)
    offset = 0
    if frontmatter:
        yield frontmatter[1], 1, 0, "ts"
        offset = source.count(b"\n", 0, frontmatter.end())
        source = source[frontmatter.end():]
    parser = Parser(_language("html"))
    pending = [(source, offset)]
    while pending:
        markup, offset = pending.pop()
        tree = parser.parse(markup)
        for node in _walk(tree.root_node):
            if node.type != "script_element":
                continue
            tag = node.named_children[0]
            attributes = {
                _text(child.named_children[0]).lower(): _text(child.named_children[-1]).strip("'\"").lower()
                for child in tag.named_children if child.type == "attribute" and child.named_child_count
            }
            raw = next((child for child in node.named_children if child.type == "raw_text"), None)
            if raw is None:
                continue
            text = markup[raw.start_byte:raw.end_byte]
            if attributes.get("type", "") in ("", "module", "text/javascript", "application/javascript"):
                # Tuple indexing avoids the Point property refcount bug in tree-sitter 0.26.0.
                row, column = raw.start_point
                yield text, offset + row, column, "ts"
            elif "set:html" in attributes:
                # shortcut: recover scripts after Astro's self-closing data tags until a native Astro grammar is bundled.
                closing = re.search(rb"(?m)^[ \t]*/>[ \t]*\r?$", text)
                if closing and b"<script" in text[closing.end():].lower():
                    start = raw.start_byte + closing.end()
                    pending.append((markup[start:node.end_byte], offset + markup.count(b"\n", 0, start)))


def _binding_names(pattern):
    if pattern is None:
        return
    if pattern.type in ("identifier", "shorthand_property_identifier_pattern"):
        yield _text(pattern)
    elif pattern.type in ("object_pattern", "array_pattern", "rest_pattern", "formal_parameters"):
        for child in pattern.named_children:
            yield from _binding_names(child)
    elif pattern.type in ("assignment_pattern", "object_assignment_pattern"):
        yield from _binding_names(pattern.child_by_field_name("left"))
    elif pattern.type == "pair_pattern":
        yield from _binding_names(pattern.child_by_field_name("value"))
    elif pattern.type in ("required_parameter", "optional_parameter"):
        yield from _binding_names(pattern.child_by_field_name("pattern"))


def _imports(statement, module: str, include_types: bool = False):
    clause = next((child for child in statement.named_children if child.type == "import_clause"), None)
    if clause is None or (not include_types and any(child.type == "type" for child in statement.children)):
        return
    for node in clause.named_children:
        if node.type == "identifier":
            yield _text(node), (module, "default"), node
        elif node.type == "namespace_import" and node.named_child_count:
            alias = node.named_children[-1]
            yield _text(alias), (module, "*"), alias
        elif node.type == "named_imports":
            for item in node.named_children:
                if item.type == "import_specifier" and (include_types or not any(child.type == "type" for child in item.children)):
                    name = item.child_by_field_name("name")
                    if name is not None and not name.is_missing:
                        alias = item.child_by_field_name("alias") or name
                        yield _text(alias), (module, _text(name)), alias


def _declared(statement):
    if statement is None:
        return
    if statement.type in ("lexical_declaration", "variable_declaration"):
        for child in statement.named_children:
            yield from _declared(child)
    elif statement.type in DECLARATIONS:
        name = statement.child_by_field_name("name")
        if name is not None and name.type in ("identifier", "type_identifier"):
            yield _text(name), name.start_point[0]


def _position(point, offset, first_column):
    row, column = point
    return row + offset + 1, column + (first_column if row == 0 else 0) + 1


def _export_names(statement):
    if any(child.type == "type" for child in statement.children):
        return
    clause = next((node for node in statement.named_children if node.type == "export_clause"), None)
    if clause is not None:
        for item in clause.named_children:
            if item.type == "export_specifier" and not any(child.type == "type" for child in item.children):
                name = _text(item.child_by_field_name("name"))
                if name:
                    yield _text(item.child_by_field_name("alias")) or name, name


def _default_function(value):
    while value is not None:
        if value.type in ("arrow_function", "function_expression", "generator_function"):
            return value
        if value.type == "parenthesized_expression":
            value = next((child for child in value.named_children if child.type != "comment"), None)
        elif value.type == "binary_expression" and _text(value.child_by_field_name("operator")) == "&&":
            value = value.child_by_field_name("right")
        else:
            break
    return None


def _statement_bindings(tree, result: WebFile, offset: int, first_column: int):
    imports = {}
    type_imports = {}
    top_level = {}
    pending = []
    for statement in tree.named_children:
        declaration = statement.child_by_field_name("declaration") if statement.type == "export_statement" else statement
        for name, row in _declared(declaration):
            top_level.setdefault(name, []).append(row + offset + 1)
            if statement.type == "export_statement":
                public = "default" if any(child.type == "default" for child in statement.children) else name
                result.exports.setdefault(public, []).append((name, row + offset + 1))
        if statement.type not in ("import_statement", "export_statement"):
            continue
        source = statement.child_by_field_name("source")
        if source is not None:
            value = _text(source)
            if len(value) < 2 or value[0] not in "'\"" or "\\" in value:
                continue
            module = value[1:-1]
            kind = "imports" if statement.type == "import_statement" else "re-exports"
            line, column = _position(source.start_point, offset, first_column)
            result.imports.append((kind, module, line))
            result.observations.append(Observation(kind, module, line, column, module))
            for alias, binding, _token in _imports(statement, module):
                imports.setdefault(alias, []).append(binding)
            for alias, binding, token in _imports(statement, module, include_types=True):
                type_imports.setdefault(alias, []).append(binding)
                if binding[1] != "*":
                    location = _position(token.start_point, offset, first_column)
                    result.observations.append(Observation("references", alias, *location, *binding))
            if statement.type == "export_statement":
                for public, name in _export_names(statement):
                    result.reexports.setdefault(public, []).append((module, name))
                direct = {child.type for child in statement.children}
                if "*" in direct and "type" not in direct:
                    result.reexports.setdefault("*", []).append((module, "*"))
        elif statement.type == "export_statement":
            pending.extend(_export_names(statement))
            value = statement.child_by_field_name("value")
            if value is not None and any(c.type == "default" for c in statement.children):
                if value.type == "identifier":
                    pending.append(("default", _text(value)))
                elif value.type in ("object", "parenthesized_expression", "ternary_expression") and not _default_function(value):
                    start = _position(statement.start_point, offset, first_column)
                    end = _position(statement.end_point, offset, first_column)
                    result.symbols.append(("default", "variable", start[0]))
                    result.definitions.append(Definition("default", "variable", *start, *end))
                    result.exports.setdefault("default", []).append(("default", start[0]))
                elif (function := _default_function(value)) is not None:
                    name = _text(function.child_by_field_name("name")) or "default"
                    start = _position(statement.start_point, offset, first_column)
                    end = _position(statement.end_point, offset, first_column)
                    result.symbols.append((name, "function", start[0]))
                    result.definitions.append(Definition(name, "function", *start, *end))
                    result.exports.setdefault("default", []).append((name, start[0]))
    for public, name in pending:
        if name in top_level:
            result.exports.setdefault(public, []).extend((name, row) for row in top_level[name])
        elif len(imports.get(name, ())) == 1 and imports[name][0][1] != "*":
            result.reexports.setdefault(public, []).append(imports[name][0])
    return imports, type_imports, top_level


_FUNCTION_SCOPES = {"function_declaration", "generator_function_declaration", "function_expression",
                    "generator_function", "arrow_function", "method_definition"}
_THIS_BOUNDARIES = _FUNCTION_SCOPES - {"arrow_function"}
_BLOCK_SCOPES = {"statement_block", "for_statement", "for_in_statement", "switch_body", "internal_module"}
_NONCALLABLE_INITIALIZERS = {"number", "string", "true", "false", "null", "array", "object", "new_expression"}


def _declaration_scope(node):
    parent = node.parent
    scopes = _FUNCTION_SCOPES | {"program"}
    if node.type != "variable_declarator" or (parent is not None and parent.type != "variable_declaration"):
        scopes |= _BLOCK_SCOPES
    while parent is not None and parent.type not in scopes:
        parent = parent.parent
    return parent


def _is_shadowed(name, node, scoped):
    while node is not None:
        if name in scoped.get(node, ()):
            return True
        node = node.parent
    return False


def _nearest_binding_scope(name, node, scoped):
    while node is not None and name not in scoped.get(node, ()):
        node = node.parent
    return node


def _own_method_scope(node):
    while node is not None:
        if node.type == "method_definition":
            return node if node.parent.type == "class_body" else None
        if node.type in _THIS_BOUNDARIES:
            return None
        node = node.parent
    return None


def _member_key(node):
    name = node.child_by_field_name("name") or node.child_by_field_name("property")
    return _text(name), any(child.type == "static" for child in node.children)


def _this_target(expression, name, method_lines):
    method = _own_method_scope(expression)
    if method is None:
        return 0
    key = name, _member_key(method)[1]
    return method_lines.get((method.parent, key), 0)


def _named_member(receiver, name, scoped, imports, instances, assigned_receivers):
    base = _text(receiver)
    scope = _nearest_binding_scope(base, receiver, scoped)
    if (scope, base, name) in assigned_receivers:
        return None
    candidates = scoped.get(scope, {}).get(base, ())
    if len(candidates) == 1 and (constructor := instances.get((scope, base))) is not None:
        base = _text(constructor)
        scope = _nearest_binding_scope(base, constructor, scoped)
        candidates = scoped.get(scope, {}).get(base, ())
        static = False
    else:
        static = True
    bindings = imports.get(base, ())
    if scope is None and len(bindings) == 1 and bindings[0][1] != "*":
        module, symbol = bindings[0]
        return module, symbol, 0, static
    if len(candidates) == 1 and candidates[0]:
        return "", base, candidates[0], static
    return None


def _call_target(node, imports, scoped):
    if node is None:
        return "", None
    if node.type == "identifier":
        name = base = _text(node)
    elif node.type == "member_expression":
        obj, prop = node.child_by_field_name("object"), node.child_by_field_name("property")
        name = _text(prop)
        base = _text(obj) if obj is not None and obj.type == "identifier" else ""
    else:
        return "", None
    bindings = imports.get(base, ())
    if len(bindings) != 1 or _is_shadowed(base, node, scoped):
        return name, None
    module, imported = bindings[0]
    if node.type == "member_expression":
        return name, (module, name) if imported == "*" else None
    return name, (module, imported) if imported != "*" else None


def _heritage(node, imports, local, shadowed, offset, first_column):
    if node.type not in ("extends_clause", "extends_type_clause", "implements_clause", "class_heritage"):
        return
    kind = "implements" if node.type == "implements_clause" else "extends"
    for child in node.named_children:
        target = child.child_by_field_name("name") if child.type == "generic_type" else child
        if target is None or target.type not in ("identifier", "type_identifier"):
            continue
        label = _text(target)
        bindings = imports.get(label, [])
        if len(bindings) == 1 and not shadowed[label] and bindings[0][1] != "*":
            module, symbol = bindings[0]
        elif not bindings and len(local.get(label, [])) == shadowed[label] == 1:
            module, symbol = "", label
        else:
            module, symbol = None, None
        line, column = _position(target.start_point, offset, first_column)
        yield Observation(kind, label, line, column, module, symbol)


def extract(source: bytes, suffix: str) -> Fragment:
    result = WebFile()
    for section, offset, first_column, dialect in _sections(source, suffix):
        parser = Parser(_language(dialect))
        tree = parser.parse(section)
        # Flow-annotated JavaScript shares generic function syntax with TSX.
        if dialect == "js" and tree.root_node.has_error and re.search(rb"@flow\b", section[:2048]):
            alternate = Parser(_language("tsx")).parse(section)
            if sum(n.is_error or n.is_missing for n in _walk(alternate.root_node)) < sum(
                n.is_error or n.is_missing for n in _walk(tree.root_node)
            ):
                tree = alternate
        root = tree.root_node
        imports, type_imports, local = _statement_bindings(root, result, offset, first_column)
        shadowed: Counter[str] = Counter()
        scoped = {}
        instances = {}
        bodies, assignments, observations, objects = [], [], [], []
        for node in _walk(root):
            if node.type == "class_body":
                bodies.append(node)
            elif node.type == "object" and node.parent.type in ("variable_declarator", "export_statement"):
                objects.append(node)
            elif node.type in ("assignment_expression", "augmented_assignment_expression", "update_expression"):
                assignments.append(node)
            elif node.type in ("call_expression", "new_expression", "extends_clause", "extends_type_clause",
                               "implements_clause", "class_heritage"):
                observations.append(node)
            kind = DECLARATIONS.get(node.type)
            if kind:
                name = node.child_by_field_name("name")
                if name is not None and name.type in (
                    "identifier", "type_identifier", "property_identifier", "private_property_identifier",
                ):
                    declared = _text(name)
                    binding_line = name.start_point[0] + offset + 1
                    if node.type != "method_definition":
                        shadowed[declared] += 1
                    if node.type == "variable_declarator":
                        value = node.child_by_field_name("value")
                        if value is None or value.type in _NONCALLABLE_INITIALIZERS:
                            binding_line = 0
                        if value is not None and value.type in ("arrow_function", "function_expression"):
                            kind = "function"
                        if (value is not None and value.type == "new_expression"
                                and any(child.type == "const" for child in node.parent.children)):
                            constructor = value.child_by_field_name("constructor")
                            if constructor is not None and constructor.type == "identifier":
                                instances[_declaration_scope(node), declared] = constructor
                    if kind not in ("type", "interface", "method"):
                        definitions = scoped.setdefault(_declaration_scope(node), {})
                        definitions.setdefault(declared, []).append(
                            binding_line if kind in ("function", "class", "variable") else 0
                        )
                    result.symbols.append((_text(name), kind, name.start_point[0] + offset + 1))
                    result.definitions.append(Definition(_text(name), kind,
                        *_position(name.start_point, offset, first_column), *_position(node.end_point, offset, first_column)))
                elif node.type == "variable_declarator":
                    names = list(_binding_names(name))
                    shadowed.update(names)
                    for name in names:
                        scoped.setdefault(_declaration_scope(node), {}).setdefault(name, []).append(0)
            elif node.type == "internal_module":
                name = node.child_by_field_name("name")
                if name is not None and name.type in ("identifier", "nested_identifier"):
                    result.definitions.append(Definition(_text(name), "namespace",
                        *_position(name.start_point, offset, first_column), *_position(node.end_point, offset, first_column)))
            if node.type in ("formal_parameters", "catch_clause", "arrow_function", "function_expression"):
                param = node if node.type == "formal_parameters" else node.child_by_field_name("parameter")
                names = list(_binding_names(param))
                if node.type == "function_expression":
                    names.extend(_binding_names(node.child_by_field_name("name")))
                shadowed.update(names)
                scope = node.parent if node.type == "formal_parameters" else node
                for name in names:
                    scoped.setdefault(scope, {}).setdefault(name, []).append(0)
        assigned_members = set()
        assigned_receivers = set()
        for node in assignments:
            target = node.child_by_field_name("left") or node.child_by_field_name("argument")
            if target is None:
                continue
            if target.type == "member_expression":
                receiver = target.child_by_field_name("object")
                name = _text(target.child_by_field_name("property"))
                method = _own_method_scope(target)
                if receiver is not None and receiver.type == "this" and method is not None:
                    assigned_members.add((method.parent, (name, _member_key(method)[1])))
                elif receiver is not None and receiver.type == "identifier":
                    base = _text(receiver)
                    scope = _nearest_binding_scope(base, receiver, scoped)
                    assigned_receivers.add((scope, base, name))
            else:
                for name in _binding_names(target):
                    scope = _nearest_binding_scope(name, target, scoped)
                    scoped.setdefault(scope or root, {}).setdefault(name, []).append(0)
        for obj in objects:
            declaration = obj.parent
            owner = declaration.child_by_field_name("name")
            if declaration.type == "export_statement":
                base, start = "default", declaration.start_point
            elif owner and owner.type == "identifier":
                base, start = _text(owner), owner.start_point
            else:
                continue
            keys = Counter(_text(item.child_by_field_name("key") or item.child_by_field_name("name"))
                           for item in obj.named_children)
            dynamic = any(item.type == "spread_element" or any(c.type == "computed_property_name"
                          for c in item.named_children) for item in obj.named_children)
            for item in obj.named_children:
                key = item.child_by_field_name("key") or item.child_by_field_name("name")
                if not key or key.type != "property_identifier":
                    continue
                name = _text(key)
                position = _position(key.start_point, offset, first_column)
                if item.type == "pair" and _default_function(item.child_by_field_name("value")):
                    result.symbols.append((name, "method", position[0]))
                    result.definitions.append(Definition(name, "method", *position,
                                                         *_position(item.end_point, offset, first_column)))
                elif item.type != "method_definition" or any(c.type in ("get", "set") for c in item.children):
                    continue
                if keys[name] == 1 and not dynamic:
                    result.class_methods.append(ClassMethod(base, start[0] + offset + 1, name, position[0], True))
        method_lines = {}
        for body in bodies:
            members = {}
            for member in body.named_children:
                key = _member_key(member)
                if key[0]:
                    members.setdefault(key, []).append(member)
            owner = body.parent.child_by_field_name("name") if body.parent.type == "class_declaration" else None
            for key, matches in members.items():
                method = matches[0]
                if len(matches) != 1 or (body, key) in assigned_members or method.type != "method_definition":
                    continue
                if any(child.type in ("get", "set") for child in method.children):
                    continue
                line = method.child_by_field_name("name").start_point[0] + offset + 1
                method_lines[body, key] = line
                if owner is not None:
                    result.class_methods.append(ClassMethod(_text(owner), owner.start_point[0] + offset + 1,
                                                            key[0], line, key[1]))
        for node in observations:
            result.observations.extend(_heritage(node, type_imports, local, shadowed, offset, first_column))
            if node.type not in ("call_expression", "new_expression"):
                continue
            callee = node.child_by_field_name("function" if node.type == "call_expression" else "constructor")
            if callee is not None and callee.type == "await_expression" and node.child_by_field_name("type_arguments"):
                callee = callee.named_children[0]  # The grammar reads `await f<T>()` as `(await f)<T>()`.
            name, binding = _call_target(callee, imports, scoped)
            if not name:
                continue
            caller = "<module>"
            parent = node.parent
            while parent is not None:
                if parent.type in ("function_declaration", "method_definition", "generator_function_declaration"):
                    caller = _text(parent.child_by_field_name("name")) or "<anonymous>"
                    break
                if parent.type in ("arrow_function", "function_expression"):
                    owner = parent.parent
                    caller = _text(owner.child_by_field_name("name") or owner.child_by_field_name("key")) or "<anonymous>"
                    break
                parent = parent.parent
            line, column = _position(node.start_point, offset, first_column)
            result.calls.append((caller, name, line))
            definition_line = 0
            member = None
            static_member = False
            if binding is None and callee.type == "identifier":
                scope = _nearest_binding_scope(name, callee, scoped)
                candidates = scoped.get(scope, {}).get(name, ())
                if len(candidates) == 1:
                    definition_line = candidates[0]
            if binding is None and callee.type == "member_expression":
                receiver = callee.child_by_field_name("object")
                if receiver is not None and receiver.type == "this":
                    definition_line = _this_target(callee, name, method_lines)
                elif receiver is not None and receiver.type == "identifier":
                    target = _named_member(receiver, name, scoped, imports, instances, assigned_receivers)
                    if target is not None:
                        module, symbol, definition_line, static_member = target
                        binding, member = (module, symbol), name
            module, symbol = binding or (("", name) if definition_line else (None, None))
            result.observations.append(Observation("calls", name, line, column, module, symbol,
                                                   definition_line=definition_line, member=member,
                                                   static_member=static_member))
    return Fragment(
        result.definitions, [(name, kind, line, "") for name, kind, line in result.symbols],
        [("", kind, module, line) for kind, module, line in result.imports]
        + [(caller, "calls", name, line) for caller, name, line in result.calls],
        result.exports, result.observations, result.reexports,
        class_methods=result.class_methods,
    )
