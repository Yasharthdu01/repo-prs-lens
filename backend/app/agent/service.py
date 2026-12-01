"""Review job entry point: checkout the PR, diff it, run the LangGraph agent."""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.agent.diff import parse_diff
from app.agent.review_graph import ReviewRun
from app.db import session_scope
from app.github import get_pull, token_for
from app.indexer.source import checkout_pr, diff, workspace
from app.models import PullRequest, Repo, Review
from app.repo_context import load_index

log = logging.getLogger(__name__)


def ensure_pr(repo_id: int, number: int, **fields) -> int:
    with session_scope() as db:
        pr = db.scalar(select(PullRequest).where(PullRequest.repo_id == repo_id, PullRequest.number == number))
        if pr is None:
            pr = PullRequest(repo_id=repo_id, number=number)
            db.add(pr)
        for key, value in fields.items():
            if value is not None:
                setattr(pr, key, value)
        db.flush()
        return pr.id


def _set_pr(pr_id: int, **fields) -> None:
    with session_scope() as db:
        pr = db.get(PullRequest, pr_id)
        for key, value in fields.items():
            setattr(pr, key, value)


def review_pr(repo_id: int, number: int) -> int | None:
    """Review the current head of PR `number`. Returns the review id (existing one if already reviewed)."""
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        owner, name, clone_url, installation_id = repo.owner, repo.name, repo.clone_url, repo.installation_id
    pr_id = ensure_pr(repo_id, number, status="reviewing", error=None)
    token = token_for(owner, name, installation_id)
    meta = get_pull(owner, name, number, token) if owner != "local" else None
    if meta:
        _set_pr(pr_id, title=meta["title"][:500], author=meta["author"], base_ref=meta["base_ref"])
    with session_scope() as db:
        base_ref = db.get(PullRequest, pr_id).base_ref
        title = db.get(PullRequest, pr_id).title

    try:
        with workspace("review-") as tmp:
            dest = tmp / "repo"
            head, merge_base, base_ref = checkout_pr(clone_url, dest, number, base_ref, token)
            _set_pr(pr_id, head_sha=head, base_ref=base_ref)
            with session_scope() as db:
                existing = db.scalar(select(Review.id).where(Review.pr_id == pr_id, Review.head_sha == head))
            if existing:
                _set_pr(pr_id, status="reviewed")
                return existing
            diffs = parse_diff(diff(dest, merge_base, head))
            if not title:
                title = f"PR #{number}"
                _set_pr(pr_id, title=title)
            with session_scope() as db:
                index = load_index(db, repo_id)
            run = ReviewRun(
                repo_id=repo_id,
                owner=owner,
                name=name,
                number=number,
                pr_id=pr_id,
                title=title,
                head_sha=head,
                checkout=dest,
                diffs=diffs,
                index=index,
                token=token,
            )
            state = run.run()
    except Exception as err:  # noqa: BLE001
        log.exception("review failed for repo %s PR %s", repo_id, number)
        _set_pr(pr_id, status="failed", error=str(err)[:1000])
        raise
    _set_pr(pr_id, status="reviewed")
    if state.get("review_id"):
        return state["review_id"]
    with session_scope() as db:
        return db.scalar(select(Review.id).where(Review.pr_id == pr_id, Review.head_sha == head))
