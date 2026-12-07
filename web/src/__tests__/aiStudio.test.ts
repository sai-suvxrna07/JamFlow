import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  BEAT_GENRE_OPTIONS,
  BEAT_SONG_LENGTH_OPTIONS,
  MAX_AI_PROMPT_CHARS,
  type AiArrangementSection,
  type AiGeneratedPart,
  computeBeatMotifBars,
} from "../lib/api";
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
    auditionChannel: vi.fn().mockResolvedValue(undefined),
    auditionSample: vi.fn().mockResolvedValue(undefined),
    getMasterPeak: vi.fn().mockReturnValue({ leftDb: -60, rightDb: -60, clipped: false }),
    getInsertPeak: vi.fn().mockReturnValue({ leftDb: -60, rightDb: -60, clipped: false }),
    resetAllClipIndicators: vi.fn(),
  },
}));

describe("AI Studio DAW integration", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("applies Beat Maker / Context Fill parts into editable channels, mixer inserts, pattern & playlist with undo/redo", async () => {
    const daw = useDawStore();
    daw.projectId = "proj-ai-test";
    daw.channels = [];
    daw.patterns = [];
    daw.playlistLanes = [];

    const parts: AiGeneratedPart[] = [
      {
        role: "drums",
        name: "AI Trap Kick",
        kind: "sampler",
        color: "#ff7a2f",
        instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
        mixer_insert_index: 1,
        steps: Array.from({ length: 16 }, (_, i) => ({
          active: i === 0 || i === 6 || i === 10,
          velocity: 0.9,
          pitch_offset: 0,
        })),
        notes: [],
      },
      {
        role: "bass",
        name: "AI Sub 808",
        kind: "synth",
        color: "#a78bfa",
        instrument_json: { waveform: "triangle", rootNote: 36 },
        mixer_insert_index: 5,
        steps: [],
        notes: [
          { pitch: 36, start: 0, duration: 1.5, velocity: 0.9 },
          { pitch: 43, start: 2, duration: 1.5, velocity: 0.85 },
        ],
      },
    ];

    const applied = await daw.applyGeneratedPartsToDaw({
      patternName: "Trap Beat",
      stepCount: 16,
      lengthBeats: 4,
      swing: 0.08,
      parts,
      targetMode: "new_pattern",
      placeOnPlaylist: true,
      barStart: 0,
      chunked: false,
    });

    expect(applied).not.toBeNull();
    expect(daw.channels).toHaveLength(2);
    expect(daw.channels[0].mixer_insert_index).toBe(1);
    expect(daw.channels[1].mixer_insert_index).toBe(5);
    expect(daw.patterns).toHaveLength(1);
    expect(daw.activePattern?.name).toBe("Trap Beat");

    // Verify mixer inserts were automatically labeled from generic Insert N
    const ins5 = daw.mixerInserts.find((m) => m.insert_index === 5);
    expect(ins5?.name).toBe("AI Sub 808");

    // Verify bass notes & kick steps are editable
    const bassId = daw.channels[1].id;
    expect(daw.getNotesForChannel(bassId)).toHaveLength(2);
    expect(daw.selectedChannelId).toBe(bassId);
    expect(daw.playlistLanes).toHaveLength(1);
    expect(daw.playlistLanes[0].items).toHaveLength(1);

    // Undo reverts the entire AI generation cleanly
    expect(daw.canUndoDaw).toBe(true);
    daw.undoDaw();
    expect(daw.channels).toHaveLength(0);
    expect(daw.patterns).toHaveLength(0);

    // Redo restores it
    daw.redoDaw();
    expect(daw.channels).toHaveLength(2);
    expect(daw.patterns).toHaveLength(1);
  });

  it("serializes live DAW snapshot for Context Fill", () => {
    const daw = useDawStore();
    daw.projectId = "proj-ctx";
    const ch = daw.addChannel("fm_synth", { name: "Rhodes" });
    expect(ch).not.toBeNull();
    daw.createPattern("Main");

    const snap = daw.serializeContextSnapshot();
    expect(snap.channels).toHaveLength(1);
    expect(snap.channels[0].name).toBe("Rhodes");
    expect(snap.patterns).toHaveLength(1);
  });

  it("applies full-song multi-section arrangement with mixer FX, sends, BPM/key, and single-step undo", async () => {
    const daw = useDawStore();
    const timeline = useTimelineStore();
    daw.projectId = "proj-song-test";
    daw.channels = [];
    daw.patterns = [];
    daw.playlistLanes = [];
    timeline.project = {
      id: "proj-song-test",
      name: "Late Night Song",
      bpm: 120,
      key: "C major",
      time_signature: "4/4",
      swing: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      tracks: [],
    } as unknown as typeof timeline.project;

    const parts: AiGeneratedPart[] = [
      {
        role: "drums",
        name: "OVO Deep Kick",
        kind: "sampler",
        color: "#f97316",
        instrument_json: {
          presetId: "kick-trap",
          sampleUrl: "/samples/kick-808.wav",
          rootNote: 36,
        },
        mixer_insert_index: 1,
        volume: 0.92,
        pan: 0,
        effects: [
          {
            id: "fx-kick-comp",
            type: "compressor",
            enabled: true,
            wet: 1,
            params: { threshold: -14, ratio: 3.5, attack: 0.008, release: 0.14 },
          },
        ],
        sends: [],
        steps: Array.from({ length: 64 }, (_, i) => ({
          active: i % 16 === 0 || i % 16 === 10,
          velocity: 0.94,
          pitch_offset: 0,
        })),
        notes: [],
      },
      {
        role: "bass",
        name: "Glide 808",
        kind: "synth",
        color: "#a78bfa",
        instrument_json: { presetId: "glide-808", rootNote: 36 },
        mixer_insert_index: 5,
        volume: 0.94,
        pan: 0,
        effects: [
          {
            id: "fx-808-sat",
            type: "distortion",
            enabled: true,
            wet: 0.35,
            params: { distortion: 0.25 },
          },
          { id: "fx-808-lim", type: "limiter", enabled: true, wet: 1, params: { threshold: -1.5 } },
        ],
        sends: [],
        steps: [],
        notes: [{ pitch: 41, start: 0, duration: 2.5, velocity: 0.96 }],
      },
      {
        role: "chords",
        name: "Electric Rhodes",
        kind: "fm_synth",
        color: "#2dd4bf",
        instrument_json: { presetId: "electric-rhodes", rootNote: 60 },
        mixer_insert_index: 6,
        volume: 0.74,
        pan: -0.14,
        effects: [
          {
            id: "fx-keys-lp",
            type: "filter",
            enabled: true,
            wet: 1,
            params: { filterType: "lowpass", frequency: 1150, Q: 1.1 },
          },
        ],
        sends: [{ target_insert_index: 15, amount: 0.3, pre_fader: false }],
        steps: [],
        notes: [{ pitch: 53, start: 0, duration: 3.8, velocity: 0.72 }],
      },
      {
        role: "lead",
        name: "Solo Violin",
        kind: "synth",
        color: "#38bdf8",
        instrument_json: { presetId: "solo-violin", rootNote: 60 },
        mixer_insert_index: 7,
        volume: 0.86,
        pan: 0.05,
        effects: [],
        sends: [
          { target_insert_index: 15, amount: 0.42, pre_fader: false },
          { target_insert_index: 16, amount: 0.24, pre_fader: false },
        ],
        steps: [],
        notes: [{ pitch: 65, start: 0, duration: 1.5, velocity: 0.82 }],
      },
    ];

    const sections: AiArrangementSection[] = [
      {
        name: "Intro",
        section_kind: "intro",
        bar_start: 0,
        bars: 4,
        pattern_bars: 4,
        step_count: 64,
        length_beats: 16,
        swing: 0.14,
        variation: "filtered",
        active_roles: ["chords"],
        parts_data: [
          {
            part_index: 2,
            part_name: "Electric Rhodes",
            role: "chords",
            steps: [],
            notes: parts[2].notes,
          },
        ],
      },
      {
        name: "Verse 1",
        section_kind: "verse",
        bar_start: 4,
        bars: 8,
        pattern_bars: 4,
        step_count: 64,
        length_beats: 16,
        swing: 0.14,
        variation: "sparse",
        active_roles: ["drums", "bass", "chords"],
        parts_data: [
          {
            part_index: 0,
            part_name: "OVO Deep Kick",
            role: "drums",
            steps: parts[0].steps,
            notes: [],
          },
          { part_index: 1, part_name: "Glide 808", role: "bass", steps: [], notes: parts[1].notes },
          {
            part_index: 2,
            part_name: "Electric Rhodes",
            role: "chords",
            steps: [],
            notes: parts[2].notes,
          },
        ],
      },
      {
        name: "Hook / Violin Solo",
        section_kind: "chorus",
        bar_start: 12,
        bars: 8,
        pattern_bars: 4,
        step_count: 64,
        length_beats: 16,
        swing: 0.14,
        variation: "full",
        active_roles: ["drums", "bass", "chords", "lead"],
        parts_data: [
          {
            part_index: 0,
            part_name: "OVO Deep Kick",
            role: "drums",
            steps: parts[0].steps,
            notes: [],
          },
          { part_index: 1, part_name: "Glide 808", role: "bass", steps: [], notes: parts[1].notes },
          {
            part_index: 2,
            part_name: "Electric Rhodes",
            role: "chords",
            steps: [],
            notes: parts[2].notes,
          },
          {
            part_index: 3,
            part_name: "Solo Violin",
            role: "lead",
            steps: [],
            notes: parts[3].notes,
          },
        ],
      },
      {
        name: "Beat Switch",
        section_kind: "beat_switch",
        bar_start: 20,
        bars: 8,
        pattern_bars: 4,
        step_count: 64,
        length_beats: 16,
        swing: 0.2,
        variation: "beat_switch",
        active_roles: ["drums", "bass", "chords", "lead"],
        parts_data: [
          {
            part_index: 0,
            part_name: "OVO Deep Kick",
            role: "drums",
            steps: parts[0].steps,
            notes: [],
          },
          {
            part_index: 1,
            part_name: "Glide 808",
            role: "bass",
            steps: [],
            notes: [{ pitch: 48, start: 0, duration: 1.5, velocity: 0.95 }],
          },
        ],
      },
      {
        name: "Outro",
        section_kind: "outro",
        bar_start: 28,
        bars: 4,
        pattern_bars: 4,
        step_count: 64,
        length_beats: 16,
        swing: 0.14,
        variation: "fade",
        active_roles: ["chords"],
        parts_data: [
          {
            part_index: 2,
            part_name: "Electric Rhodes",
            role: "chords",
            steps: [],
            notes: parts[2].notes,
          },
        ],
      },
    ];

    const applied = await daw.applyGeneratedPartsToDaw({
      patternName: "AI OVO Late-Night (F minor)",
      stepCount: 64,
      lengthBeats: 16,
      swing: 0.14,
      parts,
      arrangementSections: sections,
      suggestedBpm: 78,
      suggestedKey: "F minor",
      applyTempoKey: true,
      placeOnPlaylist: true,
      chunked: false,
    });

    expect(applied).not.toBeNull();
    expect(applied?.patternIds).toHaveLength(5);
    expect(daw.patterns).toHaveLength(5);
    expect(daw.channels).toHaveLength(4);
    expect(timeline.project?.bpm).toBe(78);
    expect(timeline.project?.key).toBe("F minor");

    // Verify mixer FX & sends were populated properly
    const ins5 = daw.mixerInserts.find((m) => m.insert_index === 5);
    const ins6 = daw.mixerInserts.find((m) => m.insert_index === 6);
    const ins7 = daw.mixerInserts.find((m) => m.insert_index === 7);
    expect(ins5?.effects_json.map((e) => e.type)).toEqual(["distortion", "limiter"]);
    expect(ins6?.effects_json.map((e) => e.type)).toEqual(["filter"]);
    expect(ins7?.sends_json.map((s) => s.target_insert_index)).toEqual([15, 16]);

    // Verify sequential Playlist placement spanning 32 bars (128 beats)
    expect(daw.playlistLanes).toHaveLength(1);
    const items = daw.playlistLanes[0].items;
    expect(items).toHaveLength(5);
    expect(items.map((it) => it.name)).toEqual([
      "Intro",
      "Verse 1",
      "Hook / Violin Solo",
      "Beat Switch",
      "Outro",
    ]);
    expect(items[0].start_beat).toBe(0);
    expect(items[1].start_beat).toBe(16);
    expect(items[1].length_beats).toBe(32);
    expect(items[4].start_beat + items[4].length_beats).toBe(128);

    // Single Undo reverts all 5 patterns, 4 channels & playlist items
    daw.undoDaw();
    expect(daw.patterns).toHaveLength(0);
    expect(daw.channels).toHaveLength(0);
    expect(daw.playlistLanes).toHaveLength(0);
  });

  it("keeps Beat Maker UI genre, song length, and prompt options aligned with API schema", () => {
    expect(BEAT_GENRE_OPTIONS.map((g) => g.id)).toContain("boom_bap");
    expect(BEAT_GENRE_OPTIONS.length).toBeGreaterThanOrEqual(7);

    const values = BEAT_SONG_LENGTH_OPTIONS.map((opt) => opt.value);
    expect(values).toEqual(expect.arrayContaining([48, 32, 64, 4, 2]));
    for (const opt of BEAT_SONG_LENGTH_OPTIONS) {
      expect(opt.value).toBeGreaterThanOrEqual(1);
      expect(opt.value).toBeLessThanOrEqual(64);
      const motifBars = computeBeatMotifBars(opt.value);
      expect(motifBars).toBeGreaterThanOrEqual(1);
      expect(motifBars).toBeLessThanOrEqual(8);
    }
    expect(computeBeatMotifBars(2)).toBe(2);
    expect(computeBeatMotifBars(48)).toBe(4);
    expect(MAX_AI_PROMPT_CHARS).toBeGreaterThanOrEqual(1000);
  });
});
