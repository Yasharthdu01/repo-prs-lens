"""The indexing job: checkout -> parse -> graph -> save -> layered summaries."""

from __future__ import annotations

import logging
import posixpath
from collections import Counter

from sqlalchemy import delete, select

from app.config import get_settings
from app.db import session_scope
from app.github import token_for
from app.indexer.graph import GraphResult, build_graph
from app.indexer.source import checkout, workspace
from app.models import Edge, File, Repo
from app.summaries.pipeline import prune_summaries, summarize_repo

log = logging.getLogger(__name__)

STAGES = ["download", "parse", "graph", "summarize_files", "summarize_folders", "summarize_repo", "save"]


def set_progress(repo_id: int, stage: str, done: int = 0, total: int = 0, message: str = "") -> None:
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        if repo:
            repo.progress = {"stage": stage, "done": done, "total": total, "message": message}


def index_repo(repo_id: int, force: bool = False) -> None:
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        if repo is None:
            return
        previous_sha, was_ready = repo.last_indexed_sha, repo.status == "ready"
        clone_url, branch = repo.clone_url, repo.branch
        owner, name, installation_id = repo.owner, repo.name, repo.installation_id
        repo.status, repo.error = "indexing", None
        repo.progress = {"stage": "download", "done": 0, "total": 0, "message": "Downloading the repository"}

    try:
        token = token_for(owner, name, installation_id)
        with workspace("index-") as tmp:
            dest = tmp / "repo"
            sha, branch_name = checkout(clone_url, dest, branch=branch, token=token)
            if not force and sha == previous_sha and _has_files(repo_id):
                _finish(repo_id, sha, branch_name, None)
                return
            set_progress(repo_id, "parse", 0, 0, "Parsing imports with Tree-sitter")
            graph = build_graph(
                dest, on_progress=lambda d, t: set_progress(repo_id, "parse", d, t, f"Parsed {d} of {t} files")
            )
        set_progress(repo_id, "graph", 0, 1, f"{len(graph.edges)} import edges found")
        stats = _save_graph(repo_id, graph)
        summarize_repo(repo_id, graph, progress=lambda st, d, t, m: set_progress(repo_id, st, d, t, m))
        set_progress(repo_id, "save", 1, 1, "Saved")
        _finish(repo_id, sha, branch_name, stats)
    except Exception as err:  # noqa: BLE001  (any failure must surface on the dashboard)
        log.exception("indexing failed for repo %s", repo_id)
        keep_ready = was_ready and _has_files(repo_id)  # a failed re-index keeps the previous good index
        with session_scope() as db:
            repo = db.get(Repo, repo_id)
            repo.status = "ready" if keep_ready else "failed"
            repo.error = str(err)[:1000]
            repo.progress = {**(repo.progress or {}), "message": f"Failed: {str(err)[:200]}"}
        raise


def _has_files(repo_id: int) -> bool:
    with session_scope() as db:
        return db.scalar(select(File.id).where(File.repo_id == repo_id).limit(1)) is not None


def _finish(repo_id: int, sha: str, branch: str, stats: dict | None) -> None:
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        repo.status, repo.last_indexed_sha, repo.error = "ready", sha, None
        repo.default_branch = repo.default_branch or branch
        if stats is not None:
            repo.stats = stats
        repo.progress = {"stage": "done", "done": 1, "total": 1, "message": "Ready"}


def _save_graph(repo_id: int, graph: GraphResult) -> dict:
    settings = get_settings()
    in_deg, out_deg = graph.in_degree(), graph.out_degree()
    with session_scope() as db:
        db.execute(delete(Edge).where(Edge.repo_id == repo_id))
        existing = {f.path: f for f in db.scalars(select(File).where(File.repo_id == repo_id))}
        for path, row in existing.items():
            if path not in graph.files:
                db.delete(row)
        ids: dict[str, File] = {}
        for path, node in graph.files.items():
            row = existing.get(path) or File(repo_id=repo_id, path=path)
            row.language, row.loc, row.size = node.language, node.loc, node.size
            row.content_hash, row.symbols = node.content_hash, node.symbols
            row.excerpt = node.text.encode("utf-8")[: settings.excerpt_bytes].decode("utf-8", "ignore")
            row.in_degree, row.out_degree = in_deg[path], out_deg[path]
            if path not in existing:
                db.add(row)
            ids[path] = row
        db.flush()
        db.add_all(
            Edge(repo_id=repo_id, src_file_id=ids[s].id, dst_file_id=ids[d].id, kind="imports")
            for s, d in sorted(graph.edges)
        )
    prune_summaries(repo_id, set(graph.files))
    languages = Counter(node.language for node in graph.files.values())
    return {
        "files": len(graph.files),
        "edges": len(graph.edges),
        "folders": len({posixpath.dirname(p) for p in graph.files}),
        "loc": sum(node.loc for node in graph.files.values()),
        "languages": dict(languages.most_common()),
        "unresolved": len(graph.unresolved),
        "unresolved_examples": [f"{src}: {spec}" for src, spec in graph.unresolved[:10]],
        "externals": dict(graph.externals.most_common(25)),
    }
