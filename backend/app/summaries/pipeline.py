"""Layered summarisation: files, then folders (deepest first), then the repo overview.

Every summary carries a content hash. On re-index, a summary is reused when its hash is unchanged,
so a push that touches 3 files costs 3 file summaries plus the folders above them, not the whole repo.
"""

from __future__ import annotations

import hashlib
import posixpath
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import delete, select

from app.config import get_settings
from app.db import session_scope
from app.indexer.graph import GraphResult
from app.llm import LLMError, SpendCapExceeded, get_llm
from app.models import Repo, Summary
from app.summaries import prompts

ProgressFn = Callable[[str, int, int, str], None]
ENTRY_NAMES = {"main", "app", "index", "server", "manage", "cli", "wsgi", "asgi", "__main__", "run", "start"}
MANIFEST_NAMES = ("package.json", "pyproject.toml", "requirements.txt", "setup.py", "go.mod", "pom.xml",
                  "dockerfile", "docker-compose.yml", "compose.yml", "makefile")


def _hash(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()


def _short(text: str, limit: int = 220) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _parallel(tasks: dict[str, Callable[[], dict]], on_done: Callable[[str, dict], None]) -> None:
    """Run summary tasks concurrently. A spend-cap error stops everything; other errors fall back per item."""
    workers = max(1, get_settings().summary_concurrency)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fn): key for key, fn in tasks.items()}
        for future in as_completed(futures):
            key = futures[future]
            try:
                result = future.result()
            except SpendCapExceeded:
                for f in futures:
                    f.cancel()
                raise
            except LLMError as err:
                result = {"summary": f"(Summary unavailable: {_short(str(err), 120)})", "error": True}
            on_done(key, result)


def summarize_repo(repo_id: int, graph: GraphResult, progress: ProgressFn) -> None:
    settings = get_settings()
    llm = get_llm()
    imports: dict[str, list[str]] = defaultdict(list)
    importers: dict[str, list[str]] = defaultdict(list)
    for src, dst in sorted(graph.edges):
        imports[src].append(dst)
        importers[dst].append(src)

    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        full_name = repo.full_name
        existing = {(s.level, s.target_path): s for s in db.scalars(select(Summary).where(Summary.repo_id == repo_id))}
        cached = {key: (s.content_hash, s.data) for key, s in existing.items()}

    # ---------------- files ----------------
    file_summaries: dict[str, dict] = {}
    file_hashes: dict[str, str] = {}
    tasks: dict[str, Callable[[], dict]] = {}
    for path, node in graph.files.items():
        # include neighbours in the hash: a file's description mentions who uses it
        h = _hash(node.content_hash, ",".join(imports[path]), str(len(importers[path])))
        file_hashes[path] = h
        hit = cached.get(("file", path))
        if hit and hit[0] == h and not hit[1].get("error"):
            file_summaries[path] = hit[1]
            continue
        lines = node.text.splitlines()
        code = "\n".join(lines[: settings.summary_code_lines])

        def task(path=path, node=node, code=code, truncated=len(lines) > settings.summary_code_lines):
            messages = prompts.file_prompt(
                path, node.language, node.symbols, imports[path], importers[path], code, truncated
            )
            out, _ = llm.chat_json(
                messages,
                prompts.FileSummaryOut,
                purpose="file_summary",
                model=settings.llm_model_fast,
                max_tokens=500,
                repo_id=repo_id,
            )
            return out.model_dump()

        tasks[path] = task

    total_files = len(graph.files)
    done = [len(file_summaries)]
    new_rows: dict[tuple[str, str], tuple[str, dict, str]] = {}

    def file_done(path: str, data: dict) -> None:
        file_summaries[path] = data
        new_rows[("file", path)] = (file_hashes[path], data, settings.llm_model_fast)
        done[0] += 1
        if done[0] % 5 == 0 or done[0] == total_files:
            progress("summarize_files", done[0], total_files, f"{done[0]} of {total_files} files summarised")

    progress("summarize_files", done[0], total_files, f"{done[0]} of {total_files} files summarised")
    _parallel(tasks, file_done)
    _save(repo_id, new_rows)
    new_rows.clear()

    # ---------------- folders (deepest first) ----------------
    folder_files: dict[str, list[str]] = defaultdict(list)
    for path in graph.files:
        folder_files[posixpath.dirname(path)].append(path)
    folders = set(folder_files)
    children: dict[str, list[str]] = defaultdict(list)
    for folder in folders:
        if folder:
            parent = posixpath.dirname(folder)
            while parent not in folders and parent:
                parent = posixpath.dirname(parent)
            children[parent].append(folder)

    folder_summaries: dict[str, dict] = {}
    folder_hashes: dict[str, str] = {}
    by_depth: dict[int, list[str]] = defaultdict(list)
    for folder in folders:
        by_depth[folder.count("/") + (1 if folder else 0)].append(folder)
    total_folders, folders_done = len(folders), 0
    progress("summarize_folders", 0, total_folders, "Summarising folders")
    for depth in sorted(by_depth, reverse=True):
        tasks = {}
        for folder in sorted(by_depth[depth]):
            files = sorted(folder_files[folder])
            subs = sorted(children[folder])
            h = _hash(*[file_hashes[f] for f in files], *[folder_hashes[s] for s in subs])
            folder_hashes[folder] = h
            hit = cached.get(("folder", folder))
            if hit and hit[0] == h and not hit[1].get("error"):
                folder_summaries[folder] = hit[1]
                folders_done += 1
                continue
            file_items = [(posixpath.basename(f), _short(file_summaries[f].get("summary", ""))) for f in files[:60]]
            sub_items = [(s, _short(folder_summaries[s].get("summary", ""))) for s in subs[:40]]

            def task(folder=folder, file_items=file_items, sub_items=sub_items):
                out, _ = llm.chat_json(
                    prompts.folder_prompt(folder, file_items, sub_items),
                    prompts.FolderSummaryOut,
                    purpose="folder_summary",
                    model=settings.llm_model_fast,
                    max_tokens=400,
                    repo_id=repo_id,
                )
                return out.model_dump()

            tasks[folder] = task

        def folder_done(folder: str, data: dict) -> None:
            nonlocal folders_done
            folder_summaries[folder] = data
            new_rows[("folder", folder)] = (folder_hashes[folder], data, settings.llm_model_fast)
            folders_done += 1
            progress("summarize_folders", folders_done, total_folders, f"{folders_done} of {total_folders} folders")

        _parallel(tasks, folder_done)
    _save(repo_id, new_rows)
    new_rows.clear()

    # ---------------- repo overview ----------------
    progress("summarize_repo", 0, 1, "Writing the repo overview")
    readme_path = next((p for p in sorted(graph.notable, key=len) if posixpath.basename(p).lower().startswith("readme")), None)
    readme = graph.notable.get(readme_path, "")[:5000] if readme_path else ""
    manifests = [
        (p, c[:1500])
        for p, c in sorted(graph.notable.items(), key=lambda kv: (kv[0].count("/"), kv[0]))
        if posixpath.basename(p).lower() in MANIFEST_NAMES
    ][:6]
    in_deg = graph.in_degree()
    top_files = [(p, n, _short(file_summaries[p].get("summary", ""), 160)) for p, n in in_deg.most_common(10)]
    folder_rows = sorted(folders, key=lambda f: (-len(folder_files[f]), f))[:60]
    folder_items = [(f, len(folder_files[f]), _short(folder_summaries[f].get("summary", ""), 200)) for f in folder_rows]
    entry_candidates = find_entry_candidates(graph)
    repo_hash = _hash(*sorted(folder_hashes.values()), readme, *[c for _, c in manifests], *[p for p, _ in entry_candidates])
    hit = cached.get(("repo", ""))
    if hit and hit[0] == repo_hash and not hit[1].get("error"):
        progress("summarize_repo", 1, 1, "Repo overview unchanged")
        return
    out, _ = llm.chat_json(
        prompts.repo_prompt(
            full_name, readme, manifests, graph.externals.most_common(15), folder_items, top_files, entry_candidates
        ),
        prompts.RepoOverviewOut,
        purpose="repo_overview",
        model=settings.llm_model_strong,
        max_tokens=900,
        repo_id=repo_id,
    )
    data = out.model_dump()
    # never show an entry point the model invented
    seen: set[str] = set()
    data["entry_points"] = [
        e for e in data["entry_points"]
        if (e["path"] in graph.files or e["path"] in graph.notable) and not (e["path"] in seen or seen.add(e["path"]))
    ]
    _save(repo_id, {("repo", ""): (repo_hash, data, settings.llm_model_strong)})
    progress("summarize_repo", 1, 1, "Repo overview written")


def is_test_path(path: str) -> bool:
    name = posixpath.basename(path)
    parts = set(path.split("/")[:-1])
    return bool(parts & {"test", "tests", "__tests__", "e2e", "spec", "specs"}) or name.startswith("test_") or any(
        marker in name for marker in (".test.", ".spec.", "_test.")
    )


def find_entry_candidates(graph: GraphResult) -> list[tuple[str, str]]:
    in_deg = graph.in_degree()
    out_deg = graph.out_degree()
    found: list[tuple[str, str]] = []
    for path in sorted((p for p in graph.files if not is_test_path(p)), key=lambda p: (p.count("/"), p)):
        stem = posixpath.splitext(posixpath.basename(path))[0]
        if stem in ENTRY_NAMES and in_deg[path] == 0:
            found.append((path, f"named '{stem}', imports {out_deg[path]} local files, imported by none"))
        elif stem in ("page", "layout", "route") and "/app/" in f"/{path}" and in_deg[path] == 0:
            found.append((path, "Next.js App Router file"))
    if len(found) < 3:
        roots = [p for p in graph.files if in_deg[p] == 0 and out_deg[p] >= 3 and not is_test_path(p)]
        found += [(p, f"imported by none, imports {out_deg[p]} local files") for p in sorted(roots, key=lambda p: -out_deg[p])]
    unique = {}
    for path, why in found:
        unique.setdefault(path, why)
    return list(unique.items())[:10]


def _save(repo_id: int, rows: dict[tuple[str, str], tuple[str, dict, str]]) -> None:
    if not rows:
        return
    with session_scope() as db:
        existing = {
            (s.level, s.target_path): s
            for s in db.scalars(
                select(Summary).where(Summary.repo_id == repo_id, Summary.level.in_({k[0] for k in rows}))
            )
        }
        for (level, target), (h, data, model) in rows.items():
            row = existing.get((level, target))
            if row is None:
                db.add(Summary(repo_id=repo_id, level=level, target_path=target, content_hash=h, data=data, model=model))
            else:
                row.content_hash, row.data, row.model = h, data, model


def prune_summaries(repo_id: int, file_paths: set[str]) -> None:
    folders = {posixpath.dirname(p) for p in file_paths}
    with session_scope() as db:
        stale = [
            sid
            for sid, level, target in db.execute(
                select(Summary.id, Summary.level, Summary.target_path).where(Summary.repo_id == repo_id)
            )
            if (level == "file" and target not in file_paths) or (level == "folder" and target not in folders)
        ]
        if stale:
            db.execute(delete(Summary).where(Summary.id.in_(stale)))
