# Musico

Musico is an AI-assisted music sketchpad built as a monorepo with a Vue 3 web client, a FastAPI backend, and a Postgres-polling background worker (`SELECT ... FOR UPDATE SKIP LOCKED`).

> **Note on legacy directories:** `frontend/` and `backend/` are the legacy JamFlow prototype. They are intentionally kept in place for now because the live Vercel site still builds from `frontend/`, and will be removed once Musico reaches feature parity.

## Monorepo structure

- `web/` — Vue 3 + Vite + TypeScript + Pinia frontend with Supabase Auth + Projects UI (Vercel)
- `api/` — FastAPI + Pydantic v2 + SQLAlchemy 2.x + Alembic backend with Supabase JWT verification & RLS (Render)
- `worker/` — Postgres-polling background job worker (Render)
- `docker-compose.yml` — Optional local Postgres 16 container for development and tests
- `Makefile` — Common install, dev, migrate, lint, format, test, and database commands

## Prerequisites

- Python 3.11+
- Node.js 22+ and npm
- Docker (for `make db-up`) or a local Postgres 16 instance

## Quick start (local Postgres, no Supabase account required for backend tests)

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

   `.env` is gitignored. Never expose `SUPABASE_SERVICE_ROLE_KEY` or `SUPABASE_JWT_SECRET` in `web/` or any `VITE_*` variable.

2. Install dependencies:

   ```bash
   make install
   ```

3. Start local Postgres and apply Alembic migrations from zero:

   ```bash
   make db-up
   make migrate
   ```

4. Start the web app (`http://localhost:5173`) and API (`http://localhost:8000`) together:

   ```bash
   make dev
   ```

5. Run lint and tests (includes migration-from-zero, DB-level RLS, and API-level isolation tests):

   ```bash
   make lint
   TEST_DATABASE_URL=postgresql://musico:musico@localhost:5432/musico make test
   ```

## Supabase setup (free tier)

To enable live Magic Link + GitHub OAuth sign-in in the browser:

1. **Create a project**: Sign in to [supabase.com/dashboard](https://supabase.com/dashboard), click **New project**, pick a region close to you, and save the database password.
2. **Configure Auth URLs**: In Supabase, go to **Authentication → URL Configuration**, set **Site URL** to `http://localhost:5173`, and add `http://localhost:5173` under **Redirect URLs**.
3. **Enable Email Magic Link**: Under **Authentication → Providers → Email**, keep **Enable Email provider** turned on.
4. **Enable GitHub OAuth**:
   - In GitHub, open **Settings → Developer settings → OAuth Apps → New OAuth App**.
   - Set **Homepage URL** to `http://localhost:5173` and **Authorization callback URL** to `https://<your-project-ref>.supabase.co/auth/v1/callback`.
   - Copy the GitHub **Client ID** and **Client Secret** into Supabase under **Authentication → Providers → GitHub** and save.
5. **Fill `.env`** (from Supabase **Project Settings → API** and **Project Settings → Database → Connect**):
   - `VITE_SUPABASE_URL` and `SUPABASE_URL` → Project URL (`https://<ref>.supabase.co`)
   - `VITE_SUPABASE_ANON_KEY` and `SUPABASE_ANON_KEY` → `anon` `public` key
   - `SUPABASE_SERVICE_ROLE_KEY` → `service_role` key (backend/worker only — never `VITE_*`)
   - `SUPABASE_JWT_SECRET` → Legacy JWT Secret (under **Project Settings → API → JWT Keys / JWT Secret**)
   - `DATABASE_URL` → Postgres URI connection string (replace `[YOUR-PASSWORD]` with your DB password)
6. **Apply migrations to Supabase** and launch locally:

   ```bash
   make migrate
   make dev
   ```

## Common commands

| Command | Description |
| --- | --- |
| `make install` | Create `.venv`, install `api/` + `worker/`, and install `web/` deps |
| `make dev` | Run `web/` (Vite) and `api/` (FastAPI) concurrently |
| `make dev-worker` | Run the `worker/` polling loop |
| `make migrate` | Apply Alembic migrations to `head` |
| `make migrate-down` | Roll back the latest Alembic migration |
| `make lint` | Run `ruff check`, `ruff format --check`, `eslint`, `prettier --check`, and `vue-tsc` |
| `make format` | Auto-format Python and frontend code |
| `make test` | Run `pytest` (`api/` + `worker/`) and `vitest` (`web/`) |
| `make db-up` / `make db-down` | Start / stop optional local Postgres 16 |

## Model licensing note

When optional text-to-audio generation (Meta MusicGen) is added in a later phase, note that MusicGen model weights are licensed under **CC-BY-NC 4.0** (non-commercial use only). Full model license and cost notes will live in `docs/models.md`.
