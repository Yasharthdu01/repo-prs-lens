import json
import posixpath
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.guardrails import rate_limit
from app.db import get_db
from app.indexer.source import SourceError, parse_repo_url
from app.jobs import enqueue
from app.models import QaMessage, Repo
from app.qa.service import answer_repo_question
from app.repo_context import load_index

router = APIRouter(prefix="/api/repos", tags=["repos"])


class ConnectIn(BaseModel):
    url: str = Field(..., max_length=500)
    branch: str | None = Field(None, max_length=200)


class QuestionIn(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


def _repo_out(repo: Repo) -> dict:
    return {
        "id": repo.id,
        "owner": repo.owner,
        "name": repo.name,
        "full_name": repo.full_name,
        "branch": repo.branch or repo.default_branch,
        "status": repo.status,
        "progress": repo.progress or {},
        "stats": repo.stats or {},
        "error": repo.error,
        "last_indexed_sha": repo.last_indexed_sha,
        "updated_at": repo.updated_at.isoformat() if repo.updated_at else None,
    }


def get_repo_or_404(db: Session, repo_id: int) -> Repo:
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(404, "Repo not found")
    return repo


def sse(events) -> StreamingResponse:
    def body():
        for event in events:
            yield f"event: {event['event']}\ndata: {json.dumps(event['data'])}\n\n"

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache",
                                                                               "X-Accel-Buffering": "no"})


@router.get("")
def list_repos(db: Session = Depends(get_db)) -> list[dict]:
    return [_repo_out(r) for r in db.scalars(select(Repo).order_by(Repo.updated_at.desc()))]


@router.post("", status_code=202, dependencies=[Depends(rate_limit)])
def connect_repo(body: ConnectIn, db: Session = Depends(get_db)) -> dict:
    try:
        ref = parse_repo_url(body.url)
    except SourceError as err:
        raise HTTPException(400, str(err)) from err
    repo = db.scalar(select(Repo).where(Repo.owner == ref.owner, Repo.name == ref.name))
    if repo is None:
        repo = Repo(owner=ref.owner, name=ref.name, clone_url=ref.clone_url, branch=body.branch or None)
        db.add(repo)
        db.commit()
    elif repo.status == "indexing":
        return _repo_out(repo)
    repo.status = "queued"
    repo.progress = {"stage": "queued", "done": 0, "total": 0, "message": "Waiting for a worker"}
    db.commit()
    enqueue("index", repo.id, job_id=f"index-{repo.id}")
    return _repo_out(repo)


@router.post("/{repo_id}/reindex", status_code=202, dependencies=[Depends(rate_limit)])
def reindex(repo_id: int, db: Session = Depends(get_db)) -> dict:
    repo = get_repo_or_404(db, repo_id)
    if repo.status != "indexing":
        repo.status = "queued"
        repo.progress = {"stage": "queued", "done": 0, "total": 0, "message": "Waiting for a worker"}
        db.commit()
        enqueue("index", repo.id, True, job_id=f"index-{repo.id}")
    return _repo_out(repo)


@router.get("/{repo_id}")
def repo_detail(repo_id: int, db: Session = Depends(get_db)) -> dict:
    repo = get_repo_or_404(db, repo_id)
    out = _repo_out(repo)
    if repo.status in ("ready",) or repo.last_indexed_sha:
        index = load_index(db, repo_id)
        ranked = sorted(index.files.values(), key=lambda f: (-f.in_degree, f.path))[:5]
        out["overview"] = index.overview or None
        out["onboarding"] = [
            {"path": f.path, "importers": f.in_degree, "summary": index.summary_of(f.path)} for f in ranked
        ]
        folder_counts = Counter(posixpath.dirname(p) for p in index.files)
        out["folders"] = [
            {"path": folder, "files": count, **index.folder_summaries.get(folder, {})}
            for folder, count in folder_counts.most_common(30)
        ]
    return out


@router.get("/{repo_id}/graph")
def repo_graph(
    repo_id: int,
    level: str = Query("auto", pattern="^(auto|file|folder)$"),
    focus: str | None = Query(None, description="folder path: its files plus their direct neighbours"),
    paths: str | None = Query(None, description="comma-separated files: those plus direct neighbours"),
    db: Session = Depends(get_db),
) -> dict:
    get_repo_or_404(db, repo_id)
    index = load_index(db, repo_id)
    if level == "auto":
        level = "file" if (len(index.files) <= 150 or focus is not None or paths) else "folder"

    if level == "folder":
        folder_of = {p: posixpath.dirname(p) for p in index.files}
        counts = Counter(folder_of.values())
        weights: Counter = Counter()
        for src, targets in index.imports.items():
            for dst in targets:
                a, b = folder_of[src], folder_of[dst]
                if a != b:
                    weights[(a, b)] += 1
        incoming: Counter = Counter()
        for (_, b), w in weights.items():
            incoming[b] += w
        nodes = [
            {
                "id": folder,
                "label": folder or "(root)",
                "kind": "folder",
                "files": counts[folder],
                "in_degree": incoming[folder],
                "summary": index.folder_summaries.get(folder, {}).get("summary", ""),
            }
            for folder in sorted(counts)
        ]
        edges = [{"source": a, "target": b, "weight": w} for (a, b), w in sorted(weights.items())]
        return {"level": "folder", "nodes": nodes, "edges": edges, "total_files": len(index.files)}

    include: set[str]
    core: set[str]
    if paths:
        core = {p for p in paths.split(",") if p in index.files}
    elif focus is not None:
        core = {p for p in index.files if posixpath.dirname(p) == focus or p.startswith(focus + "/" if focus else "")}
    else:
        core = set(index.files)
    include = set(core)
    if paths or focus is not None:
        for p in core:
            include.update(index.imports.get(p, []))
            include.update(index.importers.get(p, []))
    nodes = [
        {
            "id": p,
            "label": posixpath.basename(p),
            "kind": "file",
            "dir": posixpath.dirname(p),
            "language": index.files[p].language,
            "loc": index.files[p].loc,
            "in_degree": index.files[p].in_degree,
            "out_degree": index.files[p].out_degree,
            "neighbor": p not in core,
        }
        for p in sorted(include)
    ]
    edges = [
        {"source": s, "target": d}
        for s in sorted(include)
        for d in index.imports.get(s, [])
        if d in include and (s in core or d in core)
    ]
    return {"level": "file", "nodes": nodes, "edges": edges, "total_files": len(index.files)}


@router.get("/{repo_id}/file")
def file_detail(repo_id: int, path: str, db: Session = Depends(get_db)) -> dict:
    get_repo_or_404(db, repo_id)
    index = load_index(db, repo_id)
    f = index.files.get(path)
    if f is None:
        raise HTTPException(404, "File not in the index")
    return {
        "path": f.path,
        "language": f.language,
        "loc": f.loc,
        "symbols": f.symbols,
        "summary": index.file_summaries.get(path) or {},
        "imports": sorted(index.imports.get(path, [])),
        "imported_by": sorted(index.importers.get(path, [])),
        "excerpt": "\n".join(f.excerpt.splitlines()[:80]),
    }


@router.post("/{repo_id}/qa", dependencies=[Depends(rate_limit)])
def ask_repo(repo_id: int, body: QuestionIn, db: Session = Depends(get_db)) -> StreamingResponse:
    repo = get_repo_or_404(db, repo_id)
    if not repo.last_indexed_sha:
        raise HTTPException(409, "The repo is still being indexed")
    return sse(answer_repo_question(repo_id, body.question.strip()))


@router.get("/{repo_id}/qa")
def qa_history(repo_id: int, pr: int | None = None, db: Session = Depends(get_db)) -> list[dict]:
    query = select(QaMessage).where(QaMessage.repo_id == repo_id)
    query = query.where(QaMessage.pr_number == pr) if pr is not None else query.where(QaMessage.pr_number.is_(None))
    rows = db.scalars(query.order_by(QaMessage.created_at.desc()).limit(20))
    return [
        {"id": m.id, "question": m.question, "answer": m.answer, "cited": m.cited_paths, "cost_usd": m.cost_usd,
         "latency_ms": m.latency_ms, "created_at": m.created_at.isoformat()}
        for m in rows
    ]
