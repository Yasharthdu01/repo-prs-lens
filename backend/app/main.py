import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes_pulls, routes_repos, routes_system, routes_webhooks
from app.config import get_settings
from app.db import init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Local SQLite convenience. With Postgres, `alembic upgrade head` runs before the server starts.
    if get_settings().database_url.startswith("sqlite"):
        init_db()
    resume_interrupted_jobs()
    yield


def resume_interrupted_jobs() -> None:
    """In inline mode, jobs live inside this process. If the server restarted or a free host put it to sleep
    mid-job, the repo or PR would show "indexing"/"reviewing" forever. Queue those jobs again."""
    if get_settings().queue_mode != "inline":
        return  # with RQ, jobs survive in Redis and the worker picks them up
    from sqlalchemy import select

    from app.db import session_scope
    from app.jobs import enqueue
    from app.models import PullRequest, Repo

    with session_scope() as db:
        repos = list(db.scalars(select(Repo.id).where(Repo.status.in_(("queued", "indexing")))))
        prs = list(db.execute(select(PullRequest.repo_id, PullRequest.number).where(
            PullRequest.status.in_(("queued", "reviewing")))))
    for repo_id in repos:
        logging.getLogger(__name__).info("resuming index of repo %s", repo_id)
        enqueue("index", repo_id, job_id=f"index-{repo_id}")
    for repo_id, number in prs:
        enqueue("review", repo_id, number, job_id=f"review-{repo_id}-{number}")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="RepoLens API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(routes_system.router)
    app.include_router(routes_repos.router)
    app.include_router(routes_pulls.router)
    app.include_router(routes_webhooks.router)
    return app


app = create_app()
