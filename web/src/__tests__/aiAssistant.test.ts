import type { Session } from "@supabase/supabase-js";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  formatApiErrorDetail,
  generateBeat,
  generateMelody,
  getAiStatus,
  suggestChords,
  testAiProviders,
} from "../lib/api";
import { useAuthStore } from "../stores/auth";
import { useTimelineStore } from "../stores/timeline";

describe("Phase 3 AI melody and chords client flow", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const auth = useAuthStore();
    auth.setSession({
      access_token: "test-token",
      token_type: "bearer",
      expires_in: 3600,
      refresh_token: "refresh",
      user: {
        id: "00000000-0000-0000-0000-000000000001",
        email: "sai@example.com",
        app_metadata: {},
        user_metadata: {},
        aud: "authenticated",
        created_at: "2026-12-01T00:00:00Z",
      },
    } as Session);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("inserts AI melody and music21 chord tracks into timeline store", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            notes: [
              { pitch: 60, start: 0, duration: 1, velocity: 0.85 },
              { pitch: 64, start: 1, duration: 1, velocity: 0.8 },
            ],
            midi_base64: "TVRoZA==",
            provider: "mock",
            attempts: 1,
            warnings: [],
            quota: { date: "2026-12-01", used: 1, limit: 20, remaining: 19 },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            key: "C major",
            mood: "uplifting",
            chords: [
              {
                roman: "I",
                symbol: "C",
                pitch_classes: ["C", "E", "G"],
                midi_notes: [60, 64, 67],
                start_beat: 0,
                duration_beats: 4,
              },
            ],
            explanation: "Diatonic tonic chord.",
            variation_chords: null,
            variation_explanation: null,
            provider: "music21",
            llm_used: false,
            quota: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const melody = await generateMelody("test-token", {
      prompt: "bright synth hook",
      key: "C major",
      bpm: 120,
      bars: 4,
      time_signature: "4/4",
    });
    expect(melody.notes).toHaveLength(2);
    expect(melody.quota.remaining).toBe(19);

    const timeline = useTimelineStore();
    const track = timeline.addGeneratedMidiTrack(
      "AI Melody",
      "bright synth hook",
      melody.notes,
      16,
    );
    expect(timeline.tracks).toHaveLength(1);
    expect(track.clips[0]?.midi_json).toHaveLength(2);
    expect(timeline.dirty).toBe(true);

    const chords = await suggestChords("test-token", {
      key: "C major",
      mood: "uplifting",
      bars: 4,
      vary_with_llm: false,
    });
    expect(chords.chords[0]?.symbol).toBe("C");
  });

  it("maps opaque browser Load failed TypeError to a clear retryable ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new TypeError("Load failed")));

    await expect(
      generateBeat("test-token", {
        prompt: "trap beat",
        genre: "trap",
        key: "C minor",
        bpm: 140,
        bars: 2,
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      message: expect.stringContaining("Could not reach the Musicly API server"),
    });
    expect(new ApiError(0, "x").status).toBe(0);
  });

  it("fetches /api/ai/status and runs /api/ai/test with live provider diagnostics", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            llm_provider: "auto",
            openai_configured: true,
            gemini_configured: true,
            providers: [
              {
                provider: "openai",
                configured: true,
                model: "gpt-6-luna",
                last_ok: null,
                last_latency_ms: null,
                last_error: null,
                last_checked_at: null,
              },
              {
                provider: "gemini",
                configured: true,
                model: "gemini-3.5-flash-lite",
                last_ok: null,
                last_latency_ms: null,
                last_error: null,
                last_checked_at: null,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            results: [
              {
                provider: "openai",
                configured: true,
                ok: true,
                model: "gpt-6-luna",
                latency_ms: 210,
                error: null,
                http_status: null,
                error_type: null,
                error_code: null,
                error_message: null,
                hint: null,
                failure_kind: null,
                key_prefix: "sk-proj",
                key_length: 48,
                key_chars_removed: 0,
                key_well_formed: true,
                model_requested: "gpt-6-luna",
                model_used: "gpt-6-luna",
                model_fallback_used: false,
                models_list_ok: true,
                timeout_stage: null,
                timeout_budget_s: null,
              },
              {
                provider: "gemini",
                configured: true,
                ok: false,
                model: "gemini-3.5-flash-lite",
                latency_ms: 145,
                error:
                  "gemini: HTTP 403 [PERMISSION_DENIED] API key not valid — API key invalid, lacks access, or API/billing is disabled for this project.",
                http_status: 403,
                error_type: "PERMISSION_DENIED",
                error_code: null,
                error_message: "API key not valid",
                hint: "API key invalid, lacks access, or API/billing is disabled for this project.",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const status = await getAiStatus("test-token");
    expect(status.openai_configured).toBe(true);
    expect(status.providers).toHaveLength(2);

    const testRes = await testAiProviders("test-token", "all");
    expect(testRes.results[0]?.ok).toBe(true);
    expect(testRes.results[1]?.error).toContain("HTTP 403");
  });

  it("formats FastAPI 422 validation error arrays with field names instead of bare HTTP 422", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [
              {
                type: "string_too_long",
                loc: ["body", "prompt"],
                msg: "String should have at most 4000 characters",
              },
            ],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    await expect(
      generateBeat("test-token", {
        prompt: "a".repeat(4001),
        genre: "boom_bap",
        bars: 2,
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      message: "prompt: String should have at most 4000 characters",
    });

    expect(
      formatApiErrorDetail(
        [
          { loc: ["body", "prompt"], msg: "Value error, Must not be blank." },
          { loc: ["body", "song_bars"], msg: "Input should be less than or equal to 64" },
        ],
        422,
      ),
    ).toBe("prompt: Must not be blank.; song_bars: Input should be less than or equal to 64");
    expect(formatApiErrorDetail("Custom server error", 422)).toBe("Custom server error");
    expect(formatApiErrorDetail(null, 422)).toBe("HTTP 422");
  });

  it("handles Suno, Lyria and ElevenLabs status and stereo generated_audio beat responses", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            llm_provider: "auto",
            music_provider: "auto",
            openai_configured: false,
            gemini_configured: false,
            suno_configured: true,
            lyria_configured: true,
            elevenlabs_configured: true,
            providers: [
              {
                provider: "suno",
                configured: true,
                model: "chirp-v3-5",
                last_ok: true,
                last_latency_ms: 90,
                last_error: "suno: 42 credits left (day)",
                last_checked_at: null,
              },
              {
                provider: "lyria",
                configured: true,
                model: "lyria-3.5",
                last_ok: true,
                last_latency_ms: 180,
                last_error: null,
                last_checked_at: null,
              },
              {
                provider: "elevenlabs",
                configured: true,
                model: "music_v2_5",
                last_ok: null,
                last_latency_ms: null,
                last_error: null,
                last_checked_at: null,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            pattern_name: "Late Night Loop",
            step_count: 16,
            length_beats: 16,
            swing: 0.1,
            parts: [],
            generated_audio: {
              audio_base64: "SUQzAw==",
              mime_type: "audio/mpeg",
              sample_rate_hz: 44100,
              channels: 2,
              duration_s: 96,
              provider: "lyria:lyria-3.5",
              model: "lyria-3.5",
              structure_notes: "[Intro] stereo groove",
            },
            provider: "lyria:lyria-3.5",
            model: "lyria-3.5",
            used_fallback: false,
            attempts: 1,
            latency_ms: 320,
            cost_estimate: 0.08,
            quota: { date: "2026-12-03", used: 1, limit: 20, remaining: 19 },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const status = await getAiStatus("test-token");
    expect(status.suno_configured).toBe(true);
    expect(status.lyria_configured).toBe(true);
    expect(status.elevenlabs_configured).toBe(true);
    expect(status.providers.some((p) => p.provider === "suno")).toBe(true);

    const beat = await generateBeat("test-token", {
      prompt: "late night stereo R&B instrumental",
      genre: "rnb",
      song_bars: 48,
    });
    expect(beat.provider).toBe("lyria:lyria-3.5");
    expect(beat.generated_audio?.channels).toBe(2);
    expect(beat.generated_audio?.mime_type).toBe("audio/mpeg");
  });
});
