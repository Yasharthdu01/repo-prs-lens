"""GitHub App webhooks. Verify the signature, enqueue, return fast (GitHub times out after 10 s)."""

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.service import ensure_pr
from app.config import get_settings
from app.db import get_db
from app.github import verify_signature
from app.jobs import enqueue
from app.models import Repo

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

PR_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}


def _upsert_repo(db: Session, full_name: str, installation_id: int | None, default_branch: str | None) -> tuple[Repo, bool]:
    owner, name = full_name.split("/", 1)
    repo = db.scalar(select(Repo).where(Repo.owner == owner, Repo.name == name))
    created = repo is None
    if created:
        repo = Repo(owner=owner, name=name, clone_url=f"{get_settings().github_git_url}/{owner}/{name}.git")
        db.add(repo)
    if installation_id:
        repo.installation_id = installation_id
    if default_branch:
        repo.default_branch = default_branch
    db.commit()
    return repo, created


@router.post("/github")
async def github_webhook(
    request: Request,
    x_github_event: str = Header(""),
    x_hub_signature_256: str | None = Header(None),
    db: Session = Depends(get_db),
) -> dict:
    secret = get_settings().github_webhook_secret
    if not secret:
        raise HTTPException(503, "Webhook secret is not configured")
    body = await request.body()
    if not verify_signature(secret, body, x_hub_signature_256):
        raise HTTPException(401, "Invalid signature")
    payload = json.loads(body or b"{}")
    installation_id = (payload.get("installation") or {}).get("id")

    if x_github_event == "ping":
        return {"ok": True, "pong": True}

    if x_github_event == "pull_request":
        pr = payload.get("pull_request") or {}
        if payload.get("action") not in PR_ACTIONS or pr.get("draft"):
            return {"ok": True, "ignored": payload.get("action")}
        repo_data = payload["repository"]
        repo, created = _upsert_repo(db, repo_data["full_name"], installation_id, repo_data.get("default_branch"))
        if created or not repo.last_indexed_sha:
            enqueue("index", repo.id, job_id=f"index-{repo.id}")
        number = int(pr["number"])
        ensure_pr(
            repo.id,
            number,
            title=(pr.get("title") or "")[:500],
            author=(pr.get("user") or {}).get("login"),
            base_ref=(pr.get("base") or {}).get("ref"),
            head_sha=(pr.get("head") or {}).get("sha"),
            status="queued",
        )
        head = (pr.get("head") or {}).get("sha", "")[:12]
        enqueue("review", repo.id, number, job_id=f"review-{repo.id}-{number}-{head}")
        return {"ok": True, "queued": "review", "repo_id": repo.id, "number": number}

    if x_github_event == "push":
        repo_data = payload.get("repository") or {}
        default = repo_data.get("default_branch")
        if payload.get("ref") != f"refs/heads/{default}":
            return {"ok": True, "ignored": "not the default branch"}
        owner, name = repo_data["full_name"].split("/", 1)
        repo = db.scalar(select(Repo).where(Repo.owner == owner, Repo.name == name))
        if repo is None:
            return {"ok": True, "ignored": "repo not connected"}
        after = (payload.get("after") or "")[:12]
        enqueue("index", repo.id, job_id=f"index-{repo.id}-{after}")
        return {"ok": True, "queued": "index", "repo_id": repo.id}

    if x_github_event in ("installation", "installation_repositories"):
        repos = payload.get("repositories") or payload.get("repositories_added") or []
        if payload.get("action") in ("created", "added"):
            for item in repos[:20]:
                repo, created = _upsert_repo(db, item["full_name"], installation_id, None)
                if created:
                    enqueue("index", repo.id, job_id=f"index-{repo.id}")
        return {"ok": True}

    return {"ok": True, "ignored": x_github_event}
