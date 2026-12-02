# Deploying RepoLens

Two setups. Start with **A** (free) for a live demo link; move to **B** (about $5/month) if you want automatic PR reviews to work reliably.

| | A. Free demo | B. Always-on (about $5/month) |
| --- | --- | --- |
| Web | Vercel (free) | Vercel (free) |
| API | Render free web service | Railway Hobby |
| Jobs | inside the API process (`QUEUE_MODE=inline`) | separate worker + Redis (`QUEUE_MODE=rq`) |
| Database | Neon free Postgres | Railway Postgres (or Neon) |
| Downside | sleeps after 15 min idle; about 1 min to wake; webhooks sent while asleep fail | costs money |

Prices and limits change. Check each provider's pricing page before you sign up.

---

## A. Free demo: Vercel + Render + Neon

### 1. LLM key
Any OpenAI-compatible provider works. With Google Gemini (free tier, key from Google AI Studio):

```
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
LLM_API_KEY=<your key>
LLM_MODEL_FAST=gemini-3.1-flash-lite
LLM_MODEL_STRONG=gemini-3.1-flash-lite
```

Use a model that Google's pricing page lists as **free of charge**. A model without a free tier (for example `gemini-3.8-flash` at the time of writing) answers every call with `503 Service Unavailable` on a free key.

Free tiers allow only a few requests per minute. Keep `SUMMARY_CONCURRENCY=1` or `2` and index small repos first (under 200 files). Each file costs one LLM call. If the provider rejects `response_format`, set `LLM_JSON_MODE=false`; the client still parses JSON from the reply.

### 2. Database: Neon
1. Create a project at neon.com and copy the connection string (`postgresql://...?sslmode=require`).
2. Nothing else to do: the API runs the migrations (`alembic upgrade head`) every time it starts.

### 3. API: Render
1. render.com → **New → Blueprint** → pick this GitHub repo. Render reads `render.yaml`.
2. Fill in the values it asks for: `DATABASE_URL` (Neon), `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_FAST`, `LLM_MODEL_STRONG`, and `CORS_ORIGINS` (put your Vercel URL here after step 4, or a placeholder for now).
3. Deploy. Check `https://<name>.onrender.com/api/health`: it should return `{"ok": true, "llm_provider": "openai", ...}`.

### 4. Web: Vercel
1. vercel.com → **Add New → Project** → import this repo.
2. **Root Directory:** `frontend`.
3. Environment variable `NEXT_PUBLIC_API_URL=https://<name>.onrender.com`.
4. Deploy, then copy the Vercel URL into Render's `CORS_ORIGINS` (Render redeploys automatically).

### 5. Try it
Open the Vercel URL, paste a small public repo, watch it index, open the graph, ask a question, and review a PR by number from **Pull requests**.

### Free-tier behaviour to know
- **Cold starts:** after 15 minutes without traffic the API sleeps, and the first request takes about a minute. Open `/api/health` before a demo.
- **Interrupted jobs:** if the API sleeps or restarts mid-indexing, the job is queued again when it starts back up.
- **Webhooks:** GitHub gives up after 10 seconds, so a PR opened while the API is asleep is not reviewed automatically. Redeliver it from the GitHub App's **Advanced → Recent Deliveries**, or click **Review PR** in the dashboard.
- **Instance hours:** Render gives 750 free hours a month per workspace, enough for one always-awake service.

---

## B. Always-on: Railway (+ Vercel)

1. railway.com → New Project → **Deploy from GitHub repo** (this repo). Then add **PostgreSQL** and **Redis** from the project's **+ New** menu.
2. Service **api**: Root Directory `backend` (it builds the Dockerfile). Variables:
   ```
   DATABASE_URL=${{Postgres.DATABASE_URL}}
   REDIS_URL=${{Redis.REDIS_URL}}
   QUEUE_MODE=rq
   LLM_PROVIDER=openai
   LLM_BASE_URL=...  LLM_API_KEY=...  LLM_MODEL_FAST=...  LLM_MODEL_STRONG=...
   CORS_ORIGINS=https://<your-vercel-app>.vercel.app
   GITHUB_WEBHOOK_SECRET=<random string>
   ```
   Generate a public domain for it under **Settings → Networking**.
3. Service **worker**: add the same repo again, Root Directory `backend`, same variables, **Start Command** `python -m app.worker`, and no public domain.
4. Frontend on Vercel as in A.4, with `NEXT_PUBLIC_API_URL` set to the api's Railway domain.

---

## GitHub App (automatic PR reviews)

Without the app you can still review any public PR from the dashboard. Comments are posted to GitHub only when credentials exist.

1. github.com → Settings → Developer settings → **GitHub Apps → New GitHub App**.
2. Homepage URL: your Vercel URL. **Webhook URL:** `https://<api-domain>/api/webhooks/github`. **Webhook secret:** the same value as `GITHUB_WEBHOOK_SECRET` (on Render, copy the generated value from the service's Environment tab).
3. Repository permissions: **Contents: Read-only**, **Pull requests: Read and write**, **Metadata: Read-only**.
4. Subscribe to events: **Pull request**, **Push**.
5. Create the app, then **Generate a private key** (downloads a `.pem`).
6. Add to the API (and the worker on Railway):
   ```
   GITHUB_APP_ID=<App ID from the app page>
   GITHUB_APP_PRIVATE_KEY=<contents of the .pem>
   ```
   On Render or Railway, paste the whole PEM, including the BEGIN and END lines, into the variable.
7. **Install App** → choose a test repo. Open a PR there: within a minute the dashboard shows it, and a review appears on GitHub.

## When something fails

| Symptom | Check |
| --- | --- |
| Web shows network errors | `NEXT_PUBLIC_API_URL` is right, and `CORS_ORIGINS` contains the exact Vercel URL (no trailing slash) |
| Repo stuck on "Waiting for a worker" | `QUEUE_MODE=rq` but no worker is running, or the worker can't reach Redis |
| Indexing fails with `LLM API error 429` | Rate limit: lower `SUMMARY_CONCURRENCY`, use a smaller repo, or a paid key |
| `LLM API error 400` mentioning response_format | set `LLM_JSON_MODE=false` |
| Every Gemini call returns 503 | the model has no free tier on your key: switch to one listed as free (e.g. `gemini-3.1-flash-lite`) |
| Webhook deliveries show 401 | the webhook secret differs between GitHub and the API |
| Reviews appear in the dashboard but not on GitHub | the app is not installed on that repo, or `GITHUB_APP_PRIVATE_KEY` is malformed |
