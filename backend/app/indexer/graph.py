"""Build the dependency graph from a checked-out repository. Deterministic: no LLM."""

from __future__ import annotations

import hashlib
import posixpath
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.config import get_settings
from app.indexer.parsing import language_for, parse_source
from app.indexer.resolve import JsResolver, PythonResolver
from app.indexer.source import iter_repo_files, read_text

NOTABLE_FILES = {
    "readme.md", "readme.rst", "readme.txt", "readme", "package.json", "pyproject.toml", "requirements.txt",
    "setup.py", "setup.cfg", "dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml",
    "compose.yaml", "makefile", "go.mod", "pom.xml", "build.gradle", "manage.py", "procfile", "vercel.json",
}


class GraphTooLarge(RuntimeError):
    pass


@dataclass
class FileNode:
    path: str
    language: str
    text: str
    content_hash: str
    loc: int
    size: int
    symbols: list[str] = field(default_factory=list)


@dataclass
class GraphResult:
    files: dict[str, FileNode]
    edges: set[tuple[str, str]]
    externals: Counter
    unresolved: list[tuple[str, str]]
    notable: dict[str, str]  # path -> content (README, manifests) for the repo overview

    def in_degree(self) -> Counter:
        return Counter(dst for _, dst in self.edges)

    def out_degree(self) -> Counter:
        return Counter(src for src, _ in self.edges)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def build_graph(root: Path, on_progress: Callable[[int, int], None] | None = None) -> GraphResult:
    settings = get_settings()
    all_paths: list[str] = []
    code: dict[str, Path] = {}
    notable: dict[str, str] = {}
    for rel, absolute in iter_repo_files(root):
        all_paths.append(rel)
        if language_for(rel):
            code[rel] = absolute
        if posixpath.basename(rel).lower() in NOTABLE_FILES and rel.count("/") <= 2:
            text = read_text(absolute, 60_000)
            if text is not None:
                notable[rel] = text

    if len(code) > settings.max_repo_files:
        raise GraphTooLarge(
            f"Repo has {len(code)} code files; this server indexes up to {settings.max_repo_files}."
        )

    def read_rel(rel: str) -> str | None:
        return read_text(root / rel, 400_000)

    code_set = set(code)
    py = PythonResolver(code_set, all_paths)
    js = JsResolver(code_set, all_paths, read_rel)

    files: dict[str, FileNode] = {}
    edges: set[tuple[str, str]] = set()
    externals: Counter = Counter()
    unresolved: list[tuple[str, str]] = []
    total = len(code)
    for index, (rel, absolute) in enumerate(sorted(code.items()), start=1):
        text = read_text(absolute, settings.max_file_bytes)
        if text is None:
            continue
        lang = language_for(rel)
        parsed = parse_source(lang, text.encode("utf-8"))
        node = FileNode(
            path=rel,
            language=lang,
            text=text,
            content_hash=sha256(text),
            loc=text.count("\n") + (1 if text and not text.endswith("\n") else 0),
            size=len(text.encode("utf-8")),
            symbols=list(dict.fromkeys(parsed.symbols))[:40],
        )
        files[rel] = node
        results = (
            [py.resolve(rel, imp) for imp in parsed.py_imports]
            if lang == "python"
            else [js.resolve(rel, spec) for spec in parsed.js_specifiers]
        )
        for result in results:
            for target in result.targets:
                edges.add((rel, target))
            externals.update(result.externals)
            unresolved.extend((rel, spec) for spec in result.unresolved)
        if on_progress and (index % 25 == 0 or index == total):
            on_progress(index, total)

    edges = {(s, d) for s, d in edges if s in files and d in files and s != d}
    return GraphResult(files=files, edges=edges, externals=externals, unresolved=unresolved, notable=notable)
