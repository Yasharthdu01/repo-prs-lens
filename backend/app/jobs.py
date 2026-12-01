"""Background jobs and the queue. Webhooks and API calls only enqueue; workers do the slow work.

QUEUE_MODE=rq    -> jobs go to Redis and run in `python -m app.worker` (production)
QUEUE_MODE=inline -> jobs run in a background thread in the API process (local dev and tests)
"""

from __future__ import annotations

import logging
import threading

from app.config import get_settings

log = logging.getLogger(__name__)

_inline_running: set[str] = set()
_inline_lock = threading.Lock()


def run_index(repo_id: int, force: bool = False) -> None:
    from app.indexer.pipeline import index_repo

    index_repo(repo_id, force=force)


def run_review(repo_id: int, number: int) -> None:
    from app.agent.service import review_pr

    review_pr(repo_id, number)


JOBS = {"index": run_index, "review": run_review}


def enqueue(kind: str, *args, job_id: str) -> str:
    """Enqueue once per job_id: a duplicate webhook delivery while a job is pending is a no-op."""
    settings = get_settings()
    func = JOBS[kind]
    if settings.queue_mode == "inline":
        with _inline_lock:
            if job_id in _inline_running:
                return job_id
            _inline_running.add(job_id)

        def target():
            try:
                func(*args)
            except Exception:  # noqa: BLE001  (already recorded on the repo / PR row)
                log.exception("inline job %s failed", job_id)
            finally:
                with _inline_lock:
                    _inline_running.discard(job_id)

        threading.Thread(target=target, name=job_id, daemon=True).start()
        return job_id

    from redis import Redis
    from rq import Queue
    from rq.exceptions import NoSuchJobError
    from rq.job import Job

    conn = Redis.from_url(settings.redis_url)
    try:
        job = Job.fetch(job_id, connection=conn)
        if job.get_status(refresh=True) in ("queued", "started", "deferred", "scheduled"):
            return job_id
        job.delete()
    except NoSuchJobError:
        pass
    Queue(settings.queue_name, connection=conn).enqueue(
        func, *args, job_id=job_id, job_timeout=1800, result_ttl=3600, failure_ttl=86400
    )
    return job_id
