import { describe, expect, it } from "vitest";

import type { Channel, MixerInsert } from "../lib/api";
import {
  expandHalfTimeEvents,
  readChannelDarkTone,
  readMasterDarkTone,
  sweepPoints,
} from "../lib/audio/darkTone";

function channel(partial: Partial<Channel> & Pick<Channel, "id" | "kind">): Channel {
  return {
    project_id: "p",
    name: "Lead",
    color: "#fff",
    instrument_json: {},
    asset_id: null,
    volume: 0.8,
    pan: 0,
    muted: false,
    solo: false,
    mixer_insert_index: 5,
    order: 0,
    ...partial,
  };
}

describe("Dark tone helpers", () => {
  it("reads master darktone settings from the master insert", () => {
    const inserts = [
      {
        insert_index: 0,
        effects_json: [
          {
            id: "fx-darktone-master",
            type: "darktone",
            enabled: true,
            wet: 0.28,
            params: { cutoffHz: 640, lfoEnabled: 1, reverbDampHz: 1400, sweepPreset: "breathing" },
          },
        ],
      },
    ] as unknown as MixerInsert[];
    const dark = readMasterDarkTone(inserts);
    expect(dark.enabled).toBe(true);
    expect(dark.cutoffHz).toBe(640);
    expect(dark.lfoEnabled).toBe(true);
    expect(dark.reverbDampHz).toBe(1400);
    expect(dark.sweepPreset).toBe("breathing");
  });

  it("stretches melody notes to half time and drops them an octave", () => {
    const lead = channel({
      id: "lead",
      kind: "synth",
      instrument_json: { darkTone: { halfTimeMix: 1 } },
    });
    const events = expandHalfTimeEvents(
      [
        {
          channelId: "lead",
          beat: 1,
          durationBeats: 0.5,
          pitch: 69,
          velocity: 0.8,
          stepIndex: null,
        },
      ],
      [lead],
      4,
    );
    expect(events).toHaveLength(2);
    expect(events[1]).toMatchObject({ beat: 2, durationBeats: 1, pitch: 57 });
  });

  it("builds underwater and breathing cutoff curves inside the dark range", () => {
    const drop = sweepPoints("underwater-drop", 8);
    expect(drop[0]?.value).toBeLessThan(800);
    expect(drop[drop.length - 1]?.value).toBeGreaterThan(3000);
    const breath = sweepPoints("breathing", 8);
    expect(breath.length).toBeGreaterThan(4);
    expect(readChannelDarkTone(channel({ id: "k", kind: "synth" })).subMix).toBe(0);
  });
});
