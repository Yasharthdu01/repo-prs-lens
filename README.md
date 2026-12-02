# RepoLens

Paste a GitHub repo and get a dependency graph built from its imports, plain-English explanations of every file and folder, Q&A with file citations, and an AI pull request reviewer that tells you which other files a change can break.

![PR impact on the dependency graph](docs/graph-pr-impact.png)

> Screenshots were taken with the offline `fake` LLM provider, so the summary text in them is placeholder output. Replace them with screenshots from a run with a real model.

## What it does

| Feature | How |
| --- | --- |
| **Dependency graph** | Tree-sitter parses every Python, JS and TS file; imports are resolved to files (relative imports, packages, `src/` roots, `tsconfig` path aliases). **No LLM involved**, so every edge is real. |
| **Repo explainer** | Layered LLM summaries: file → folder → repo overview (purpose, stack, architecture, entry points, how to run), plus an onboarding guide ranked by how many files import each file. |
| **Repo Q&A** | The model picks the relevant files from summaries, gets their summaries, graph neighbours and code, and answers with cited paths. Cited files light up on the graph. |
| **PR review agent** | A LangGraph agent reviews the diff with context, can ask for more (read a file, list importers), and posts one GitHub review with inline comments and an impact summary. |
| **Impact analysis** | For every PR: which files import the changed files (1 and 2 hops), shown in the review and on the graph. |
| **PR Q&A** | "Could this break checkout?" answered from the diff, findings and impact list. |

## Architecture

```mermaid
flowchart LR
  GH[GitHub] -- webhooks --> API[FastAPI]
  Web[Next.js dashboard] -- REST + SSE --> API
  API -- enqueue --> Q[(Redis queue)]
  Q --> W[Worker]
  W -- git clone --> GH
  W -- review comments --> GH
  W --> LLM[LLM API]
  API -- Q&A --> LLM
  W --> PG[(PostgreSQL)]
  API --> PG
```

**Two phases.** Indexing runs once per commit in the worker: clone, parse imports, build the graph, write layered summaries, save everything to Postgres. After that, the overview and graph are plain database reads. Q&A is the only live LLM call from the dashboard.

**The LLM never sees the whole repo.** Every answer is built from a small, targeted context: the overview, the files the model picked, and their neighbours in the graph.

### PR review agent

```
gather_context ─► review ─► (tools ─► review)* ─► filter ─► persist ─► post
```

- **gather_context**: diff with new-side line numbers, summaries of the changed files, and the impact set from the import graph.
- **review**: structured JSON findings (path, line, severity, category, confidence), plus optional context requests.
- **tools**: `read_file`, `get_importers`, `get_summary`. Capped by tool calls (6), rounds (3) and a token budget.
- **filter**: drops low-confidence, duplicate and off-diff findings, snaps lines to the nearest added line, and caps the review at 10 comments.
- **persist**: unique on (PR, head commit), so a webhook retried by GitHub never produces a second review.
- **post**: one GitHub review, posted with `event=COMMENT`.

Diffs and code are treated as untrusted input. Instructions hidden in them (prompt injection) are reported as a security finding.

## Quick start (no Docker, no API key)

```bash
make setup                 # backend venv + frontend deps
make api                   # http://localhost:8000, SQLite, jobs in-process, fake LLM
make web                   # http://localhost:3000
```

Open http://localhost:3000, paste `https://github.com/tiangolo/full-stack-fastapi-template` and click **Connect and index**.

The default `LLM_PROVIDER=fake` returns deterministic placeholder text. It is there so the whole pipeline runs and is testable offline. For real output, create `backend/.env`:

```bash
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1      # or Gemini / Groq / OpenRouter / Ollama, see .env.example
LLM_API_KEY=sk-...
LLM_MODEL_FAST=gpt-4o-mini                  # check your provider's current model names
LLM_MODEL_STRONG=gpt-4o-mini
```

## Full stack with Docker

```bash
cp .env.example .env       # fill in LLM_API_KEY at minimum
docker compose up --build  # Postgres, Redis, API (runs migrations), worker, web
```

## Automatic PR reviews (GitHub App)

1. GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App**.
2. Set the webhook URL to `https://<your-api>/api/webhooks/github` and choose a webhook secret.
3. Permissions: **Contents: Read**, **Pull requests: Read and write**, **Metadata: Read**.
4. Subscribe to these events: **Pull request** and **Push**.
5. Generate a private key. Set `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` (a path to the `.pem`, or its text with `\n`) and `GITHUB_WEBHOOK_SECRET`.
6. Install the app on a repo. Opening a PR queues a review, and pushing to the default branch re-indexes the repo (only changed files are re-summarised).

For local testing, forward webhooks with [smee.io](https://smee.io) or a Cloudflare tunnel.

Without the app, you can still review any public PR from the dashboard (**Pull requests → Review PR**). Comments are only posted when credentials exist.

## Evaluation

```bash
python eval/run_eval.py graph                                    # import-graph precision/recall (no LLM)
python eval/run_eval.py impact eval/datasets/impact_cases.json   # impact list vs hand-checked importers
python eval/run_eval.py qa     eval/datasets/qa_cases.json       # correct-file citation rate
python eval/run_eval.py review eval/datasets/review_cases.json   # planted-bug recall, false alarms, injection
```

Copy the `*.example.json` files and fill them in. Results are saved to `eval/results/`. Numbers produced with the fake provider only check the wiring.

## Tests

```bash
make test   # ruff + pytest (unit + full API flow on a generated git repo) + TypeScript check
```

The end-to-end test builds a real two-language git repo with a `refs/pull/1/head` ref. It then connects, indexes, queries the graph, asks a streamed question, runs the review agent (including its tool loop and idempotency) and checks the webhooks.

## Deployment

Step-by-step guide, free and paid setups: **[docs/DEPLOY.md](docs/DEPLOY.md)**. `render.yaml` deploys the free API setup as a Render Blueprint.


| Part | Suggested host |
| --- | --- |
| Web | Vercel (set `NEXT_PUBLIC_API_URL`) |
| API + worker | Railway / Render / Fly.io: two services from `backend/Dockerfile`, worker command `python -m app.worker` |
| Postgres | Neon or Supabase |
| Redis | Upstash (`rediss://` URL) |

Set `CORS_ORIGINS` to the web URL. `DAILY_SPEND_CAP_USD` and `RATE_LIMIT_PER_MINUTE` protect a public demo.

## Design decisions

- **Graph from parsing, not from the LLM.** An LLM-drawn graph invents connections. Parsing is exact, cheap, and testable (the graph eval scores 100% on the fixture).
- **No vector database in v1.** Layered summaries plus graph neighbours give enough context for understanding-level questions, with one less service to run.
- **Queue between webhooks and work.** GitHub expects a webhook response within 10 seconds, and a review takes longer.
- **One OpenAI-compatible client.** Switching provider is a configuration change, and every call is logged with tokens, cost and latency.

## Known limitations

- Languages: Python, JavaScript, TypeScript. Other files are ignored in the graph.
- Imports resolved by heuristics can miss bundler-only aliases (for example in `vite.config`). The count of unresolved imports is shown on the overview.
- Q&A answers come from summaries plus the code of the top 2 files, so line-level questions are weaker.
- The rate limiter is in memory (per API instance).
- Repos are capped at `MAX_REPO_FILES` (default 2,000 code files).

## Project structure

```
backend/
  app/indexer/     git checkout, Tree-sitter parsing, import resolution, graph
  app/summaries/   layered file/folder/repo summaries with hash caching
  app/qa/          repo and PR Q&A (select → context → streamed answer)
  app/agent/       diff parsing, LangGraph review agent, review job
  app/api/         FastAPI routes, webhooks, rate limiting
  app/llm.py       OpenAI-compatible client, cost tracking, spend cap
  alembic/         migrations
  tests/
frontend/          Next.js App Router, React Flow graph
eval/              evaluation runner and dataset formats
```
