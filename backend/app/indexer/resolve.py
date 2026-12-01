"""Import resolution: turn an import statement into a file path inside the repo.

This is the hard part of building the graph (parsing is easy). Each resolver returns
the local files an import points to, the third-party packages it uses, and imports that look
local but could not be resolved (reported honestly in repo stats).
"""

from __future__ import annotations

import json
import posixpath
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from app.indexer.parsing import PyImport

PY_ROOT_MARKERS = {"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "manage.py", "Pipfile"}
JS_EXTS = ["", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"]
JS_SWAP = {".js": [".ts", ".tsx"], ".jsx": [".tsx"], ".mjs": [".mts"], ".cjs": [".cts"]}
ASSET_EXTS = {
    ".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".json",
    ".md", ".mdx", ".html", ".woff", ".woff2", ".ttf", ".wasm", ".yaml", ".yml", ".txt",
}
NODE_BUILTINS = {
    "assert", "buffer", "child_process", "cluster", "crypto", "dns", "events", "fs", "http", "http2",
    "https", "module", "net", "os", "path", "perf_hooks", "process", "querystring", "readline",
    "stream", "string_decoder", "timers", "tls", "url", "util", "v8", "vm", "worker_threads", "zlib",
}


@dataclass
class Resolution:
    targets: list[str] = field(default_factory=list)
    externals: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)


def _dirname(path: str) -> str:
    return posixpath.dirname(path)


def _ancestors(directory: str) -> list[str]:
    """'a/b/c' -> ['a/b/c', 'a/b', 'a', '']"""
    out = [directory]
    while directory:
        directory = _dirname(directory)
        out.append(directory)
    return out


def _join(*parts: str) -> str:
    return posixpath.join(*[p for p in parts if p]) if any(parts) else ""


# ---------------------------------------------------------------- Python


class PythonResolver:
    def __init__(self, code_paths: set[str], all_paths: Iterable[str]):
        self.code = code_paths
        all_paths = list(all_paths)
        roots = {""}
        for path in all_paths:
            base = posixpath.basename(path)
            directory = _dirname(path)
            if base in PY_ROOT_MARKERS:
                roots.add(directory)
            for part_dir in _ancestors(directory):
                if posixpath.basename(part_dir) == "src":
                    roots.add(part_dir)
        self.roots = roots
        # first segments that exist locally under some root, used to tell "local but unresolved"
        self.local_tops: set[str] = set()
        for path in self.code:
            if not path.endswith(".py"):
                continue
            for root in roots:
                prefix = root + "/" if root else ""
                if path.startswith(prefix):
                    first = path[len(prefix) :].split("/")[0]
                    self.local_tops.add(first[:-3] if first.endswith(".py") else first)

    def _module_file(self, base_dir: str, dotted: str) -> str | None:
        rel = dotted.replace(".", "/") if dotted else ""
        for candidate in (_join(base_dir, rel) + ".py" if rel else None, _join(base_dir, rel, "__init__.py")):
            if candidate and candidate in self.code:
                return candidate
        return None

    def _roots_for(self, importer: str) -> list[str]:
        own = _dirname(importer)
        ancestors = _ancestors(own)
        ordered = [r for r in ancestors if r in self.roots]  # deepest ancestor root first
        ordered += sorted(r for r in self.roots if r not in ordered)
        if own not in ordered:
            ordered.append(own)  # scripts run from their own folder
        return ordered

    def resolve(self, importer: str, imp: PyImport) -> Resolution:
        res = Resolution()
        if imp.level:
            base = _dirname(importer)
            for _ in range(imp.level - 1):
                base = _dirname(base)
            bases = [base]
        else:
            bases = self._roots_for(importer)

        def find(dotted: str) -> str | None:
            for base in bases:
                hit = self._module_file(base, dotted)
                if hit:
                    return hit
            return None

        found_any = False
        if imp.names:
            for name in imp.names:
                if name == "*":
                    continue
                hit = find(_join_dotted(imp.module, name))
                if hit:
                    res.targets.append(hit)
                    found_any = True
        if not found_any:
            hit = find(imp.module) if (imp.module or imp.level) else None
            if hit and hit != importer:
                res.targets.append(hit)
                found_any = True

        if not found_any:
            label = "." * imp.level + imp.module
            top = imp.module.split(".")[0] if imp.module else ""
            if imp.level or top in self.local_tops:
                res.unresolved.append(label)
            elif top and top not in sys.stdlib_module_names:
                res.externals.append(top)
        res.targets = [t for t in dict.fromkeys(res.targets) if t != importer]
        return res


def _join_dotted(module: str, name: str) -> str:
    return f"{module}.{name}" if module else name


# ---------------------------------------------------------------- JavaScript / TypeScript


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments (outside strings) and trailing commas from tsconfig-style JSON."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


@dataclass
class TsConfig:
    dir: str
    base_url: str | None = None  # repo-relative directory
    paths: dict[str, list[str]] = field(default_factory=dict)
    paths_base: str = ""  # directory that `paths` targets are relative to


class JsResolver:
    def __init__(self, code_paths: set[str], all_paths: Iterable[str], read: Callable[[str], str | None]):
        self.code = code_paths
        all_paths = list(all_paths)
        self.read = read
        self.package_dirs = {_dirname(p) for p in all_paths if posixpath.basename(p) == "package.json"}
        config_files = [p for p in all_paths if posixpath.basename(p) in ("tsconfig.json", "jsconfig.json")]
        self.configs: dict[str, TsConfig] = {}
        for path in sorted(config_files, key=lambda p: posixpath.basename(p) != "tsconfig.json"):
            directory = _dirname(path)
            if directory not in self.configs:
                cfg = self._load_config(path, depth=0)
                if cfg:
                    self.configs[directory] = cfg

    def _load_config(self, path: str, depth: int) -> TsConfig | None:
        raw = self.read(path)
        if raw is None:
            return None
        try:
            data = json.loads(strip_jsonc(raw))
        except json.JSONDecodeError:
            return None
        directory = _dirname(path)
        cfg = TsConfig(dir=directory)
        parent = data.get("extends")
        if isinstance(parent, str) and parent.startswith(".") and depth < 4:
            parent_path = posixpath.normpath(_join(directory, parent))
            if not parent_path.endswith(".json"):
                parent_path += ".json"
            inherited = self._load_config(parent_path, depth + 1)
            if inherited:
                cfg.base_url, cfg.paths, cfg.paths_base = inherited.base_url, inherited.paths, inherited.paths_base
        options = data.get("compilerOptions") or {}
        if isinstance(options.get("baseUrl"), str):
            base = posixpath.normpath(_join(directory, options["baseUrl"]))
            cfg.base_url = "" if base == "." else base
        if isinstance(options.get("paths"), dict):
            cfg.paths = {k: v for k, v in options["paths"].items() if isinstance(v, list)}
            cfg.paths_base = cfg.base_url if cfg.base_url is not None else directory
        return cfg

    def _config_for(self, importer: str) -> TsConfig | None:
        for directory in _ancestors(_dirname(importer)):
            if directory in self.configs:
                return self.configs[directory]
        return None

    def _file(self, base: str) -> str | None:
        base = posixpath.normpath(base) if base else base
        if base.startswith("..") or base.startswith("/"):
            return None
        if base == ".":
            base = ""
        stem, ext = posixpath.splitext(base)
        candidates = [base + e for e in JS_EXTS]
        candidates += [stem + alt for alt in JS_SWAP.get(ext, [])]
        candidates += [_join(base, "index") + e for e in JS_EXTS[1:]]
        for candidate in candidates:
            if candidate in self.code:
                return candidate
        return None

    def resolve(self, importer: str, spec: str) -> Resolution:
        res = Resolution()
        spec = spec.split("?")[0]
        if posixpath.splitext(spec)[1].lower() in ASSET_EXTS:
            return res  # css, images, json...: not code dependencies
        if spec.startswith("."):
            hit = self._file(_join(_dirname(importer), spec))
            (res.targets if hit else res.unresolved).append(hit or spec)
            return res

        cfg = self._config_for(importer)
        if cfg:
            for pattern, targets in cfg.paths.items():
                match = _match_pattern(pattern, spec)
                if match is None:
                    continue
                for target in targets:
                    hit = self._file(_join(cfg.paths_base, target.replace("*", match)))
                    if hit:
                        res.targets.append(hit)
                        return res
                res.unresolved.append(spec)
                return res
            if cfg.base_url is not None:
                hit = self._file(_join(cfg.base_url, spec))
                if hit:
                    res.targets.append(hit)
                    return res

        if spec.startswith(("@/", "~/")):
            # Heuristic for bundler aliases we can't read (e.g. vite.config): '@/x' -> '<package>/src/x'
            rest = spec[2:]
            for directory in _ancestors(_dirname(importer)):
                if directory in self.package_dirs or directory in self.configs or directory == "":
                    hit = self._file(_join(directory, "src", rest)) or self._file(_join(directory, rest))
                    if hit:
                        res.targets.append(hit)
                        return res
            res.unresolved.append(spec)
            return res

        name = spec.removeprefix("node:")
        package = "/".join(name.split("/")[:2]) if name.startswith("@") else name.split("/")[0]
        if package and package not in NODE_BUILTINS and not spec.startswith("node:"):
            res.externals.append(package)
        return res


def _match_pattern(pattern: str, spec: str) -> str | None:
    if "*" not in pattern:
        return "" if pattern == spec else None
    prefix, suffix = pattern.split("*", 1)
    if spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= len(prefix) + len(suffix):
        return spec[len(prefix) : len(spec) - len(suffix)]
    return None
