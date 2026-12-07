# Musico Models, Libraries, Licenses, and Cost Controls

This document records every third-party model, audio library, license, and cost guardrail used by Musico.

## Audio & Music Theory Libraries

| Component | Package / Model | License | Hosting / Runtime | Commercial Use |
| --- | --- | --- | --- | --- |
| Browser transport & synth | Tone.js | MIT | Client browser | Allowed |
| MIDI read/write (web) | `@tonejs/midi` | MIT | Client browser | Allowed |
| Waveform rendering | WaveSurfer.js | BSD-3-Clause | Client browser | Allowed |
| MIDI conversion (backend) | `mido` | MIT | Render CPU (`api/`) | Allowed |
| Chord theory & key analysis | `music21` | BSD-3-Clause | Render CPU (`api/`) | Allowed |

## Bundled Starter Sample Pack

| Pack | Location | License | Generation / Provenance | Commercial Use |
| --- | --- | --- | --- | --- |
| Musico Core Starter Kit (10 one-shot WAVs: kicks, snare, clap, closed/open hats, rim, tom, C2 808 sub, C4 warm pluck) | `web/public/samples/` (`manifest.json`, `LICENSE.txt`) | **CC0 1.0 Universal** | Programmatically synthesized from scratch via `scripts/generate_starter_samples.py` (no copyrighted third-party packs) | Allowed |

## AI Models & Providers

| Feature | Model / Provider | Code License | Weights / API Terms | Typical Cost Estimate | Guardrails |
| --- | --- | --- | --- | --- | --- |
| Text -> MIDI melody & chord variation | OpenAI (`gpt-6-luna` via `OPENAI_MODEL`) or Google Gemini (`gemini-3.5-flash-lite`) | API service | Provider ToS | ~$0.0005 – $0.002 / generation | Daily per-user quota (`DAILY_GENERATION_LIMIT`), OpenAI strict `json_schema` Structured Outputs + quality gate + one corrective retry; Gemini only after OpenAI failure when `LLM_PROVIDER=auto`; rule-based last |
| Loops, Instrumentals & Song Structure (stereo audio) | Unofficial self-hosted [suno-api](https://github.com/gcui-art/suno-api) (`SUNO_MODEL`, default `chirp-v3-5`); Google Gemini API Lyria (`lyria-3.5` / `lyria-3-clip-preview`); ElevenLabs Music API (`music_v2_5` with `composition_plan` chunks) | API service / LGPL-3.0 wrapper | **Suno: unofficial — may violate Suno ToS; cookies expire; service may break.** Lyria SynthID watermark; ElevenLabs paid Music API plans govern commercial rights | Suno: credit-based (unknown USD); Lyria: $0.08 / song, $0.04 / clip; ElevenLabs: $0.15 / min | Routed on `POST /api/ai/beat` when `SUNO_API_BASE_URL`, `LYRIA_API_KEY`, or `ELEVENLABS_API_KEY` is set (`MUSIC_PROVIDER=auto` order: Suno → Lyria → ElevenLabs); **never store `SUNO_COOKIE` in musico-api**; graceful degrade when unconfigured/failing; SSRF-safe audio fetch; bounded poll/timeout/size; durable daily quota. Setup: [`docs/suno-setup.md`](suno-setup.md) |
| AI Studio: Beat Maker & Context-Aware Project Fill (MIDI / DAW parts) | `ProjectContextAnalyzer` (`music21`) + OpenAI beat model (`gpt-6.2-sol` via `OPENAI_BEAT_MODEL`, `reasoning_effort=low`) / Luna (`OPENAI_MODEL`) before Gemini / Gemini backup (`gemini-3.5-flash-lite`) / deterministic rule-based fallback | BSD-3-Clause (`music21`) + API service | Provider ToS | OpenAI beat: ~$0.01 – $0.04 / generation (structured JSON + low reasoning); Luna fallback cheaper; Gemini backup ~$0.001 – $0.003; rule-based $0.00 | `LLM_PROVIDER=auto` = OpenAI Sol first (param recovery → Luna on non-auth failure), Gemini only after OpenAI chain fails, then rule-based; Test AI Keys runs a separate beat-shaped Sol probe; strict Structured Outputs; last beat failure persisted on `/api/ai/status` |

## OpenAI model IDs (verified against official docs)

| Env var | Default model ID | Role | Docs | Notes |
| --- | --- | --- | --- | --- |
| `OPENAI_MODEL` | `gpt-6-luna` | Cheap melody / chord / `/api/ai/test` Luna ping | [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) | $0.10 / $0.50 per 1M in/out; Chat Completions uses `max_completion_tokens` + `reasoning_effort=none`; also the verified OpenAI beat fallback before Gemini |
| `OPENAI_BEAT_MODEL` | `gpt-6.2-sol` | Beat Maker / Context Fill structured JSON (+ separate `/api/ai/test` beat probe row) | [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) | $2 / $10 per 1M in/out; supports Structured Outputs; **rejects** `reasoning_effort=none` **and** `minimal` (we send `low`); prefer over Astra for cost. If Sol cannot be verified for your key, set this to `gpt-6-luna`. |
| `OPENAI_FALLBACK_MODEL` | `gpt-4.1-mini` | Used when configured model is missing, not permitted, or times out | [GPT-4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini) | Widely available; no `reasoning_effort` |
| `OPENAI_BEAT_TIMEOUT_S` | `35` | Read timeout for beat/fill OpenAI calls | — | Per-stage timeouts: connect 5s / write write 15s / read = this value. Sol + strict JSON often needs >15s. |
| `LLM_CHAIN_BUDGET_S` | `50` | OpenAI→Gemini wall budget before rule-based | — | Prevents burning the whole Render request on a slow Sol call then Gemini |

**Cost tradeoff:** Luna is ~20× cheaper on input than Sol and is fine for short melody/chord JSON. Beat/fill prompts are larger and musically sensitive, so Sol remains the default beat model **with** `reasoning_effort=low` (PR #36 wrongly used `minimal`, which Sol rejects with HTTP 400). On unsupported-param 400, Musico adjusts once (e.g. bump effort to `low` / drop the field), then tries Luna / `OPENAI_FALLBACK_MODEL` before Gemini. Empty Sol content also retries on Luna before cross-provider failover. Token budget for beat JSON defaults to `LLM_MAX_OUTPUT_TOKENS_BEAT=6144` (empty-content / MAX_TOKENS retries bump to 8192; long multi-role songs may generate in role chunks). Astra (`gpt-6.2-astra`) is stronger but ~4× Sol on output ($40/1M) and is not the default. Parameter reference: [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) (`max_completion_tokens` replaces deprecated `max_tokens`) and [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

Offline scoring (no paid calls): `python scripts/score_beat_quality.py` runs mocked fixtures through the validator + quality gate.
| Audio -> MIDI extraction *(optional worker)* | Spotify Basic Pitch (`basic-pitch` CPU) or deterministic `mock-basic-pitch` fallback | **Apache-2.0** | **Apache-2.0** | $0.00 (CPU worker) | Gated by `AUDIO_TO_MIDI_PROVIDER` (`mock` by default; `basic_pitch` optional on worker); runs strictly in async `worker/` via `FOR UPDATE SKIP LOCKED`, never inside the FastAPI web process |
| Stem separation (4 stems: vocals, drums, bass, other) | Meta Demucs (`htdemucs`) via Replicate / Modal | MIT | MIT | ~$0.01 – $0.02 / 30 s clip on Replicate GPU | Async Postgres worker (`FOR UPDATE SKIP LOCKED`), max upload 20 MB / 5 min, disabled for paid GPU unless `ENABLE_PAID_GPU=true` + `REPLICATE_API_TOKEN` + `MONTHLY_GPU_BUDGET_USD > 0` |
| Text -> audio clip *(optional stretch)* | Meta MusicGen (`facebook/musicgen-small` via AudioCraft) | MIT | **CC-BY-NC 4.0 (Non-Commercial Only)** | ~$0.02 – $0.03 / 10–30 s clip on GPU | **Disabled by default (`ENABLE_MUSICGEN=false`)**; clearly labeled non-commercial only in UI, API responses, and README; requires explicit `ENABLE_MUSICGEN=true`, `ENABLE_PAID_GPU=true`, `REPLICATE_API_TOKEN`, and `MONTHLY_GPU_BUDGET_USD > 0` |

## Important Licensing & Rights Notices

1. **Meta MusicGen (`CC-BY-NC 4.0`)**: Model weights are licensed strictly for **non-commercial** use. Do not enable or monetize MusicGen outputs in commercial products without switching to a commercially licensed audio model.
2. **User Audio Uploads (Stem Separation)**: Users are explicitly warned in the UI to upload only audio they own or have permission to process. All uploaded audio and separated stems are stored in private buckets (`musico-audio`) behind owner-only Row Level Security (`auth.uid()`) and short-expiry signed URLs (300 s default).
3. **Budget Cap Enforcement**: Every job logs `provider`, `latency_ms`, and `cost_estimate` to the `jobs` table. Before dispatching paid GPU runs, the worker sums current-month `cost_estimate` and refuses to call paid providers if the spend would exceed `MONTHLY_GPU_BUDGET_USD`.
