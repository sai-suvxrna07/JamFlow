import { describe, expect, it } from "vitest";

import type { Track } from "../lib/api";
import {
  beatsToSeconds,
  buildTimelineSchedule,
  effectiveTrackGain,
  isTrackAudible,
} from "../lib/audioEngine";

describe("Timeline audio/MIDI sync over 60 seconds", () => {
  it("keeps 2 MIDI tracks + 1 audio track sample-aligned across 60s at 120 BPM", () => {
    const bpm = 120; // 2 beats/sec => 120 beats = 60.0 seconds.
    const midi1Notes = Array.from({ length: 120 }, (_, beat) => ({
      pitch: 60 + (beat % 12),
      start: beat,
      duration: 0.5,
      velocity: 0.8,
    }));
    const midi2Notes = Array.from({ length: 60 }, (_, i) => ({
      pitch: 48,
      start: i * 2,
      duration: 1.0,
      velocity: 0.9,
    }));

    const tracks: Track[] = [
      {
        id: "midi-1",
        project_id: "p1",
        kind: "midi",
        name: "Lead",
        gain: 1.0,
        muted: false,
        solo: false,
        order: 0,
        clips: [
          {
            id: "clip-m1",
            track_id: "midi-1",
            name: "Lead 60s",
            start_beat: 0,
            length_beats: 120,
            midi_json: midi1Notes,
            storage_path: null,
          },
        ],
      },
      {
        id: "midi-2",
        project_id: "p1",
        kind: "midi",
        name: "Bass",
        gain: 0.85,
        muted: false,
        solo: false,
        order: 1,
        clips: [
          {
            id: "clip-m2",
            track_id: "midi-2",
            name: "Bass 60s",
            start_beat: 0,
            length_beats: 120,
            midi_json: midi2Notes,
            storage_path: null,
          },
        ],
      },
      {
        id: "audio-1",
        project_id: "p1",
        kind: "audio",
        name: "Backing Drums",
        gain: 0.9,
        muted: false,
        solo: false,
        order: 2,
        clips: [
          {
            id: "clip-a1",
            track_id: "audio-1",
            name: "Drums 60s",
            start_beat: 0,
            length_beats: 120,
            midi_json: null,
            storage_path: "https://example.com/drums-60s.wav",
          },
        ],
      },
    ];

    const schedule = buildTimelineSchedule(tracks, bpm);
    expect(schedule.totalDurationSeconds).toBeCloseTo(60.0, 6);
    expect(schedule.midiEvents).toHaveLength(180);
    expect(schedule.audioEvents).toHaveLength(1);
    expect(schedule.audioEvents[0]?.startSeconds).toBe(0);
    expect(schedule.audioEvents[0]?.durationSeconds).toBeCloseTo(60.0, 6);

    // Check final beat alignment at t = 59.5s (beat 119) -> zero clock drift.
    const lastMidi1 = schedule.midiEvents.filter((e) => e.trackId === "midi-1").at(-1);
    const lastMidi2 = schedule.midiEvents.filter((e) => e.trackId === "midi-2").at(-1);
    expect(lastMidi1?.timeSeconds).toBeCloseTo(beatsToSeconds(119, bpm), 9);
    expect(lastMidi2?.timeSeconds).toBeCloseTo(beatsToSeconds(118, bpm), 9);
  });

  it("enforces mute, solo, and gain rules consistently", () => {
    const base: Track[] = [
      {
        id: "1",
        project_id: "p1",
        kind: "midi",
        name: "A",
        gain: 1.2,
        muted: false,
        solo: true,
        order: 0,
        clips: [],
      },
      {
        id: "2",
        project_id: "p1",
        kind: "midi",
        name: "B",
        gain: 1.0,
        muted: false,
        solo: false,
        order: 1,
        clips: [],
      },
      {
        id: "3",
        project_id: "p1",
        kind: "audio",
        name: "C",
        gain: 0.8,
        muted: true,
        solo: true,
        order: 2,
        clips: [],
      },
    ];

    expect(isTrackAudible(base[0]!, base)).toBe(true);
    expect(effectiveTrackGain(base[0]!, base)).toBeCloseTo(1.2);
    // Track B is silenced because Track A is soloed.
    expect(isTrackAudible(base[1]!, base)).toBe(false);
    expect(effectiveTrackGain(base[1]!, base)).toBe(0);
    // Track C is muted even though solo is on -> mute wins.
    expect(isTrackAudible(base[2]!, base)).toBe(false);
    expect(effectiveTrackGain(base[2]!, base)).toBe(0);
  });
});
