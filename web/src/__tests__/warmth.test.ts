import { describe, expect, it } from "vitest";

import { createDefaultEffectSlot, FX_CATALOG } from "../lib/audio/mixerGraph";
import {
  DELAY_RETURN_LPF_HZ,
  fallbackSynthCutoffHz,
  MASTER_LOWPASS_HZ,
  MASTER_PRESENCE_CUT_DB,
  MASTER_PRESENCE_HZ,
  MASTER_SHELF_CUT_DB,
  MASTER_SHELF_HZ,
  REVERB_RETURN_LPF_HZ,
  TRACK_SHELF_CUT_DB,
} from "../lib/audio/warmth";
import { createDefaultMixerInserts } from "../stores/daw";

describe("Warm default audio voicing", () => {
  it("keeps master presence, shelf, and FX return damping in the requested ranges", () => {
    expect(MASTER_PRESENCE_HZ).toBeGreaterThanOrEqual(3000);
    expect(MASTER_PRESENCE_HZ).toBeLessThanOrEqual(6000);
    expect(MASTER_PRESENCE_CUT_DB).toBeLessThan(0);
    expect(MASTER_SHELF_HZ).toBeGreaterThanOrEqual(7000);
    expect(MASTER_SHELF_CUT_DB).toBeLessThan(0);
    expect(MASTER_LOWPASS_HZ).toBeGreaterThan(MASTER_SHELF_HZ);
    expect(TRACK_SHELF_CUT_DB).toBeLessThan(0);
    expect(REVERB_RETURN_LPF_HZ).toBeGreaterThanOrEqual(2500);
    expect(REVERB_RETURN_LPF_HZ).toBeLessThanOrEqual(4000);
    expect(DELAY_RETURN_LPF_HZ).toBeGreaterThanOrEqual(2500);
    expect(DELAY_RETURN_LPF_HZ).toBeLessThanOrEqual(4000);
  });

  it("filters brighter fallback waveforms more than triangle or sine", () => {
    expect(fallbackSynthCutoffHz("sawtooth")).toBeLessThan(fallbackSynthCutoffHz("triangle"));
    expect(fallbackSynthCutoffHz("square")).toBeLessThan(fallbackSynthCutoffHz("triangle"));
    expect(fallbackSynthCutoffHz("triangle")).toBeLessThan(fallbackSynthCutoffHz("sine"));
  });

  it("ships warmer default reverb damping on the catalog and send bus", () => {
    const reverb = FX_CATALOG.find((entry) => entry.type === "reverb");
    expect(reverb?.defaultParams).toMatchObject({ roomSize: 0.64, dampening: 2600 });
    expect(createDefaultEffectSlot("reverb").params).toMatchObject({ dampening: 2600 });

    const inserts = createDefaultMixerInserts("proj-warm");
    const reverbSend = inserts.find((ins) => ins.insert_index === 15);
    expect(reverbSend?.effects_json[0]?.params).toMatchObject({
      roomSize: 0.62,
      dampening: 2600,
    });
  });
});
