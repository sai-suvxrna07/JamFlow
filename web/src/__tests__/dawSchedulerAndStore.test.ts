import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import type { Channel, Pattern } from "../lib/api";
import {
  buildStepFill,
  compilePatternSchedule,
  computeStepBeat,
  createEmptySteps,
  resizeSteps,
  stepCountToBeats,
} from "../lib/audio/scheduler";
import { BUILTIN_STARTER_SAMPLES, useDawStore } from "../stores/daw";

describe("DAW pure-TS pattern scheduler", () => {
  it("computes straight and swung 16th-note step timing accurately", () => {
    // Straight (swing = 0)
    expect(computeStepBeat(0, 0)).toBe(0);
    expect(computeStepBeat(1, 0)).toBe(0.25);
    expect(computeStepBeat(2, 0)).toBe(0.5);
    expect(computeStepBeat(3, 0)).toBe(0.75);

    // 50% swing shifts odd steps by +0.5 * 0.5 * 0.25 = +0.0625 beats; even steps stay locked
    expect(computeStepBeat(0, 0.5)).toBe(0);
    expect(computeStepBeat(1, 0.5)).toBe(0.3125);
    expect(computeStepBeat(2, 0.5)).toBe(0.5);
    expect(computeStepBeat(3, 0.5)).toBe(0.8125);

    // Full swing (1.0) shifts odd steps by +0.125 beats
    expect(computeStepBeat(1, 1.0)).toBe(0.375);
  });

  it("compiles step and note events while honoring mute, solo, pitch_offset, and swing", () => {
    const channels: Channel[] = [
      {
        id: "ch-kick",
        project_id: "p1",
        name: "Kick",
        kind: "sampler",
        color: "#f97316",
        instrument_json: { rootNote: 60 },
        asset_id: null,
        volume: 0.9,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 1,
        order: 0,
      },
      {
        id: "ch-hat",
        project_id: "p1",
        name: "Hat",
        kind: "sampler",
        color: "#facc15",
        instrument_json: { rootNote: 60 },
        asset_id: null,
        volume: 0.7,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 2,
        order: 1,
      },
    ];

    const kickSteps = createEmptySteps(16);
    kickSteps[0] = { active: true, velocity: 0.95, pitch_offset: 0 };
    kickSteps[4] = { active: true, velocity: 0.9, pitch_offset: 2 };

    const hatSteps = createEmptySteps(16);
    hatSteps[1] = { active: true, velocity: 0.65, pitch_offset: -3 };

    const pattern: Pattern = {
      id: "pat-1",
      project_id: "p1",
      name: "Pattern 1",
      color: "#2dd4bf",
      length_beats: 4,
      step_count: 16,
      swing: 0.5,
      order: 0,
      channel_data: {
        "ch-kick": { steps: kickSteps, notes: [] },
        "ch-hat": { steps: hatSteps, notes: [] },
      },
    };

    const events = compilePatternSchedule(pattern, channels);
    expect(events).toHaveLength(3);
    expect(events[0]).toMatchObject({ channelId: "ch-kick", beat: 0, pitch: 60, velocity: 0.95 });
    expect(events[1]).toMatchObject({
      channelId: "ch-hat",
      beat: 0.3125,
      pitch: 57,
      velocity: 0.65,
    });
    expect(events[2]).toMatchObject({ channelId: "ch-kick", beat: 1, pitch: 62, velocity: 0.9 });

    // Soloing Hat mutes Kick
    channels[1]!.solo = true;
    const soloEvents = compilePatternSchedule(pattern, channels);
    expect(soloEvents).toHaveLength(1);
    expect(soloEvents[0]!.channelId).toBe("ch-hat");

    // Muting soloed Hat produces silence
    channels[1]!.muted = true;
    expect(compilePatternSchedule(pattern, channels)).toHaveLength(0);
  });

  it("supports quick step fill and resizing across 16/32/64 steps", () => {
    const fourOnFloor = buildStepFill(16, 4);
    expect(fourOnFloor.filter((s) => s.active)).toHaveLength(4);
    expect(fourOnFloor[0]!.active).toBe(true);
    expect(fourOnFloor[4]!.active).toBe(true);
    expect(fourOnFloor[1]!.active).toBe(false);

    const expanded = resizeSteps(fourOnFloor, 32);
    expect(expanded).toHaveLength(32);
    expect(expanded[4]!.active).toBe(true);
    expect(expanded[20]!.active).toBe(false);
    expect(stepCountToBeats(64)).toBe(16);
  });
});

describe("useDawStore mutations, samples, and undo/redo", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("creates channels, toggles steps, duplicates patterns, swaps samples, and undoes cleanly", () => {
    const daw = useDawStore();
    daw.projectId = "proj-test";

    const kick = daw.addChannel("sampler", {
      name: "Kick Punch",
      instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
    });
    expect(kick).not.toBeNull();
    const pat1 = daw.createPattern("Groove A");
    expect(pat1).not.toBeNull();
    expect(daw.patterns).toHaveLength(1);

    // Toggle 4-on-the-floor steps
    daw.fillChannelSteps(kick!.id, 4);
    expect(daw.getStepsForChannel(kick!.id).filter((s) => s.active)).toHaveLength(4);

    // Velocity & pitch graph edits
    daw.setStepVelocity(kick!.id, 0, 0.55);
    daw.setStepPitchOffset(kick!.id, 0, 5);
    expect(daw.getStepsForChannel(kick!.id)[0]).toMatchObject({
      active: true,
      velocity: 0.55,
      pitch_offset: 5,
    });

    // Duplicate pattern preserves step grid independently
    const patCopy = daw.duplicatePattern(pat1!.id);
    expect(patCopy).not.toBeNull();
    expect(daw.patterns).toHaveLength(2);
    expect(daw.activePattern?.id).toBe(patCopy!.id);
    expect(daw.getStepsForChannel(kick!.id).filter((s) => s.active)).toHaveLength(4);

    // Drop starter sample onto rack adds a new sampler channel
    const bass808 = BUILTIN_STARTER_SAMPLES.find((s) => s.id === "bass-808-c2")!;
    const added = daw.applyStarterSample(bass808);
    expect(added?.name).toBe("Sub 808 (C2)");
    expect(daw.channels).toHaveLength(2);

    // Drop starter sample onto existing channel swaps its sound in place
    const openHat = BUILTIN_STARTER_SAMPLES.find((s) => s.id === "hat-open")!;
    daw.applyStarterSample(openHat, added!.id);
    expect(daw.channels).toHaveLength(2);
    expect(daw.channels[1]!.name).toBe("Open Hat");
    expect(daw.channels[1]!.instrument_json.sampleUrl).toBe("/samples/hat-open.wav");

    // Undo reverts sample swap, Redo restores it
    expect(daw.undoDaw()).toBe(true);
    expect(daw.channels[1]!.name).toBe("Sub 808 (C2)");
    expect(daw.redoDaw()).toBe(true);
    expect(daw.channels[1]!.name).toBe("Open Hat");
  });
});
