"""Run the background worker: `python -m app.worker`."""

import logging

from redis import Redis
from rq import Queue, Worker

from app.config import get_settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    conn = Redis.from_url(settings.redis_url)
    Worker([Queue(settings.queue_name, connection=conn)], connection=conn).work(with_scheduler=False)


if __name__ == "__main__":
    main()
