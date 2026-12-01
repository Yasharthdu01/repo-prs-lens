from fixture_repo import EXPECTED_EDGES

from app.indexer.graph import build_graph
from app.indexer.parsing import parse_source
from app.indexer.resolve import strip_jsonc


def test_graph_matches_expected_edges(fixture_repo):
    graph = build_graph(fixture_repo)
    assert graph.edges == EXPECTED_EDGES
    assert graph.unresolved == []
    assert {"stripe", "jwt", "react"} <= set(graph.externals)
    assert "os" not in graph.externals  # standard library is not a dependency


def test_python_import_shapes():
    parsed = parse_source("python", b"import a.b as c\nfrom .x import y, z\nfrom .. import w\nfrom m import *\n")
    shapes = [(i.module, i.names, i.level) for i in parsed.py_imports]
    assert shapes == [("a.b", [], 0), ("x", ["y", "z"], 1), ("", ["w"], 2), ("m", [], 0)]


def test_js_import_shapes_and_symbols():
    src = b'import a from "./a";\nexport { b } from "./b";\nconst c = require("c");\nconst d = await import("./d");\nexport function run() {}\n'
    parsed = parse_source("typescript", src)
    assert parsed.js_specifiers == ["./a", "./b", "c", "./d"]
    assert "run" in parsed.symbols


def test_strip_jsonc_keeps_strings():
    raw = '{"a": "http://x", // c\n "b": [1, 2,], /* d */ }'
    assert strip_jsonc(raw).replace(" ", "").replace("\n", "") == '{"a":"http://x","b":[1,2]}'
