# Monitoring, Metrics & Production Launch Guide

This guide covers Phase 6 observability (`scripts/metrics.py` + uptime monitoring on `/healthz`), the exact launch checklist for Sai's live Supabase/Render/Vercel accounts, and truthful resume bullet templates.

---

## 1. Running Database Metrics (`scripts/metrics.py`)

`scripts/metrics.py` connects directly to Postgres using `DATABASE_URL` (use a read-only or session-pooler connection string in production; never commit credentials). It computes real counts, percentiles, and costs without fabricating values (`N/A` is printed when there are no observations yet).

```bash
# Human-readable summary (trailing 30 days by default)
DATABASE_URL="postgresql://..." python scripts/metrics.py

# Custom window or JSON output for dashboards / archiving
DATABASE_URL="postgresql://..." python scripts/metrics.py --days 7 --json
```

Tracked metrics:
- **Users**: registered (`profiles`), active in last 7 days, active in trailing window (union of recent `projects`, `jobs`, `usage_quota`, `assets`).
- **Projects & Timeline**: total projects, projects created in window, total tracks & clips.
- **AI Generations by Type**: melody generations (`SUM(usage_quota.generations_used)`), `stem_separation` jobs, and `text_to_audio` jobs.
- **Job Reliability & Latency**: queued/running/succeeded/failed counts, job success rate (`succeeded / (succeeded + failed)`), and `p50` / `p95` latency (`percentile_cont`) overall and per job type.
- **AI / GPU Cost**: month-to-date (UTC), trailing window, and all-time `SUM(jobs.cost_estimate)`.

---

## 2. Uptime Monitoring on `/healthz`

Monitor `https://<your-musico-api>.onrender.com/healthz`, which returns HTTP `200` with `{"status":"ok","service":"musico-api","db":"ok"}`. It stays `200` for Render's health check even when Postgres is down (`"status":"degraded","db":"error"`), so point uptime monitors at `/readyz`, which returns `503` when the database is unreachable. The worker's `/healthz` reports `"db"` the same way.

### Option A: UptimeRobot (Free Tier — Recommended)
1. Create a free account at [uptimerobot.com](https://uptimerobot.com).
2. Click **Add New Monitor**:
   - **Monitor Type**: `HTTP(s)` on `/readyz` (or `Keyword` matching `"db":"ok"` on `/healthz`).
   - **Friendly Name**: `Musico API (/healthz)`
   - **URL**: `https://<your-musico-api>.onrender.com/healthz`
   - **Monitoring Interval**: `5 minutes` (keeps Render free-tier web service responsive and logs real uptime %).
   - **Request Timeout**: `30–60 seconds` (Render free instances cold-start in ~20–45s after 15 minutes of inactivity).
3. Add an **Alert Contact** (email or Discord/Slack webhook) to receive downtime notifications.
4. Optionally enable a public status page or export the 30-day uptime percentage for reporting.

### Option B: Better Stack Uptime (Free Tier)
1. Create a free account at [betterstack.com/uptime](https://betterstack.com/uptime).
2. Create a monitor targeting `https://<your-musico-api>.onrender.com/healthz` with a `3 minute` check interval, `200` expected status, and keyword check `"musico-api"`.
3. Configure email alerts on two consecutive failures (avoids false alarms during a single Render cold start).

---

## 3. Live Deployment & Secrets Checklist (for Sai)

No secrets are stored in git. Complete these steps once to go live:

1. **Supabase** ([supabase.com](https://supabase.com))
   - Create project and enable **Email Magic Link** + **GitHub OAuth** under *Authentication -> Providers*.
   - Create private Storage bucket `musico-audio` under *Storage -> Buckets*.
   - Copy: `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, and Postgres `DATABASE_URL`.
2. **Render** ([dashboard.render.com](https://dashboard.render.com))
   - **New -> Blueprint** -> connect `sai-suvxrna07/JamFlow` (reads `render.yaml` on `main`). This creates two free web services, `musico-api` and `musico-worker`. Free plans cannot run a background worker, so `musico-worker` binds `$PORT` and serves `GET /healthz` while the `SKIP LOCKED` poll loop runs in the same process.
   - Set `sync: false` secrets on `musico-api` and `musico-worker`:
     - `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`
     - `CORS_ORIGINS=https://<your-musico-web>.vercel.app`
     - Optional LLM keys: `OPENAI_API_KEY` or `GEMINI_API_KEY` (works with rule-based fallback if omitted)
     - Optional paid GPU stems: only set `REPLICATE_API_TOKEN`, `ENABLE_PAID_GPU=true`, `STEM_PROVIDER=replicate`, and an explicit `MONTHLY_GPU_BUDGET_USD` cap (e.g. `10.0`) when you want live GPU billing.
   - Verify `https://<your-musico-api>.onrender.com/healthz` returns `200` with `"service":"musico-api"`.
   - Verify `https://<your-musico-worker>.onrender.com/healthz` returns `200` with `"service":"musico-worker"`. Free web services sleep after about 15 minutes without requests, which pauses job polling. Point an uptime check at the worker `/healthz` URL if queued jobs must keep moving.
3. **Vercel** ([vercel.com/new](https://vercel.com/new))
   - Create a **new project** (`musico-web`) connected to `sai-suvxrna07/JamFlow` with **Root Directory = `web`**. (Keeping this separate preserves the legacy `jam-flow` project until cutover.)
   - Set environment variables:
     - `VITE_API_URL=https://<your-musico-api>.onrender.com`
     - `VITE_SUPABASE_URL=https://<your-project>.supabase.co`
     - `VITE_SUPABASE_ANON_KEY=<your-anon-key>`
   - Add the live Vercel URL to Supabase *Authentication -> URL Configuration* (Site URL + Redirect URLs) and Render `CORS_ORIGINS`.
4. **Uptime Monitor**: configure UptimeRobot or Better Stack against `https://<your-musico-api>.onrender.com/healthz`.
5. **Legacy Cleanup PR**: once Musico is verified end-to-end on the live Vercel + Render URLs, retire the old `jam-flow` Vercel project (or transfer its domain) and open a cleanup PR deleting legacy `frontend/` and `backend/`.

---

## 4. Truthful Resume Bullet Templates

Only cite verified measurements with real date ranges; never estimate or inflate usage numbers. Fill in the `[TBD]` items directly from `scripts/metrics.py` and your uptime monitor after launch.

- **Verified engineering bullet (ready as soon as live)**:
  > Built **Musico**, an AI-assisted browser music studio prototype (Vue 3, TypeScript, Tone.js, FastAPI, PostgreSQL/Supabase) supporting multi-track MIDI/audio playback, `.mid` export, `music21` diatonic chord suggestions, LLM-to-MIDI melody generation with Pydantic schema retry, and async Postgres `SKIP LOCKED` stem separation jobs; enforced owner-only Row-Level Security across 7 tables with 89.8% backend test coverage (`pytest-cov` CI gate ≥ 80%) and Playwright end-to-end verification.

- **Post-launch impact bullet (fill from `scripts/metrics.py` + UptimeRobot)**:
  > Deployed **Musico** on Vercel, Render, and Supabase with automated GitHub Actions CI/CD and `/healthz` monitoring ([TBD]% uptime over [TBD date range]), serving [TBD] registered users and [TBD] generated melodies/stem jobs at [TBD] ms p95 job latency and $[TBD]/mo GPU cost (integrating MIT-licensed Demucs `htdemucs` and non-commercial `CC-BY-NC 4.0` Meta MusicGen behind budget-capped provider interfaces).
