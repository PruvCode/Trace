"""Structural declarations and conservative links for additional source formats."""
from functools import lru_cache
from importlib import import_module
from pathlib import PurePosixPath
import posixpath

from tree_sitter import Language, Parser

from memory.graph_model import Definition, Fragment, Observation

LANGUAGES = {
    ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".h": "c",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".md": "markdown", ".markdown": "markdown", ".sql": "sql",
}
_KINDS = {
    "function_definition": "function", "function_declaration": "function", "function_item": "function",
    "method_declaration": "method", "constructor_declaration": "method",
    "class_declaration": "class", "class_specifier": "class", "interface_declaration": "interface",
    "struct_item": "struct", "enum_item": "enum", "trait_item": "trait", "type_spec": "type",
    "const_item": "constant", "mod_item": "module_declaration", "record_declaration": "class",
    "create_table": "table", "create_view": "view", "create_index": "index",
    "atx_heading": "heading", "setext_heading": "heading",
}


@lru_cache(maxsize=8)
def _grammar(name):
    return Language(import_module("tree_sitter_" + name).language())


def _text(node):
    return node.text.decode("utf8", "replace") if node else ""


def _name(node, kind):
    if kind == "heading":
        return node.child_by_field_name("heading_content")
    if kind in ("table", "view"):
        return next((n for n in node.named_children if n.type == "object_reference"), None)
    if kind == "index":
        return node.child_by_field_name("column")
    if node.type == "function_definition":
        child = node.child_by_field_name("declarator")
        while child and child.child_by_field_name("declarator"):
            child = child.child_by_field_name("declarator")
        return child
    return node.child_by_field_name("name")


def extract(source, suffix):
    lang = LANGUAGES[suffix]
    stack = [Parser(_grammar(lang)).parse(source).root_node]
    fragment = Fragment([], [], [], {}, [])
    lines = source.split(b"\n")
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.named_children))
        kind = _KINDS.get(node.type)
        line, column = node.start_point.row + 1, node.start_point.column + 1
        if kind:
            token = _name(node, kind)
            name = _text(token).strip().strip('"`')
            if not name or len(name) > 512 or "\n" in name:
                continue
            end = node.parent.end_point if kind == "heading" else node.end_point
            end_line, end_col = end.row + 1, end.column + 1
            if end.column == 0 and end.row >= line:
                end_line, end_col = end.row, len(lines[end.row - 1]) + 1
            fragment.definitions.append(Definition(name, kind, line, column, end_line, end_col))
            fragment.symbols.append((name, kind, line, ""))
            if node.type == "mod_item" and not node.child_by_field_name("body"):
                fragment.observations.append(Observation("imports", name, line, column, name))
        if node.type in ("call_expression", "method_invocation"):
            target = node.child_by_field_name("function") or node.child_by_field_name("name")
            if target and target.type == "identifier" and not node.child_by_field_name("object"):
                name = _text(target)
                fragment.observations.append(Observation("calls", name, line, column, "", name))
        elif node.type == "preproc_include":
            path = _text(node.child_by_field_name("path"))
            if path.startswith('"'):
                fragment.observations.append(Observation("imports", path[1:-1], line, column, path[1:-1]))
        elif node.type == "object_reference" and node.parent.type in ("relation", "column_definition", "create_index"):
            name = _text(node).strip('"`')
            fragment.observations.append(Observation("references", name, line, column, "", name))
    return fragment


def targets(fragments):
    """Only follow unique static targets in the supported scope."""
    names = {}
    for path, fragment in fragments.items():
        for d in fragment.definitions:
            if d.kind in ("function", "method", "table", "view"):
                scope = "sql" if d.kind in ("table", "view") else path
                names.setdefault((scope, d.name), []).append((path, d.name, d.line))
    for path, fragment in fragments.items():
        for obs in fragment.observations:
            if obs.kind == "imports":
                base = posixpath.normpath(posixpath.join(posixpath.dirname(path), obs.module))
                options = [base + ".rs", base + "/mod.rs"] if PurePosixPath(path).suffix == ".rs" else [base]
                found = [(file, "", 0) for file in options if file in fragments]
            else:
                found = names.get(("sql" if obs.kind == "references" else path, obs.symbol), ())
            yield path, obs, found[0] if len(found) == 1 else (None, "", 0)
