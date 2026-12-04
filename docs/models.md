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
| Text -> MIDI melody & chord variation | OpenAI (`gpt-6-luna`; replaces deprecated `gpt-4o-mini`) or Google Gemini (`gemini-3.5-flash-lite`; replaces deprecated `gemini-2.5-flash`) | API service | Provider ToS | ~$0.0005 – $0.002 / generation | Daily per-user quota (`DAILY_GENERATION_LIMIT`), strict Pydantic JSON schema validation + retry-on-invalid, deterministic mock fallback when keys are unset |
| Loops, Instrumentals & Song Structure (stereo audio) | Google Gemini API Lyria (`lyria-3.5` full songs / `lyria-3-clip-preview` 30s loops) & ElevenLabs Music API (`music_v2_5` with `composition_plan` chunks) | API service | Provider ToS (Lyria outputs include SynthID watermark; ElevenLabs paid Music API plans govern commercial rights) | Lyria: $0.08 / song (`lyria-3.5`), $0.04 / 30s clip (`lyria-3-clip-preview`); ElevenLabs: $0.15 / min (`music_v2_5`) | Routed on `POST /api/ai/beat` **only** when `LYRIA_API_KEY` or `ELEVENLABS_API_KEY` is configured (`MUSIC_PROVIDER=auto`); automatic failover (`lyria` -> `elevenlabs` -> existing LLM/rule-based MIDI engine), bounded timeout (`MUSIC_REQUEST_TIMEOUT_S`, max 90s), bounded response size cap (`MAX_MUSIC_RESPONSE_BYTES`, 12 MiB), server-side-only keys with log redaction, zero-cost `/api/ai/test` pings, durable daily quota deduction |
| AI Studio: Beat Maker & Context-Aware Project Fill (MIDI fallback / DAW parts) | `ProjectContextAnalyzer` (`music21`) + OpenAI (`gpt-6-luna`) / Google Gemini (`gemini-3.5-flash-lite`) / deterministic rule-based fallback | BSD-3-Clause (`music21`) + API service | Provider ToS | ~$0.001 – $0.0025 / generation ($0.00 on rule-based fallback) | Daily per-user quota (`DAILY_GENERATION_LIMIT`), strict Pydantic schema validation + up to 3 retry-on-invalid attempts, optional scale lock, telemetry logged to `ai_generations` |
| Audio -> MIDI extraction *(optional worker)* | Spotify Basic Pitch (`basic-pitch` CPU) or deterministic `mock-basic-pitch` fallback | **Apache-2.0** | **Apache-2.0** | $0.00 (CPU worker) | Gated by `AUDIO_TO_MIDI_PROVIDER` (`mock` by default; `basic_pitch` optional on worker); runs strictly in async `worker/` via `FOR UPDATE SKIP LOCKED`, never inside the FastAPI web process |
| Stem separation (4 stems: vocals, drums, bass, other) | Meta Demucs (`htdemucs`) via Replicate / Modal | MIT | MIT | ~$0.01 – $0.02 / 30 s clip on Replicate GPU | Async Postgres worker (`FOR UPDATE SKIP LOCKED`), max upload 20 MB / 5 min, disabled for paid GPU unless `ENABLE_PAID_GPU=true` + `REPLICATE_API_TOKEN` + `MONTHLY_GPU_BUDGET_USD > 0` |
| Text -> audio clip *(optional stretch)* | Meta MusicGen (`facebook/musicgen-small` via AudioCraft) | MIT | **CC-BY-NC 4.0 (Non-Commercial Only)** | ~$0.02 – $0.03 / 10–30 s clip on GPU | **Disabled by default (`ENABLE_MUSICGEN=false`)**; clearly labeled non-commercial only in UI, API responses, and README; requires explicit `ENABLE_MUSICGEN=true`, `ENABLE_PAID_GPU=true`, `REPLICATE_API_TOKEN`, and `MONTHLY_GPU_BUDGET_USD > 0` |

## Important Licensing & Rights Notices

1. **Meta MusicGen (`CC-BY-NC 4.0`)**: Model weights are licensed strictly for **non-commercial** use. Do not enable or monetize MusicGen outputs in commercial products without switching to a commercially licensed audio model.
2. **User Audio Uploads (Stem Separation)**: Users are explicitly warned in the UI to upload only audio they own or have permission to process. All uploaded audio and separated stems are stored in private buckets (`musico-audio`) behind owner-only Row Level Security (`auth.uid()`) and short-expiry signed URLs (300 s default).
3. **Budget Cap Enforcement**: Every job logs `provider`, `latency_ms`, and `cost_estimate` to the `jobs` table. Before dispatching paid GPU runs, the worker sums current-month `cost_estimate` and refuses to call paid providers if the spend would exceed `MONTHLY_GPU_BUDGET_USD`.
