"""Tree-sitter parsing: extract import statements and top-level symbols. No LLM involved."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath

import tree_sitter as ts
import tree_sitter_javascript as ts_js
import tree_sitter_python as ts_py
import tree_sitter_typescript as ts_ts

EXT_LANGUAGE = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
}


def language_for(path: str) -> str | None:
    if path.endswith(".d.ts"):
        return None  # type declarations: no runtime imports worth graphing
    return EXT_LANGUAGE.get(PurePosixPath(path).suffix.lower())


@lru_cache
def _parser(lang: str) -> ts.Parser:
    grammar = {
        "python": ts_py.language,
        "javascript": ts_js.language,
        "typescript": ts_ts.language_typescript,
        "tsx": ts_ts.language_tsx,
    }[lang]
    return ts.Parser(ts.Language(grammar()))


@dataclass
class PyImport:
    module: str  # dotted module, may be "" for `from . import x`
    names: list[str] = field(default_factory=list)  # imported names for `from x import a, b`
    level: int = 0  # number of leading dots for relative imports


@dataclass
class ParsedFile:
    py_imports: list[PyImport] = field(default_factory=list)
    js_specifiers: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)


def _text(node: ts.Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text else ""


def _walk(node: ts.Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def parse_source(lang: str, source: bytes) -> ParsedFile:
    tree = _parser(lang).parse(source)
    if lang == "python":
        return _parse_python(tree.root_node)
    return _parse_js(tree.root_node)


# ---------------- Python ----------------


def _parse_python(root: ts.Node) -> ParsedFile:
    out = ParsedFile()
    for node in _walk(root):
        if node.type == "import_statement":
            for child in node.children_by_field_name("name"):
                target = child.child_by_field_name("name") if child.type == "aliased_import" else child
                out.py_imports.append(PyImport(module=_text(target)))
        elif node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            level, module = 0, ""
            if module_node is not None and module_node.type == "relative_import":
                for part in module_node.children:
                    if part.type == "import_prefix":
                        level = _text(part).count(".")
                    elif part.type == "dotted_name":
                        module = _text(part)
            else:
                module = _text(module_node)
            names = []
            for child in node.children_by_field_name("name"):
                target = child.child_by_field_name("name") if child.type == "aliased_import" else child
                names.append(_text(target))
            out.py_imports.append(PyImport(module=module, names=names, level=level))

    for child in root.children:
        node = child
        if node.type == "decorated_definition":
            node = node.child_by_field_name("definition") or node
        if node.type in ("function_definition", "class_definition"):
            name = _text(node.child_by_field_name("name"))
            if name:
                out.symbols.append(name)
    return out


# ---------------- JavaScript / TypeScript ----------------


def _string_value(node: ts.Node | None) -> str | None:
    if node is None or node.type not in ("string", "template_string"):
        return None
    raw = _text(node)
    if len(raw) < 2 or "${" in raw:
        return None
    return raw[1:-1]


def _parse_js(root: ts.Node) -> ParsedFile:
    out = ParsedFile()
    for node in _walk(root):
        if node.type in ("import_statement", "export_statement"):
            spec = _string_value(node.child_by_field_name("source"))
            if spec:
                out.js_specifiers.append(spec)
        elif node.type == "call_expression":
            fn = node.child_by_field_name("function")
            if fn is not None and (fn.type == "import" or (fn.type == "identifier" and _text(fn) == "require")):
                args = node.child_by_field_name("arguments")
                if args is not None and args.named_child_count:
                    spec = _string_value(args.named_children[0])
                    if spec:
                        out.js_specifiers.append(spec)

    for child in root.children:
        node = child
        if node.type == "export_statement":
            node = node.child_by_field_name("declaration") or node
        if node.type in (
            "function_declaration",
            "class_declaration",
            "generator_function_declaration",
            "interface_declaration",
            "type_alias_declaration",
            "enum_declaration",
            "abstract_class_declaration",
        ):
            name = _text(node.child_by_field_name("name"))
            if name:
                out.symbols.append(name)
        elif node.type in ("lexical_declaration", "variable_declaration"):
            for decl in node.named_children:
                if decl.type == "variable_declarator":
                    name_node = decl.child_by_field_name("name")
                    if name_node is not None and name_node.type == "identifier":
                        out.symbols.append(_text(name_node))
    return out
