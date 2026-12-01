FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir .
COPY alembic.ini ./
COPY alembic ./alembic

RUN useradd --create-home repolens && mkdir -p /data && chown repolens /data
USER repolens
ENV PYTHONUNBUFFERED=1 WORKDIR=/data/work
EXPOSE 8000

# API by default; the worker service overrides this with `python -m app.worker`
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
