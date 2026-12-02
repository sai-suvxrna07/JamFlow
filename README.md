# Musico

Musico is an AI-assisted music sketchpad built as a monorepo with a Vue 3 web client, a FastAPI backend, and a Postgres-polling background worker (`SELECT ... FOR UPDATE SKIP LOCKED`).

> **Note on legacy directories:** `frontend/` and `backend/` are the legacy JamFlow prototype. They are intentionally kept in place for now because the live Vercel site still builds from `frontend/`, and will be removed once Musico reaches feature parity.

## Monorepo structure

- `web/` — Vue 3 + Vite + TypeScript + Pinia frontend (Vercel)
- `api/` — FastAPI + Pydantic v2 backend (Render)
- `worker/` — Postgres-polling background job worker (Render)
- `docker-compose.yml` — Optional local Postgres 16 container for development
- `Makefile` — Common dev, lint, format, test, and database commands

## Prerequisites

- Python 3.11+
- Node.js 22+ and npm
- Docker (optional, for local Postgres via `docker compose`)

## Quick start

1. Copy the example environment file and fill in values as needed:

   ```bash
   cp .env.example .env
   ```

   `.env` is gitignored. Never expose `SUPABASE_SERVICE_ROLE_KEY` in `web/` or any `VITE_*` variable.

2. Install dependencies:

   ```bash
   make install
   ```

3. Start the web app (`http://localhost:5173`) and API (`http://localhost:8000`) together:

   ```bash
   make dev
   ```

4. Verify the API health check:

   ```bash
   curl -i http://localhost:8000/healthz
   ```

## Common commands

| Command | Description |
| --- | --- |
| `make install` | Create `.venv`, install `api/` + `worker/`, and install `web/` deps |
| `make dev` | Run `web/` (Vite) and `api/` (FastAPI) concurrently |
| `make dev-worker` | Run the `worker/` polling loop |
| `make lint` | Run `ruff check`, `ruff format --check`, `eslint`, `prettier --check`, and `vue-tsc` |
| `make format` | Auto-format Python and frontend code |
| `make test` | Run `pytest` (`api/` + `worker/`) and `vitest` (`web/`) |
| `make db-up` / `make db-down` | Start / stop optional local Postgres 16 |

## Model licensing note

When optional text-to-audio generation (Meta MusicGen) is added in a later phase, note that MusicGen model weights are licensed under **CC-BY-NC 4.0** (non-commercial use only). Full model license and cost notes will live in `docs/models.md`.
