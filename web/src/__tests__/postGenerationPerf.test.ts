import { createPinia, setActivePinia } from "pinia";
import { isReactive, isShallow, markRaw, reactive, shallowRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  buildLargeBeatFixture,
  countGenerationEvents,
  decodeBase64AudioDeferred,
  measureSyncMs,
  storeGenerationResult,
} from "../lib/aiGenerationPerf";
import { useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";

vi.mock("../lib/audio/dawEngine", () => ({
  dawAudioEngine: {
    syncChannels: vi.fn(),
    syncMixerInserts: vi.fn(),
    setBpm: vi.fn(),
    setMetronome: vi.fn(),
    playPattern: vi.fn().mockResolvedValue(undefined),
    playSong: vi.fn().mockResolvedValue(undefined),
    stop: vi.fn(),
    stopAll: vi.fn(),
    auditionChannel: vi.fn().mockResolvedValue(undefined),
    auditionSample: vi.fn().mockResolvedValue(undefined),
    getMasterPeak: vi.fn().mockReturnValue({ leftDb: -60, rightDb: -60, clipped: false }),
    getInsertPeak: vi.fn().mockReturnValue({ leftDb: -60, rightDb: -60, clipped: false }),
    resetAllClipIndicators: vi.fn(),
    updateLivePattern: vi.fn(),
    updateLiveSong: vi.fn(),
  },
}));

describe("post-generation performance path", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("stores large beat payloads without deep-proxying every note", () => {
    const fixture = buildLargeBeatFixture({ sectionCount: 12, notesPerPart: 48, partCount: 6 });
    const stats = countGenerationEvents(fixture.parts, fixture.arrangement_sections);
    expect(stats.notes).toBeGreaterThan(1000);
    expect(stats.sections).toBe(12);

    const deepMs = measureSyncMs(() => {
      const deep = reactive(structuredClone(fixture));
      // Touch nested collections so Vue walks the graph.
      expect(deep.parts.length).toBe(6);
      expect(deep.arrangement_sections?.length).toBe(12);
      let walked = 0;
      for (const part of deep.parts) walked += part.notes.length;
      for (const sec of deep.arrangement_sections ?? []) {
        for (const pd of sec.parts_data) walked += pd.notes.length;
      }
      expect(walked).toBeGreaterThan(1000);
      expect(isReactive(deep)).toBe(true);
    });

    const shallowHolder = shallowRef<typeof fixture | null>(null);
    const shallowMs = measureSyncMs(() => {
      storeGenerationResult(shallowHolder, fixture);
      expect(isShallow(shallowHolder)).toBe(true);
      const note = shallowHolder.value?.parts.find((p) => p.notes.length > 0)?.notes[0];
      expect(note).toBeTruthy();
      expect(isReactive(note!)).toBe(false);
    });

    // Shallow/markRaw store must stay cheap even for a full-song payload.
    expect(shallowMs).toBeLessThan(250);
    expect(shallowMs).toBeLessThanOrEqual(deepMs + 50);
  });

  it("applies a dense 48-bar fixture under a soft sync budget and keeps notes markRaw", async () => {
    const daw = useDawStore();
    const timeline = useTimelineStore();
    daw.projectId = "proj-perf";
    daw.channels = [];
    daw.patterns = [];
    daw.playlistLanes = [];
    timeline.project = {
      id: "proj-perf",
      name: "Perf",
      bpm: 120,
      key: "C major",
      time_signature: "4/4",
      swing: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      tracks: [],
    } as unknown as typeof timeline.project;

    const fixture = buildLargeBeatFixture({ sectionCount: 12, notesPerPart: 64, partCount: 6 });
    const progress: Array<[number, number]> = [];

    const started = performance.now();
    const applied = await daw.applyGeneratedPartsToDaw({
      patternName: fixture.pattern_name,
      stepCount: fixture.step_count,
      lengthBeats: fixture.length_beats,
      swing: fixture.swing,
      parts: fixture.parts,
      arrangementSections: fixture.arrangement_sections,
      suggestedBpm: fixture.suggested_bpm,
      suggestedKey: fixture.suggested_key,
      applyTempoKey: true,
      placeOnPlaylist: true,
      chunked: false,
      onProgress: (done, total) => progress.push([done, total]),
    });
    const elapsed = performance.now() - started;

    expect(applied).not.toBeNull();
    expect(applied?.patternIds).toHaveLength(12);
    expect(daw.playlistLanes[0]?.items.length).toBe(12);
    expect(progress.at(-1)?.[0]).toBe(12);

    const sampleNotes = daw.getNotesForChannel(daw.channels[1]!.id);
    expect(sampleNotes.length).toBeGreaterThan(10);
    // markRaw notes should not be individually reactive proxies
    expect(isReactive(sampleNotes[0]!)).toBe(false);

    // Soft CI budget: applying ~4k+ events should stay interactive on the store path.
    expect(elapsed).toBeLessThan(4000);
  });

  it("decodes generated audio off the critical path", async () => {
    const fixture = buildLargeBeatFixture({ includeAudioBase64Bytes: 120_000 });
    expect(fixture.generated_audio?.audio_base64.length).toBeGreaterThan(1000);

    const url = await new Promise<string | null>((resolve) => {
      decodeBase64AudioDeferred(
        fixture.generated_audio!.audio_base64,
        fixture.generated_audio!.mime_type,
        resolve,
      );
    });
    expect(url).toMatch(/^blob:/);
    if (url) URL.revokeObjectURL(url);
  });

  it("keeps undo snapshots markRaw so history does not re-proxy the song graph", async () => {
    const daw = useDawStore();
    daw.projectId = "proj-hist";
    daw.channels = [];
    daw.patterns = [];
    daw.playlistLanes = [];
    const fixture = buildLargeBeatFixture({ sectionCount: 4, notesPerPart: 32, partCount: 3 });
    await daw.applyGeneratedPartsToDaw({
      patternName: fixture.pattern_name,
      stepCount: fixture.step_count,
      lengthBeats: fixture.length_beats,
      swing: fixture.swing,
      parts: fixture.parts,
      arrangementSections: fixture.arrangement_sections,
      placeOnPlaylist: true,
      chunked: false,
    });
    expect(daw.canUndoDaw).toBe(true);
    // Internal stack is not exported; verify undo still works and notes stay non-reactive.
    daw.undoDaw();
    expect(daw.patterns).toHaveLength(0);
    daw.redoDaw();
    expect(daw.patterns.length).toBeGreaterThan(0);
    const notes = daw.getNotesForChannel(daw.channels.find((c) => c.kind !== "sampler")!.id);
    if (notes[0]) {
      expect(isReactive(notes[0])).toBe(false);
    }
    // sanity: markRaw identity helper still works in this environment
    expect(isReactive(markRaw({ a: 1 }))).toBe(false);
  });
});
