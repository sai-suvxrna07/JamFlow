# Suno music provider setup (unofficial)

Musico can use [gcui-art/suno-api](https://github.com/gcui-art/suno-api) as a **self-hosted** music-audio backend. That project wraps Suno’s web UI; it is **not** an official Suno API.

## Risks (read first)

- Using suno-api **may violate Suno’s terms of service**.
- Session **cookies expire**; when they do, generation and `/api/get_limit` fail until you refresh `SUNO_COOKIE` on the suno-api service.
- Captchas, layout changes, or account limits can **break** the wrapper without notice.
- Musico **degrades gracefully**: if `SUNO_API_BASE_URL` is unset or Suno fails, Beat Maker falls through to Lyria / ElevenLabs (when configured) or the rule-based MIDI engine. The UI never requires Suno.

**Do not put `SUNO_COOKIE` (or a 2Captcha key) in the JamFlow repo, Vercel web env, or the browser bundle.** Those secrets belong only on the separate suno-api deployment.

## What Sai must do

### 1. Suno account + cookie

1. Sign in at [suno.com/create](https://suno.com/create).
2. Open DevTools → Network, refresh, find a request with `?__clerk_api_version`.
3. Copy the full **Cookie** request header value.

### 2. 2Captcha (recommended)

1. Create a [2Captcha](https://2captcha.com) account, top up, and copy the API key.
2. Suno frequently shows hCaptcha; without 2Captcha, suno-api often cannot generate.

### 3. Deploy suno-api (separate service)

Clone and deploy [gcui-art/suno-api](https://github.com/gcui-art/suno-api) on its own Vercel project or Render/Docker host — **not** inside musico-api.

Set env vars **on that service only**:

| Variable | Where | Notes |
| --- | --- | --- |
| `SUNO_COOKIE` | suno-api only | Browser cookie from step 1 |
| `TWOCAPTCHA_KEY` | suno-api only | 2Captcha API key |
| `BROWSER` | suno-api | e.g. `chromium` |
| `BROWSER_HEADLESS` | suno-api | `true` |
| `BROWSER_LOCALE` | suno-api | e.g. `en` |

Smoke-test: `GET https://<your-suno-api>/api/get_limit` should return JSON like `credits_left`, `period`, `monthly_limit`.

Optional: put a shared-secret reverse-proxy / middleware in front of suno-api so random clients cannot burn your credits.

### 4. Point musico-api at suno-api

On the **JamFlow API** (Render `musico-api`), set:

| Variable | Required | Notes |
| --- | --- | --- |
| `SUNO_API_BASE_URL` | yes (to enable) | Origin only, e.g. `https://suno-api.example.com` — no trailing path |
| `SUNO_API_KEY` | no | Shared secret; sent as `Authorization: Bearer` and `X-API-Key` |
| `SUNO_MODEL` | no | Default `chirp-v3-5` |
| `SUNO_POLL_TIMEOUT_S` | no | Default `90` — max time polling `/api/get` |
| `SUNO_POLL_INTERVAL_S` | no | Default `3` |
| `MUSIC_PROVIDER` | no | `auto` (default: Suno → Lyria → ElevenLabs) or `suno` |

Leave `SUNO_API_BASE_URL` empty to keep Suno disabled.

### 5. Verify in the app

1. Open AI Studio → **Test AI Keys**.
2. The **Suno** chip / row should show configured + credits left (from `/api/get_limit`), or the exact safe error.
3. Generate a beat with audio enabled; progress can take up to ~90s of polling. Use **Cancel** if you need to abort the client request.

## How Musico talks to suno-api

| Step | Endpoint | Notes |
| --- | --- | --- |
| Submit | `POST /api/custom_generate` | Prompt + style tags + instrumental flag; `wait_audio=false` |
| Poll | `GET /api/get?ids=…` | Bounded timeout/backoff until `streaming` / `complete` |
| Quota probe | `GET /api/get_limit` | Used by Test AI Keys only (no generation) |
| Audio | Server-side HTTPS fetch of `audio_url` | Allowlisted hosts (e.g. `*.suno.ai` + your base host), public DNS only, size-capped; returned as base64 to the existing preview player |

## Ops tips

- When credits hit zero or the cookie dies, Test AI Keys fails and Beat Maker skips Suno (auto failover).
- Refresh `SUNO_COOKIE` on the suno-api service whenever Suno logs you out.
- Prefer keeping suno-api private (auth header / IP allowlist) even though Musico already keeps the cookie off the web app.
