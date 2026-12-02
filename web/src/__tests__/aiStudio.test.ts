import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AiGeneratedPart } from "../lib/api";
import { useDawStore } from "../stores/daw";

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

  it("applies Beat Maker / Context Fill parts into editable channels, mixer inserts, pattern & playlist with undo/redo", () => {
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

    const applied = daw.applyGeneratedPartsToDaw({
      patternName: "Trap Beat",
      stepCount: 16,
      lengthBeats: 4,
      swing: 0.08,
      parts,
      targetMode: "new_pattern",
      placeOnPlaylist: true,
      barStart: 0,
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
});
