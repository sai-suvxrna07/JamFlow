import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import type { Channel, MidiNote, Pattern, PlaylistLane } from "../lib/api";
import {
  duplicateNotes,
  getScalePitchClasses,
  hitTestNote,
  isPitchInScale,
  quantizeNotes,
  selectNotesInRect,
  transposeNotes,
} from "../lib/audio/pianoRollUtils";
import { compileSongSchedule, createEmptySteps } from "../lib/audio/scheduler";
import { exportSongToMidiBytes, parseMidiBytes } from "../lib/midiExport";
import { useDawStore } from "../stores/daw";

describe("Piano Roll utilities", () => {
  it("computes scale pitch classes for major, minor, and modal keys", () => {
    const cMaj = getScalePitchClasses("C major");
    expect(isPitchInScale(60, cMaj)).toBe(true); // C4
    expect(isPitchInScale(61, cMaj)).toBe(false); // C#4
    expect(isPitchInScale(64, cMaj)).toBe(true); // E4

    const fSharpMin = getScalePitchClasses("F# minor");
    expect(isPitchInScale(66, fSharpMin)).toBe(true); // F#4
    expect(isPitchInScale(69, fSharpMin)).toBe(true); // A4
    expect(isPitchInScale(70, fSharpMin)).toBe(false); // A#4
  });

  it("hit-tests note body and right-edge resize handles", () => {
    const notes: MidiNote[] = [{ pitch: 60, start: 1, duration: 1, velocity: 0.9 }];
    const pxPerBeat = 100;
    const rowHeight = 16;
    const yC4 = (119 - 60) * rowHeight + 4;

    const bodyHit = hitTestNote(notes, 120, yC4, pxPerBeat, rowHeight);
    expect(bodyHit).toEqual({ index: 0, region: "body" });

    const edgeHit = hitTestNote(notes, 198, yC4, pxPerBeat, rowHeight);
    expect(edgeHit).toEqual({ index: 0, region: "resize-right" });

    expect(hitTestNote(notes, 50, yC4, pxPerBeat, rowHeight)).toBeNull();
  });

  it("quantizes, transposes, selects in marquee rect, and duplicates notes", () => {
    const raw: MidiNote[] = [
      { pitch: 60, start: 0.13, duration: 0.42, velocity: 0.8 },
      { pitch: 64, start: 1.04, duration: 0.5, velocity: 0.85 },
    ];
    const q = quantizeNotes(raw, 0.25);
    expect(q[0]!.start).toBe(0.25);
    expect(q[0]!.duration).toBe(0.5);
    expect(q[1]!.start).toBe(1);

    const transposed = transposeNotes(q, 12, new Set([0]));
    expect(transposed[0]!.pitch).toBe(72);
    expect(transposed[1]!.pitch).toBe(64);

    const hits = selectNotesInRect(
      q,
      { x1: 0, y1: (119 - 65) * 16, x2: 160, y2: (119 - 59) * 16 },
      100,
      16,
    );
    expect(hits).toEqual([0, 1]);

    const dup = duplicateNotes(q, new Set([0]));
    expect(dup.notes.length).toBe(3);
    expect(dup.addedIndices).toEqual([2]);
    expect(dup.notes[2]!.start).toBeCloseTo(0.75, 4);
  });
});

describe("SONG scheduler & MIDI export roundtrip", () => {
  const chSynth: Channel = {
    id: "ch-synth",
    project_id: "proj-1",
    name: "Lead Synth",
    kind: "synth",
    color: "#38bdf8",
    instrument_json: { waveform: "sawtooth", rootNote: 60 },
    asset_id: null,
    volume: 0.8,
    pan: 0,
    muted: false,
    solo: false,
    mixer_insert_index: 1,
    order: 0,
  };

  const pat1: Pattern = {
    id: "pat-1",
    project_id: "proj-1",
    name: "Pattern 1",
    color: "#2dd4bf",
    length_beats: 4,
    step_count: 16,
    swing: 0,
    order: 0,
    channel_data: {
      "ch-synth": {
        steps: createEmptySteps(16),
        notes: [
          { pitch: 60, start: 0, duration: 1, velocity: 0.9 },
          { pitch: 67, start: 2, duration: 1, velocity: 0.85 },
        ],
      },
    },
  };

  it("tiles repeated pattern instances, slices by offset_beats, and respects lane mute/solo", () => {
    const lanes: PlaylistLane[] = [
      {
        id: "lane-1",
        project_id: "proj-1",
        name: "Lead",
        color: "#2dd4bf",
        muted: false,
        solo: false,
        height_px: 56,
        order: 0,
        items: [
          {
            id: "it-1",
            lane_id: "lane-1",
            kind: "pattern",
            name: "Pattern 1",
            color: "#2dd4bf",
            start_beat: 0,
            length_beats: 8, // 2 cycles of 4-beat pattern -> 4 notes
            offset_beats: 0,
            pattern_id: "pat-1",
            asset_id: null,
            automation_clip_id: null,
            storage_path: null,
          },
          {
            id: "it-2",
            lane_id: "lane-1",
            kind: "pattern",
            name: "Pattern 1 (slice)",
            color: "#2dd4bf",
            start_beat: 8,
            length_beats: 2,
            offset_beats: 2, // starts at beat 2 of pattern -> picks pitch 67 at beat 8
            pattern_id: "pat-1",
            asset_id: null,
            automation_clip_id: null,
            storage_path: null,
          },
        ],
      },
      {
        id: "lane-muted",
        project_id: "proj-1",
        name: "Muted",
        color: "#f97316",
        muted: true,
        solo: false,
        height_px: 56,
        order: 1,
        items: [
          {
            id: "it-muted",
            lane_id: "lane-muted",
            kind: "pattern",
            name: "Ignored",
            color: "#f97316",
            start_beat: 0,
            length_beats: 4,
            offset_beats: 0,
            pattern_id: "pat-1",
            asset_id: null,
            automation_clip_id: null,
            storage_path: null,
          },
        ],
      },
    ];

    const sched = compileSongSchedule(lanes, [pat1], [chSynth], 0);
    expect(sched.notes.map((n) => [n.beat, n.pitch])).toEqual([
      [0, 60],
      [2, 67],
      [4, 60],
      [6, 67],
      [8, 67],
    ]);
    expect(sched.totalBeats).toBe(12);

    // Export SONG arrangement to .mid and parse back via @tonejs/midi
    const midiBytes = exportSongToMidiBytes("Song Test", 120, "4/4", lanes, [pat1], [chSynth], 0);
    const parsed = parseMidiBytes(midiBytes);
    expect(parsed.tracks.length).toBe(1);
    expect(parsed.tracks[0]!.notes.length).toBe(5);
    // At 120 BPM, 1 beat = 0.5s -> beat 8 = 4.0s
    expect(parsed.tracks[0]!.notes[4]!.midi).toBe(67);
    expect(parsed.tracks[0]!.notes[4]!.time).toBeCloseTo(4.0, 2);
  });
});

describe("DAW store Playlist Make Unique workflow", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("forks a second pattern instance cleanly without mutating sibling instances", () => {
    const daw = useDawStore();
    daw.projectId = "proj-test";
    const ch = daw.addChannel("synth", { name: "Lead" });
    expect(ch).not.toBeNull();
    const pat1 = daw.createPattern("Hook");
    expect(pat1).not.toBeNull();
    daw.setChannelNotes(ch!.id, [{ pitch: 60, start: 0, duration: 1, velocity: 0.9 }]);

    const lane = daw.addPlaylistLane("Track 1");
    expect(lane).not.toBeNull();

    const instA = daw.placePatternOnLane(lane!.id, pat1!.id, 0);
    const instB = daw.placePatternOnLane(lane!.id, pat1!.id, 4);
    expect(instA?.pattern_id).toBe(pat1!.id);
    expect(instB?.pattern_id).toBe(pat1!.id);

    const forked = daw.makePlaylistItemUnique(instB!.id);
    expect(forked).not.toBeNull();
    expect(forked!.id).not.toBe(pat1!.id);
    expect(instA!.pattern_id).toBe(pat1!.id);
    expect(instB!.pattern_id).toBe(forked!.id);

    // Mutate forked pattern -> original Pattern 1 stays untouched
    daw.selectPattern(forked!.id);
    daw.transposeChannelNotes(ch!.id, 7);
    expect(daw.getNotesForChannel(ch!.id, forked!.id)[0]!.pitch).toBe(67);
    expect(daw.getNotesForChannel(ch!.id, pat1!.id)[0]!.pitch).toBe(60);
  });
});
