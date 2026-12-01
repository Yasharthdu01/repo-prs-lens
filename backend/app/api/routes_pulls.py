from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.service import ensure_pr
from app.api.guardrails import rate_limit
from app.api.routes_repos import QuestionIn, get_repo_or_404, sse
from app.db import get_db
from app.jobs import enqueue
from app.models import PullRequest, Review
from app.qa.service import answer_pr_question

router = APIRouter(prefix="/api/repos/{repo_id}/pulls", tags=["pulls"])


class ReviewIn(BaseModel):
    number: int = Field(..., ge=1)


def _latest_review(db: Session, pr_id: int) -> Review | None:
    return db.scalar(select(Review).where(Review.pr_id == pr_id).order_by(Review.created_at.desc()).limit(1))


def _pr_out(pr: PullRequest, review: Review | None, full: bool = False) -> dict:
    out = {
        "number": pr.number,
        "title": pr.title,
        "author": pr.author,
        "status": pr.status,
        "error": pr.error,
        "head_sha": pr.head_sha,
        "base_ref": pr.base_ref,
        "updated_at": pr.updated_at.isoformat() if pr.updated_at else None,
        "review": None,
    }
    if review is not None:
        counts = {s: sum(1 for f in review.findings if f["severity"] == s) for s in ("high", "medium", "low")}
        out["review"] = {
            "id": review.id,
            "head_sha": review.head_sha,
            "counts": counts,
            "findings_total": len(review.findings),
            "impacted_total": len(review.impacted),
            "posted": review.posted,
            "cost_usd": review.cost_usd,
            "latency_ms": review.latency_ms,
            "tool_calls": review.tool_calls,
            "created_at": review.created_at.isoformat(),
        }
        if full:
            out["review"].update(
                {
                    "findings": review.findings,
                    "impacted": review.impacted,
                    "changed_files": review.changed_files,
                    "summary": review.summary,
                    "dropped_findings": review.dropped_findings,
                    "trace": review.trace,
                }
            )
    return out


@router.get("")
def list_pulls(repo_id: int, db: Session = Depends(get_db)) -> list[dict]:
    get_repo_or_404(db, repo_id)
    prs = db.scalars(select(PullRequest).where(PullRequest.repo_id == repo_id).order_by(PullRequest.updated_at.desc()))
    return [_pr_out(pr, _latest_review(db, pr.id)) for pr in prs]


@router.post("", status_code=202, dependencies=[Depends(rate_limit)])
def request_review(repo_id: int, body: ReviewIn, db: Session = Depends(get_db)) -> dict:
    repo = get_repo_or_404(db, repo_id)
    ensure_pr(repo.id, body.number, status="queued", error=None)
    enqueue("review", repo.id, body.number, job_id=f"review-{repo.id}-{body.number}")
    pr = db.scalar(select(PullRequest).where(PullRequest.repo_id == repo_id, PullRequest.number == body.number))
    return _pr_out(pr, _latest_review(db, pr.id))


@router.get("/{number}")
def pull_detail(repo_id: int, number: int, db: Session = Depends(get_db)) -> dict:
    get_repo_or_404(db, repo_id)
    pr = db.scalar(select(PullRequest).where(PullRequest.repo_id == repo_id, PullRequest.number == number))
    if pr is None:
        raise HTTPException(404, "PR not found. Request a review first.")
    return _pr_out(pr, _latest_review(db, pr.id), full=True)


@router.post("/{number}/qa", dependencies=[Depends(rate_limit)])
def ask_pull(repo_id: int, number: int, body: QuestionIn, db: Session = Depends(get_db)) -> StreamingResponse:
    get_repo_or_404(db, repo_id)
    return sse(answer_pr_question(repo_id, number, body.question.strip()))
