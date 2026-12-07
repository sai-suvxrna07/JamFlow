import { markRaw, shallowRef, type ShallowRef } from "vue";

import type {
  AiArrangementSection,
  AiGeneratedPart,
  BeatGenerateResponse,
  FillGenerateResponse,
  MidiNote,
  PatternStep,
} from "./api";

/** Keep large MIDI/step arrays out of Vue's deep Proxy graph. */
export function markPatternEventsRaw(
  notes: MidiNote[],
  steps: PatternStep[],
): { notes: MidiNote[]; steps: PatternStep[] } {
  return {
    notes: markRaw(notes),
    steps: markRaw(steps),
  };
}

/** Store AI generation payloads without deep reactivity (thousands of notes). */
export function storeGenerationResult<T extends BeatGenerateResponse | FillGenerateResponse>(
  target: ShallowRef<T | null>,
  result: T,
): void {
  target.value = markRaw(result);
}

export function createGenerationResultRef<
  T extends BeatGenerateResponse | FillGenerateResponse,
>(): ShallowRef<T | null> {
  return shallowRef(null) as ShallowRef<T | null>;
}

/**
 * Decode a large base64 audio payload off the critical path.
 * Prefer idle time; fall back to a macrotask so Apply/UI can paint first.
 */
export function decodeBase64AudioDeferred(
  audioBase64: string,
  mimeType: string,
  onReady: (url: string | null) => void,
): { cancel: () => void } {
  let cancelled = false;
  let idleId: number | null = null;
  let timeoutId: ReturnType<typeof setTimeout> | null = null;

  const run = () => {
    if (cancelled) return;
    try {
      const raw = atob(audioBase64);
      const bytes = new Uint8Array(raw.length);
      // Chunk the copy so a multi-MB decode yields to the event loop mid-way.
      const CHUNK = 64 * 1024;
      let offset = 0;
      const copyChunk = () => {
        if (cancelled) return;
        const end = Math.min(offset + CHUNK, raw.length);
        for (let i = offset; i < end; i += 1) {
          bytes[i] = raw.charCodeAt(i);
        }
        offset = end;
        if (offset < raw.length) {
          timeoutId = setTimeout(copyChunk, 0);
          return;
        }
        const blob = new Blob([bytes], { type: mimeType || "audio/mpeg" });
        onReady(URL.createObjectURL(blob));
      };
      copyChunk();
    } catch {
      onReady(null);
    }
  };

  if (typeof window !== "undefined" && "requestIdleCallback" in window) {
    idleId = window.requestIdleCallback(() => run(), { timeout: 1200 });
  } else {
    timeoutId = setTimeout(run, 0);
  }

  return {
    cancel: () => {
      cancelled = true;
      if (idleId !== null && typeof window !== "undefined" && "cancelIdleCallback" in window) {
        window.cancelIdleCallback(idleId);
      }
      if (timeoutId !== null) clearTimeout(timeoutId);
    },
  };
}

export function yieldToMain(): Promise<void> {
  return new Promise((resolve) => {
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => resolve());
      return;
    }
    setTimeout(resolve, 0);
  });
}

/** Rough payload size for perf assertions / progress UI. */
export function countGenerationEvents(
  parts: AiGeneratedPart[],
  sections?: AiArrangementSection[] | null,
): { notes: number; steps: number; sections: number } {
  let notes = 0;
  let steps = 0;
  for (const part of parts) {
    notes += part.notes?.length ?? 0;
    steps += part.steps?.length ?? 0;
  }
  const secs = sections ?? [];
  for (const sec of secs) {
    for (const pd of sec.parts_data ?? []) {
      notes += pd.notes?.length ?? 0;
      steps += pd.steps?.length ?? 0;
    }
  }
  return { notes, steps, sections: secs.length };
}

/** Build a dense full-song mock used by unit + e2e perf checks. */
export function buildLargeBeatFixture(options?: {
  sectionCount?: number;
  notesPerPart?: number;
  partCount?: number;
  includeAudioBase64Bytes?: number;
}): BeatGenerateResponse {
  const sectionCount = options?.sectionCount ?? 12;
  const notesPerPart = options?.notesPerPart ?? 64;
  const partCount = options?.partCount ?? 6;
  const roles = ["drums", "bass", "chords", "lead", "pad", "drums"] as const;
  const kinds = ["sampler", "synth", "fm_synth", "synth", "synth", "drum_kit"] as const;

  const parts: AiGeneratedPart[] = Array.from({ length: partCount }, (_, i) => {
    const role = roles[i % roles.length]!;
    const kind = kinds[i % kinds.length]!;
    const isDrum = role === "drums";
    return {
      role,
      name: `AI Part ${i + 1}`,
      kind,
      color: ["#f97316", "#a78bfa", "#2dd4bf", "#38bdf8", "#facc15", "#fb7185"][i % 6]!,
      instrument_json: isDrum
        ? { sampleUrl: "/samples/kick-punch.wav", rootNote: 36, presetId: "kick-trap" }
        : { presetId: i % 2 === 0 ? "glide-808" : "electric-rhodes", rootNote: 36 + i },
      mixer_insert_index: Math.min(14, i + 1),
      volume: 0.85,
      pan: (i % 5) * 0.1 - 0.2,
      effects: [],
      sends: [],
      steps: isDrum
        ? Array.from({ length: 64 }, (__, s) => ({
            active: s % 4 === 0 || s % 16 === 10,
            velocity: 0.9,
            pitch_offset: 0,
          }))
        : [],
      notes: isDrum
        ? []
        : Array.from({ length: notesPerPart }, (__, n) => ({
            pitch: 36 + ((n + i) % 24),
            start: (n % 16) * 0.25,
            duration: 0.25 + (n % 3) * 0.125,
            velocity: 0.7 + (n % 4) * 0.05,
          })),
    };
  });

  const barsPerSection = 4;
  const sections: AiArrangementSection[] = Array.from({ length: sectionCount }, (_, s) => {
    const kindsList = ["intro", "verse", "chorus", "bridge", "beat_switch", "outro"] as const;
    const section_kind = kindsList[s % kindsList.length]!;
    return {
      name: `${section_kind} ${s + 1}`,
      section_kind,
      bar_start: s * barsPerSection,
      bars: barsPerSection,
      pattern_bars: 4,
      step_count: 64 as const,
      length_beats: 16,
      swing: 0.12,
      variation: s % 2 === 0 ? "full" : "sparse",
      active_roles: parts.map((p) => p.role),
      parts_data: parts.map((part, partIndex) => ({
        part_index: partIndex,
        part_name: part.name,
        role: part.role,
        steps: part.steps,
        notes:
          part.notes.length > 0
            ? part.notes.map((n, ni) => ({
                ...n,
                start: (n.start + (s % 4) * 0.125) % 16,
                pitch: Math.min(108, n.pitch + (s % 3)),
                velocity: Math.min(1, n.velocity + (ni % 5) * 0.01),
              }))
            : [],
      })),
    };
  });

  let generated_audio = null as BeatGenerateResponse["generated_audio"];
  if (options?.includeAudioBase64Bytes && options.includeAudioBase64Bytes > 0) {
    const bytes = new Uint8Array(options.includeAudioBase64Bytes);
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = i % 256;
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    generated_audio = {
      audio_base64: btoa(binary),
      mime_type: "audio/mpeg",
      sample_rate_hz: 44100,
      channels: 2,
      duration_s: 90,
      provider: "mock",
      model: "perf-fixture",
      structure_notes: "perf fixture audio",
    };
  }

  return {
    pattern_name: "Perf Full Song",
    step_count: 64,
    length_beats: 16,
    swing: 0.12,
    parts,
    arrangement_sections: sections,
    total_bars: sectionCount * barsPerSection,
    suggested_bpm: 92,
    suggested_key: "F minor",
    style_profile: "perf",
    generated_audio,
    provider: "mock",
    model: "perf-fixture",
    used_fallback: true,
    fallback_reason: "perf fixture",
    attempts: 1,
    latency_ms: 12,
    cost_estimate: 0,
    usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
    warnings: [],
    quota: {
      date: "2026-12-07",
      used: 1,
      limit: 100,
      remaining: 99,
    },
  };
}

/** Measure a sync block for regression tests (ms). */
export function measureSyncMs(fn: () => void): number {
  const start =
    typeof performance !== "undefined" && typeof performance.now === "function"
      ? performance.now()
      : Date.now();
  fn();
  const end =
    typeof performance !== "undefined" && typeof performance.now === "function"
      ? performance.now()
      : Date.now();
  return end - start;
}
