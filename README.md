# Musicly

Musicly is a browser music studio for composing, arranging, and playing original tracks. The Vue 3 + Tone.js frontend and FastAPI + `music21` backend generate MIDI melodies, suggest chord progressions, and export MIDI, MusicXML, and JSON. Optional AI keys stay optional: the built-in theory and groove generators work with zero paid credentials.

The repository still contains the earlier Musico service layout (`api/`, `web/`, `worker/`) so existing Postgres, Alembic, and CI workflows keep working.

## Architecture

```
                     +-------------------------------+
                     |   Vercel (web/ Vue 3 + Vite)  |
                     | Tone.js · @tonejs/midi · Pinia|
                     +---------------+---------------+
                                     | HTTPS (Supabase JWT)
                                     v
+-----------------------+    +-------+-----------------------+
|  Supabase Auth + RLS  |<-->|  Render Web Service (api/)    |
|  Postgres 16 + Storage|    |  FastAPI · SQLAlchemy · mido  |
|  (private buckets)    |    |  music21 · OpenAI / Gemini    |
+-----------+-----------+    +-------+-----------------------+
            ^                        | INSERT INTO jobs (queued)
            |                        v
            |                +-------+-----------------------+
            +--------------->| Render web service (worker/)  |
            SELECT ... FOR   | /healthz + SKIP LOCKED poll   |
            UPDATE SKIP      | Demucs (Replicate / mock)     |
            LOCKED           +-------------------------------+
```

## Monorepo Layout

- `web/` — Vue 3 + Vite + TypeScript + Pinia frontend (`Tone.js`, `@tonejs/midi`, `WaveSurfer.js`, Vitest, Playwright E2E)
- `api/` — FastAPI + Pydantic v2 + SQLAlchemy 2.x + Alembic backend (`music21`, `mido`, swappable AI providers, RLS on every table)
- `worker/` — Postgres-polling job worker (`SELECT ... FOR UPDATE SKIP LOCKED`, no Redis). On Render's free plan it runs as a second web service that also serves `GET /healthz` on `$PORT`.
- `docs/models.md` — Model & library licenses (including Meta MusicGen `CC-BY-NC 4.0` non-commercial notice) and GPU budget guardrails
- `docs/monitoring-and-launch.md` — UptimeRobot / Better Stack `/healthz` monitoring, production launch checklist, and truthful resume bullet templates
- `scripts/metrics.py` — Postgres metrics script (users, projects, generations by type, job latency p50/p95, success rate, monthly AI cost)
- `render.yaml` — Render Blueprint for free web services `musico-api` and `musico-worker`
- `web/vercel.json` — Vercel SPA config for deploying `web/`
- `frontend/` & `backend/` — Legacy JamFlow prototype (retained until Musico is live on Vercel + Render, then removed in a cleanup PR)

## Local Development

### Prerequisites

- Python 3.11+ (`python3.12` recommended)
- Node.js 20+ (22 recommended)
- PostgreSQL 16 (via `make db-up` with Docker Compose or a local Postgres instance)

### Setup & Run

```bash
cp .env.example .env
make install
make db-up            # or point DATABASE_URL in .env to your local Postgres
make migrate          # applies Alembic migrations 0001..0004 (tables + RLS)
make dev              # starts FastAPI (:8000) and Vite (:5173)
```

In a second terminal, start the job worker (poll loop plus `GET /healthz` on `$PORT`, or port 10000 when `PORT` is unset):

```bash
make dev-worker
```

Verify health:

```bash
curl http://localhost:8000/healthz
# {"status":"ok","service":"musico-api"}
curl http://localhost:10000/healthz
# {"status":"ok","service":"musico-worker"}
```

### Tests, Coverage & Linting

```bash
make lint             # Ruff check/format, ESLint, Prettier, vue-tsc
make test             # Pytest (>= 80% coverage gate on api/) + Vitest
make test-e2e         # Playwright Chromium E2E (login -> project -> melody -> play)
```

## Model Licenses & Safety Notices

See [`docs/models.md`](docs/models.md) for the complete table. Key points:

- **Audio/Theory libraries**: Tone.js (MIT), `@tonejs/midi` (MIT), WaveSurfer.js (BSD-3), `mido` (MIT), `music21` (BSD-3).
- **Demucs (`htdemucs`)**: MIT license. Users are reminded in the UI to upload only audio they have rights to process (max 20 MB / 5 min).
- **Meta MusicGen (`facebook/musicgen-small`)**: Code is MIT, **weights are CC-BY-NC 4.0 (non-commercial only)**. Disabled by default (`ENABLE_MUSICGEN=false`).
- **Paid GPU guardrail**: Paid GPU calls are disabled by default (`ENABLE_PAID_GPU=false`, `MONTHLY_GPU_BUDGET_USD=0.0`). Set `REPLICATE_API_TOKEN`, `ENABLE_PAID_GPU=true`, and an explicit `MONTHLY_GPU_BUDGET_USD` cap before enabling live GPU jobs.

## Deployment (Supabase + Render + Vercel)

1. **Supabase**:
   - Create a Supabase project, enable **Email Magic Link** and **GitHub OAuth** in Authentication -> Providers, and create a private storage bucket named `musico-audio`.
   - Copy `Project URL`, `anon` key, `service_role` key (backend/worker ONLY — never expose to `web/`), `JWT Secret`, and the Postgres `DATABASE_URL` (Direct or Session pooler URI).
2. **Render (`api/` + `worker/`)**:
   - In Render Dashboard, choose **New -> Blueprint** and connect `sai-suvxrna07/JamFlow`. Render reads `render.yaml` and creates two free **web** services: `musico-api` (`/healthz`) and `musico-worker` (`/healthz` plus the Postgres poll loop). Free plans reject background workers, so `musico-worker` is not a worker service.
   - Fill in the `sync: false` secrets on both services (`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `CORS_ORIGINS=https://<your-vercel-url>`, optional `OPENAI_API_KEY` / `GEMINI_API_KEY` for MIDI & text AI, and optional `LYRIA_API_KEY` / `ELEVENLABS_API_KEY` for stereo loops, instrumentals & song-structure audio generation on `POST /api/ai/beat`).
   - Migrations (`alembic upgrade head`) run automatically on `musico-api` boot.
3. **Vercel (`web/`)**:
   - Create a **new Vercel project** (e.g. `musico-web`) linked to `sai-suvxrna07/JamFlow` with **Root Directory = `web`** (this keeps the legacy `jam-flow` Vercel deployment intact during cutover).
   - Set Environment Variables in Vercel:
     - `VITE_API_URL=https://<your-musico-api>.onrender.com`
     - `VITE_SUPABASE_URL=https://<your-project>.supabase.co`
     - `VITE_SUPABASE_ANON_KEY=<your-supabase-anon-key>`
   - Add your live Vercel URL to Supabase Authentication -> URL Configuration (Site URL + Redirect URLs) and to Render's `CORS_ORIGINS`.
4. **Legacy Cleanup**:
   - Once Musico is verified live end-to-end on Vercel + Render, retire the old `jam-flow` Vercel project (or point its domain to `musico-web`) and open a cleanup PR deleting legacy `frontend/` and `backend/`.

## Monitoring & Metrics

- **Database metrics**: run `DATABASE_URL=postgresql://... make metrics` (or `python scripts/metrics.py --days 30 --json`) to query registered/active users, projects created, AI generations by type, job latency p50/p95, job success rate, and month-to-date GPU cost directly from Postgres.
- **Uptime & launch runbook**: see [`docs/monitoring-and-launch.md`](docs/monitoring-and-launch.md) for UptimeRobot / Better Stack `/healthz` monitoring setup, the complete secrets/cutover checklist, and truthful resume bullet templates.
