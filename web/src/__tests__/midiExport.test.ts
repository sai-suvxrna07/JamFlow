import { describe, expect, it } from "vitest";

import type { Track } from "../lib/api";
import { exportTracksToMidiBytes, parseMidiBytes } from "../lib/midiExport";

describe("MIDI export", () => {
  it("produces a valid Standard MIDI File (SMF Type 1) that roundtrips notes and tempo", () => {
    const tracks: Track[] = [
      {
        id: "t1",
        project_id: "p1",
        kind: "midi",
        name: "Lead Melody",
        gain: 1,
        muted: false,
        solo: false,
        order: 0,
        clips: [
          {
            id: "c1",
            track_id: "t1",
            name: "Intro",
            start_beat: 0,
            length_beats: 4,
            midi_json: [
              { pitch: 60, start: 0, duration: 1, velocity: 0.85 },
              { pitch: 64, start: 1, duration: 1, velocity: 0.8 },
              { pitch: 67, start: 2, duration: 2, velocity: 0.9 },
            ],
            storage_path: null,
          },
        ],
      },
      {
        id: "t2",
        project_id: "p1",
        kind: "midi",
        name: "Bass",
        gain: 1,
        muted: false,
        solo: false,
        order: 1,
        clips: [
          {
            id: "c2",
            track_id: "t2",
            name: "Bassline",
            start_beat: 4,
            length_beats: 4,
            midi_json: [{ pitch: 48, start: 0, duration: 2, velocity: 0.95 }],
            storage_path: null,
          },
        ],
      },
      {
        id: "t3",
        project_id: "p1",
        kind: "audio",
        name: "Drums Audio",
        gain: 1,
        muted: false,
        solo: false,
        order: 2,
        clips: [
          {
            id: "c3",
            track_id: "t3",
            name: "Loop",
            start_beat: 0,
            length_beats: 8,
            midi_json: null,
            storage_path: "uploads/drums.wav",
          },
        ],
      },
    ];

    const bytes = exportTracksToMidiBytes("DAW Export Test", 120, "4/4", tracks);

    // SMF header magic bytes: "MThd"
    expect(Array.from(bytes.slice(0, 4))).toEqual([0x4d, 0x54, 0x68, 0x64]);

    const parsed = parseMidiBytes(bytes);
    expect(Math.round(parsed.header.tempos[0]?.bpm ?? 0)).toBe(120);
    expect(parsed.header.timeSignatures[0]?.timeSignature).toEqual([4, 4]);
    expect(parsed.tracks).toHaveLength(2);
    expect(parsed.tracks[0]?.name).toBe("Lead Melody");
    expect(parsed.tracks[0]?.notes.map((n) => n.midi)).toEqual([60, 64, 67]);
    expect(parsed.tracks[1]?.name).toBe("Bass");
    expect(parsed.tracks[1]?.notes).toHaveLength(1);
    expect(parsed.tracks[1]?.notes[0]?.midi).toBe(48);
    // Beat 4 at 120 BPM = 2.0 seconds.
    expect(parsed.tracks[1]?.notes[0]?.time).toBeCloseTo(2.0, 2);
  });
});
