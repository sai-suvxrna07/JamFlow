import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import type { Channel, MixerInsert, Pattern } from "../lib/api";
import { computeBufferPeakRms, linearToMeterNorm, StereoMeterTap } from "../lib/audio/meterWorklet";
import {
  createDefaultEffectSlot,
  FX_CATALOG,
  reorderEffects,
  validateSendGraph,
  wouldCreateSendCycle,
} from "../lib/audio/mixerGraph";
import { encodeWav16Bit, inspectWavBytes, renderDawToWavBytes } from "../lib/audio/offlineBounce";
import { createDefaultMixerInserts, useDawStore } from "../stores/daw";

describe("Mixer DAG sends & FX rack helpers", () => {
  it("validates acyclic sends and rejects self-send, Master send, 2-node, and 3-node cycles", () => {
    const inserts = createDefaultMixerInserts("proj-1");

    expect(validateSendGraph(inserts)).toBeNull();
    expect(wouldCreateSendCycle(inserts, 1, 15)).toBeNull();

    // Self-send rejected
    const selfErr = wouldCreateSendCycle(inserts, 2, 2);
    expect(selfErr).not.toBeNull();
    expect(selfErr).toMatch(/itself/i);

    // Master outgoing send rejected
    const masterErr = wouldCreateSendCycle(inserts, 0, 15);
    expect(masterErr).not.toBeNull();
    expect(masterErr).toMatch(/Master/i);

    // Build 1 -> 15 and reject 15 -> 1 (2-node cycle)
    inserts[1].sends_json = [{ target_insert_index: 15, amount: 0.4, pre_fader: false }];
    expect(validateSendGraph(inserts)).toBeNull();
    const twoNodeErr = wouldCreateSendCycle(inserts, 15, 1);
    expect(twoNodeErr).not.toBeNull();
    expect(twoNodeErr).toMatch(/cycle/i);

    // Build 1 -> 2 -> 3 and reject 3 -> 1 (3-node cycle)
    inserts[1].sends_json = [{ target_insert_index: 2, amount: 0.5, pre_fader: false }];
    inserts[2].sends_json = [{ target_insert_index: 3, amount: 0.5, pre_fader: false }];
    expect(validateSendGraph(inserts)).toBeNull();
    const threeNodeErr = wouldCreateSendCycle(inserts, 3, 1);
    expect(threeNodeErr).not.toBeNull();
    expect(threeNodeErr).toMatch(/cycle/i);
  });

  it("reorders FX slots cleanly without mutating the original list", () => {
    const eq = createDefaultEffectSlot("eq3");
    const delay = createDefaultEffectSlot("delay");
    const comp = createDefaultEffectSlot("compressor");
    const original = [eq, delay, comp];

    const moved = reorderEffects(original, 2, 0);
    expect(moved.map((s) => s.type)).toEqual(["compressor", "eq3", "delay"]);
    expect(original.map((s) => s.type)).toEqual(["eq3", "delay", "compressor"]);
    expect(FX_CATALOG.length).toBe(13);
    expect(FX_CATALOG.map((e) => e.type)).toContain("darktone");
    expect(FX_CATALOG.map((e) => e.type)).toEqual(
      expect.arrayContaining([
        "eq3",
        "filter",
        "autofilter",
        "compressor",
        "limiter",
        "distortion",
        "bitcrusher",
        "chorus",
        "phaser",
        "tremolo",
        "reverb",
        "delay",
      ]),
    );
  });

  it("creates musical defaults for all new Mixer FX types", () => {
    const phaser = createDefaultEffectSlot("phaser");
    expect(phaser.params).toMatchObject({ frequency: 0.6, octaves: 3, baseFrequency: 420, Q: 6 });

    const crush = createDefaultEffectSlot("bitcrusher");
    expect(crush.params).toMatchObject({ bits: 6, tone: 4200 });

    const autoFlt = createDefaultEffectSlot("autofilter");
    expect(autoFlt.params).toMatchObject({ frequency: 0.6, baseFrequency: 240 });

    const trem = createDefaultEffectSlot("tremolo");
    expect(trem.params).toMatchObject({ frequency: 4.5, depth: 0.65, spread: 160 });

    const flt = createDefaultEffectSlot("filter");
    expect(flt.params.filterType).toBe("lowpass");
  });
});

describe("StereoMeterTap & peak/RMS math", () => {
  it("computes peak and RMS accurately and maps dB to normalized meter height", () => {
    const buf = new Float32Array([0.5, -0.5, 0.5, -0.5]);
    const stats = computeBufferPeakRms(buf);
    expect(stats.peak).toBeCloseTo(0.5, 5);
    expect(stats.rms).toBeCloseTo(0.5, 5);

    expect(linearToMeterNorm(0)).toBe(0);
    expect(linearToMeterNorm(1)).toBeGreaterThan(0.9);
    expect(linearToMeterNorm(0.1)).toBeGreaterThan(0.5);
    expect(linearToMeterNorm(0.1)).toBeLessThan(0.8);
  });

  it("falls back cleanly to silence and resets meters on stop", () => {
    const tap = new StereoMeterTap();
    expect(tap.read()).toEqual({ peakL: 0, peakR: 0, rmsL: 0, rmsR: 0 });
    tap.resetToSilence();
    expect(tap.read().peakL).toBe(0);
    tap.dispose();
  });
});

describe("Offline WAV encoder & bounce", () => {
  it("encodes valid 16-bit stereo RIFF/WAVE header and non-silent PCM payload", () => {
    const sr = 44100;
    const frames = 2205;
    const left = new Float32Array(frames);
    const right = new Float32Array(frames);
    for (let i = 0; i < frames; i += 1) {
      const s = Math.sin((2 * Math.PI * 440 * i) / sr) * 0.6;
      left[i] = s;
      right[i] = s * 0.8;
    }

    const wav = encodeWav16Bit(left, right, sr);
    const info = inspectWavBytes(wav);
    expect(info.riff).toBe("RIFF");
    expect(info.wave).toBe("WAVE");
    expect(info.channels).toBe(2);
    expect(info.sampleRate).toBe(44100);
    expect(info.bitsPerSample).toBe(16);
    expect(info.dataBytes).toBe(frames * 4);
    expect(info.hasNonZeroAudio).toBe(true);
    expect(info.durationSec).toBeCloseTo(0.05, 3);
  });

  it("bounces a DAW pattern to a non-empty, non-silent 16-bit stereo WAV file", async () => {
    const ch: Channel = {
      id: "ch-1",
      project_id: "proj-1",
      name: "Lead Synth",
      kind: "synth",
      color: "#38bdf8",
      instrument_json: { waveform: "sawtooth", rootNote: 60 },
      asset_id: null,
      volume: 0.85,
      pan: 0,
      muted: false,
      solo: false,
      mixer_insert_index: 1,
      order: 0,
    };
    const pat: Pattern = {
      id: "pat-1",
      project_id: "proj-1",
      name: "Pattern 1",
      color: "#2dd4bf",
      length_beats: 4,
      step_count: 16,
      swing: 0,
      order: 0,
      channel_data: {
        "ch-1": {
          steps: Array.from({ length: 16 }, (_, i) => ({
            active: i % 4 === 0,
            velocity: 0.9,
            pitch_offset: 0,
          })),
          notes: [{ pitch: 64, start: 0.5, duration: 1.0, velocity: 0.85 }],
        },
      },
    };
    const inserts: MixerInsert[] = createDefaultMixerInserts("proj-1");

    const bytes = await renderDawToWavBytes({
      mode: "pat",
      bpm: 120,
      swing: 0,
      channels: [ch],
      patterns: [pat],
      activePattern: pat,
      playlistLanes: [],
      mixerInserts: inserts,
    });

    const info = inspectWavBytes(bytes);
    expect(info.riff).toBe("RIFF");
    expect(info.wave).toBe("WAVE");
    expect(info.channels).toBe(2);
    expect(info.bitsPerSample).toBe(16);
    expect(info.dataBytes).toBeGreaterThan(44100 * 4);
    expect(info.hasNonZeroAudio).toBe(true);
  });
});

describe("Pinia DAW store mixer state, FX rack, and cycle rejection", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("adds/reorders up to 6 FX slots, rejects send cycles, and supports undo/redo", () => {
    const daw = useDawStore();
    daw.selectMixerInsert(1);
    expect(daw.mixerInserts.length).toBe(17);

    const eq = daw.addInsertEffect(1, "eq3");
    const delay = daw.addInsertEffect(1, "delay");
    expect(eq).not.toBeNull();
    expect(delay).not.toBeNull();
    expect(daw.selectedMixerInsert?.effects_json.map((s) => s.type)).toEqual(["eq3", "delay"]);

    daw.moveInsertEffect(1, 1, 0);
    expect(daw.selectedMixerInsert?.effects_json.map((s) => s.type)).toEqual(["delay", "eq3"]);

    // Add 4 more to hit 6 cap, then 7th is rejected
    daw.addInsertEffect(1, "filter");
    daw.addInsertEffect(1, "compressor");
    daw.addInsertEffect(1, "chorus");
    daw.addInsertEffect(1, "limiter");
    expect(daw.selectedMixerInsert?.effects_json.length).toBe(6);
    expect(daw.addInsertEffect(1, "reverb")).toBeNull();

    // Valid send 1 -> 15
    const okSend = daw.setInsertSend(1, 15, 0.45, false);
    expect(okSend.ok).toBe(true);
    expect(daw.mixerSendError).toBeNull();

    // Cyclic send 15 -> 1 rejected with clear error
    const badSend = daw.setInsertSend(15, 1, 0.45, false);
    expect(badSend.ok).toBe(false);
    expect(badSend.error).toMatch(/cycle/i);
    expect(daw.mixerSendError).toMatch(/cycle/i);

    // Undo reverts last valid send
    expect(daw.undoDaw()).toBe(true);
    expect(daw.mixerInserts.find((i) => i.insert_index === 1)?.sends_json).toEqual([]);
  });
});
