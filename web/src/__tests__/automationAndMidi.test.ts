import { createPinia, setActivePinia } from "pinia";
import { describe, expect, it } from "vitest";

import type { AutomationClip, Channel, MixerInsert, PlaylistLane } from "../lib/api";
import {
  compileSongAutomationEvents,
  evaluateAutomationClip,
  interpolateSegmentValue,
  resolveAutomatedParamAtBeat,
  sliceAutomationSegmentsForLoop,
} from "../lib/audio/automationScheduler";
import { synthesizeEventsToStereoPcm } from "../lib/audio/offlineBounce";
import { parseMidiMessage } from "../lib/audio/webMidi";
import { useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";

function makeClip(overrides: Partial<AutomationClip> = {}): AutomationClip {
  return {
    id: "clip-1",
    project_id: "proj-1",
    name: "Insert 1 Volume",
    target_type: "mixer_insert",
    target_id: "1",
    param_path: "volume",
    min_val: 0,
    max_val: 1.5,
    color: "#38bdf8",
    points_json: [
      { beat: 0, value: 0, curve: "linear", tension: 0 },
      { beat: 4, value: 1.0, curve: "linear", tension: 0 },
    ],
    ...overrides,
  };
}

function makeLane(clipId: string, startBeat = 0, lengthBeats = 4, offsetBeats = 0): PlaylistLane {
  return {
    id: "lane-auto",
    project_id: "proj-1",
    name: "Automation 1",
    color: "#38bdf8",
    order: 0,
    muted: false,
    solo: false,
    height_px: 58,
    items: [
      {
        id: "item-auto-1",
        lane_id: "lane-auto",
        kind: "automation",
        name: "Insert 1 Volume",
        color: "#38bdf8",
        pattern_id: null,
        asset_id: null,
        automation_clip_id: clipId,
        storage_path: null,
        start_beat: startBeat,
        length_beats: lengthBeats,
        offset_beats: offsetBeats,
      },
    ],
  };
}

describe("automationScheduler", () => {
  it("interpolates linear, smooth (with tension), and hold curves accurately", () => {
    expect(interpolateSegmentValue(0, 1, 0.5, "linear", 0)).toBeCloseTo(0.5, 5);
    expect(interpolateSegmentValue(0, 1, 0.25, "hold", 0)).toBe(0);
    expect(interpolateSegmentValue(0, 1, 1.0, "hold", 0)).toBe(1);

    const smoothZero = interpolateSegmentValue(0, 1, 0.5, "smooth", 0);
    expect(smoothZero).toBeCloseTo(0.5, 5);

    const smoothEarly = interpolateSegmentValue(0, 1, 0.25, "smooth", 0);
    // Smoothstep at 0.25 = 3*(0.0625) - 2*(0.015625) = 0.15625 < 0.25
    expect(smoothEarly).toBeCloseTo(0.15625, 5);

    // Positive tension bends curve below linear at midpoint; negative bends above
    const positiveTension = interpolateSegmentValue(0, 1, 0.5, "smooth", 0.5);
    const negativeTension = interpolateSegmentValue(0, 1, 0.5, "smooth", -0.5);
    expect(positiveTension).toBeLessThan(0.5);
    expect(negativeTension).toBeGreaterThan(0.5);
  });

  it("evaluates automation clip with bounds clamping and holds before/after endpoints", () => {
    const clip = makeClip({
      min_val: 0,
      max_val: 1,
      points_json: [
        { beat: 1, value: 0.2, curve: "linear", tension: 0 },
        { beat: 3, value: 1.5, curve: "linear", tension: 0 },
      ],
    });
    expect(evaluateAutomationClip(clip, 0)).toBeCloseTo(0.2, 5);
    expect(evaluateAutomationClip(clip, 2)).toBeCloseTo(0.6, 5);
    expect(evaluateAutomationClip(clip, 5)).toBeCloseTo(1.0, 5);
  });

  it("slices automation segments cleanly across loop boundaries", () => {
    const clip = makeClip({
      points_json: [
        { beat: 0, value: 0, curve: "linear", tension: 0 },
        { beat: 8, value: 1.0, curve: "linear", tension: 0 },
      ],
    });
    const lane = makeLane(clip.id, 0, 8, 0);
    const segments = sliceAutomationSegmentsForLoop(clip, lane.items[0], 2, 6);
    expect(segments).toHaveLength(1);
    expect(segments[0].startBeat).toBeCloseTo(2, 5);
    expect(segments[0].endBeat).toBeCloseTo(6, 5);
    expect(segments[0].startValue).toBeCloseTo(0.25, 5);
    expect(segments[0].endValue).toBeCloseTo(0.75, 5);
  });

  it("compiles song automation events respecting muted/soloed lanes", () => {
    const clip = makeClip();
    const mutedLane = makeLane(clip.id, 0, 4, 0);
    mutedLane.muted = true;
    expect(compileSongAutomationEvents([mutedLane], [clip], 0, 4)).toEqual([]);

    const activeLane = makeLane(clip.id, 0, 4, 0);
    const events = compileSongAutomationEvents([activeLane], [clip], 0, 4);
    expect(events.length).toBeGreaterThanOrEqual(1);
    expect(events[0].beat).toBe(0);
    expect(events[0].value).toBeCloseTo(0, 5);
    expect(events[0].rampToBeat).toBe(4);
    expect(events[0].rampToValue).toBeCloseTo(1.0, 5);
  });

  it("changes offline PCM bounce amplitude when volume automation sweeps from 0 to 1.2", () => {
    const clip = makeClip({
      target_type: "mixer_insert",
      target_id: "1",
      param_path: "volume",
      points_json: [
        { beat: 0, value: 0, curve: "linear", tension: 0 },
        { beat: 4, value: 1.2, curve: "linear", tension: 0 },
      ],
    });
    const lane = makeLane(clip.id, 0, 4, 0);
    const channels: Channel[] = [
      {
        id: "ch-1",
        project_id: "proj-1",
        name: "Lead",
        kind: "synth",
        asset_id: null,
        instrument_json: { preset: "supersaw" },
        mixer_insert_index: 1,
        volume: 1.0,
        pan: 0,
        muted: false,
        solo: false,
        color: "#38bdf8",
        order: 0,
      },
    ];
    const inserts: MixerInsert[] = [
      {
        id: "ins-0",
        project_id: "proj-1",
        insert_index: 0,
        name: "Master",
        color: "#f59e0b",
        volume: 1,
        pan: 0,
        stereo_width: 1,
        muted: false,
        solo: false,
        effects_json: [],
        sends_json: [],
      },
      {
        id: "ins-1",
        project_id: "proj-1",
        insert_index: 1,
        name: "Insert 1",
        color: "#38bdf8",
        volume: 1,
        pan: 0,
        stereo_width: 1,
        muted: false,
        solo: false,
        effects_json: [],
        sends_json: [],
      },
    ];

    expect(
      resolveAutomatedParamAtBeat([lane], [clip], "mixer_insert", "1", "volume", 0.25),
    ).toBeCloseTo(0.075, 4);
    expect(
      resolveAutomatedParamAtBeat([lane], [clip], "mixer_insert", "1", "volume", 3.5),
    ).toBeCloseTo(1.05, 4);

    const events = [
      { beat: 0.1, durationBeats: 0.5, pitch: 60, velocity: 0.9, channelId: "ch-1", stepIndex: 0 },
      { beat: 3.0, durationBeats: 0.5, pitch: 60, velocity: 0.9, channelId: "ch-1", stepIndex: 12 },
    ];
    const { left } = synthesizeEventsToStereoPcm(
      events,
      channels,
      inserts,
      120,
      2.2,
      8000,
      [lane],
      [clip],
    );

    const peakInRange = (startSec: number, endSec: number): number => {
      const a = Math.floor(startSec * 8000);
      const b = Math.min(left.length, Math.floor(endSec * 8000));
      let peak = 0;
      for (let i = a; i < b; i += 1) peak = Math.max(peak, Math.abs(left[i]));
      return peak;
    };
    const earlyPeak = peakInRange(0.05, 0.3);
    const latePeak = peakInRange(1.5, 1.75);
    expect(latePeak).toBeGreaterThan(earlyPeak * 4);
  });
});

describe("webMidi parser", () => {
  it("parses Note On, velocity-0 Note Off, explicit Note Off, and CC messages", () => {
    const r1 = parseMidiMessage(new Uint8Array([0x90, 60, 127]), null);
    expect(r1.event).toEqual({
      type: "noteon",
      channel: 0,
      note: 60,
      velocity: 1,
      rawVelocity: 127,
    });
    expect(r1.nextRunningStatus).toBe(0x90);

    // Velocity 0 on 0x9n is MIDI spec Note Off
    const r2 = parseMidiMessage(new Uint8Array([0x90, 60, 0]), r1.nextRunningStatus);
    expect(r2.event).toEqual({
      type: "noteoff",
      channel: 0,
      note: 60,
      velocity: 0,
    });

    // Explicit Note Off on channel 2 (0x82)
    const r3 = parseMidiMessage(new Uint8Array([0x82, 64, 64]), r2.nextRunningStatus);
    expect(r3.event).toEqual({
      type: "noteoff",
      channel: 2,
      note: 64,
      velocity: 64 / 127,
    });

    // Control Change (Mod Wheel CC1 on channel 1)
    const r4 = parseMidiMessage(new Uint8Array([0xb1, 1, 64]), r3.nextRunningStatus);
    expect(r4.event).toEqual({
      type: "cc",
      channel: 1,
      controller: 1,
      value: 64 / 127,
      rawValue: 64,
    });
  });

  it("handles MIDI running status and ignores system realtime bytes without resetting status", () => {
    const r1 = parseMidiMessage(new Uint8Array([0x90, 60, 100]), null);
    expect(r1.event?.type).toBe("noteon");
    expect(r1.nextRunningStatus).toBe(0x90);

    // System realtime clock (0xF8) must not disturb running status
    const rt = parseMidiMessage(new Uint8Array([0xf8]), r1.nextRunningStatus);
    expect(rt.event).toBeNull();
    expect(rt.nextRunningStatus).toBe(0x90);

    // Subsequent 2-byte message reuses running status 0x90
    const r2 = parseMidiMessage(new Uint8Array([64, 80]), rt.nextRunningStatus);
    expect(r2.event).toEqual({
      type: "noteon",
      channel: 0,
      note: 64,
      velocity: 80 / 127,
      rawVelocity: 80,
    });
  });
});

describe("daw store automation & MIDI overdub actions", () => {
  it("creates automation clips on the playlist, edits points with undo/redo, and records MIDI overdub notes", () => {
    setActivePinia(createPinia());
    const timeline = useTimelineStore();
    const daw = useDawStore();
    timeline.project = {
      id: "proj-1",
      owner_id: "user-1",
      title: "Automation Test",
      bpm: 120,
      time_signature: "4/4",
      key: "C major",
      swing: 0,
      playback_mode: "song",
      workspace_json: null,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    daw.projectId = "proj-1";
    const ch = daw.addChannel("synth");
    daw.patterns = [
      {
        id: "pat-1",
        project_id: "proj-1",
        name: "Pattern 1",
        length_beats: 4,
        step_count: 16,
        swing: 0,
        color: "#6366f1",
        order: 0,
        channel_data: {},
      },
    ];
    daw.activePatternId = "pat-1";
    daw.selectedChannelId = ch?.id ?? null;

    // Create automation clip from a target
    const clip = daw.createAutomationClipForTarget({
      name: "Insert 1 Volume",
      targetType: "mixer_insert",
      targetId: "1",
      paramPath: "volume",
      minVal: 0,
      maxVal: 1.5,
      initialValue: 1.0,
    });
    expect(clip).not.toBeNull();
    expect(daw.automationClips).toHaveLength(1);
    expect(
      daw.playlistLanes.some((l) => l.items.some((i) => i.automation_clip_id === clip!.id)),
    ).toBe(true);

    // Edit points and verify undo/redo
    daw.setAutomationClipPoints(clip!.id, [
      { beat: 0, value: 0, curve: "linear", tension: 0 },
      { beat: 4, value: 1.2, curve: "smooth", tension: 0.2 },
      { beat: 8, value: 0.3, curve: "hold", tension: 0 },
    ]);
    expect(daw.getAutomationClip(clip!.id)?.points_json).toHaveLength(3);

    daw.undoDaw();
    expect(daw.getAutomationClip(clip!.id)?.points_json).toHaveLength(2);
    daw.redoDaw();
    expect(daw.getAutomationClip(clip!.id)?.points_json).toHaveLength(3);

    // Record a MIDI overdub note into active pattern
    daw.recordMidiNoteOverdub(67, 0.85);
    const notes = daw.getNotesForChannel(ch!.id);
    expect(notes).toHaveLength(1);
    expect(notes[0].pitch).toBe(67);
  });
});
