.PHONY: setup api worker web test eval-graph up

setup:            ## install backend and frontend dependencies
	cd backend && python -m venv .venv && .venv/bin/pip install -e ".[dev]"
	cd frontend && npm install

api:              ## run the API with SQLite and in-process jobs (no Docker needed)
	cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

worker:           ## run the Redis worker (only with QUEUE_MODE=rq)
	cd backend && .venv/bin/python -m app.worker

web:
	cd frontend && npm run dev

test:
	cd backend && .venv/bin/ruff check app tests && .venv/bin/pytest
	cd frontend && npx tsc --noEmit

eval-graph:
	backend/.venv/bin/python eval/run_eval.py graph

up:               ## full stack in Docker
	docker compose up --build
