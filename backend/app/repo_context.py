"""Read-side helpers over the saved index: summaries, neighbours, overview. Shared by Q&A, review and API."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import Edge, File, Summary


@dataclass
class RepoIndex:
    repo_id: int
    files: dict[str, File]
    imports: dict[str, list[str]] = field(default_factory=dict)
    importers: dict[str, list[str]] = field(default_factory=dict)
    file_summaries: dict[str, dict] = field(default_factory=dict)
    folder_summaries: dict[str, dict] = field(default_factory=dict)
    overview: dict = field(default_factory=dict)

    def summary_of(self, path: str) -> str:
        return (self.file_summaries.get(path) or {}).get("summary", "")


def load_index(db: Session, repo_id: int) -> RepoIndex:
    files = {f.path: f for f in db.scalars(select(File).where(File.repo_id == repo_id))}
    index = RepoIndex(repo_id=repo_id, files=files)
    index.imports = {p: [] for p in files}
    index.importers = {p: [] for p in files}
    src, dst = aliased(File), aliased(File)
    rows = db.execute(
        select(src.path, dst.path)
        .select_from(Edge)
        .join(src, Edge.src_file_id == src.id)
        .join(dst, Edge.dst_file_id == dst.id)
        .where(Edge.repo_id == repo_id)
    )
    for s, d in rows:
        index.imports[s].append(d)
        index.importers[d].append(s)
    for summary in db.scalars(select(Summary).where(Summary.repo_id == repo_id)):
        if summary.level == "file":
            index.file_summaries[summary.target_path] = summary.data
        elif summary.level == "folder":
            index.folder_summaries[summary.target_path] = summary.data
        else:
            index.overview = summary.data
    return index


def impact_of(index: RepoIndex, changed: list[str], max_items: int = 40) -> list[dict]:
    """Files that import the changed files (1 hop), then files importing those (2 hops)."""
    changed_set = set(changed)
    out: dict[str, dict] = {}
    frontier = [c for c in changed if c in index.files]
    for hop in (1, 2):
        next_frontier = []
        for target in frontier:
            for importer in sorted(index.importers.get(target, [])):
                if importer in changed_set or importer in out:
                    continue
                out[importer] = {"path": importer, "via": target, "hops": hop}
                next_frontier.append(importer)
        frontier = next_frontier
    return sorted(out.values(), key=lambda x: (x["hops"], x["path"]))[:max_items]
