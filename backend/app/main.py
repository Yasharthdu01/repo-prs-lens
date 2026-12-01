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
    yield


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
