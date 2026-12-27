import * as Tone from "tone";

import type { MixerEffectSlot, MixerEffectType, MixerInsert, MixerSendRoute } from "../api";
import { SILENT_METER, StereoMeterTap, type StereoMeterReading } from "./meterWorklet";
import {
  DARK_CUTOFF_MAX_HZ,
  DARK_CUTOFF_MIN_HZ,
  readMasterDarkTone,
  type MasterDarkTone,
} from "./darkTone";
import {
  createFxReturnDamper,
  createMasterWarmthChain,
  createTrackToneFilter,
  type MasterWarmthChain,
} from "./warmth";

export const MAX_FX_SLOTS = 6;

export type FxCategory = "Tone & Filter" | "Dynamics" | "Drive & Lo-Fi" | "Modulation" | "Space";

export interface FxParamOption {
  value: string;
  label: string;
}

export interface FxParamSpec {
  key: string;
  label: string;
  kind?: "range" | "select";
  min: number;
  max: number;
  step: number;
  defaultValue: number | string;
  unit?: string;
  options?: FxParamOption[];
}

export interface FxCatalogEntry {
  type: MixerEffectType;
  label: string;
  category: FxCategory;
  defaultWet: number;
  defaultParams: Record<string, number | string>;
  paramSpecs: FxParamSpec[];
}

export const FX_CATEGORY_ORDER: FxCategory[] = [
  "Tone & Filter",
  "Dynamics",
  "Drive & Lo-Fi",
  "Modulation",
  "Space",
];

export const FX_CATALOG: FxCatalogEntry[] = [
  {
    type: "eq3",
    label: "3-Band EQ",
    category: "Tone & Filter",
    defaultWet: 1,
    defaultParams: { low: 0, mid: 0, high: 0 },
    paramSpecs: [
      { key: "low", label: "Low", min: -18, max: 18, step: 0.5, defaultValue: 0, unit: "dB" },
      { key: "mid", label: "Mid", min: -18, max: 18, step: 0.5, defaultValue: 0, unit: "dB" },
      { key: "high", label: "High", min: -18, max: 18, step: 0.5, defaultValue: 0, unit: "dB" },
    ],
  },
  {
    type: "filter",
    label: "Filter",
    category: "Tone & Filter",
    defaultWet: 1,
    defaultParams: { filterType: "lowpass", frequency: 2400, Q: 1.2 },
    paramSpecs: [
      {
        key: "filterType",
        label: "Mode",
        kind: "select",
        min: 0,
        max: 2,
        step: 1,
        defaultValue: "lowpass",
        options: [
          { value: "lowpass", label: "Lowpass" },
          { value: "highpass", label: "Highpass" },
          { value: "bandpass", label: "Bandpass" },
        ],
      },
      {
        key: "frequency",
        label: "Cutoff",
        min: 80,
        max: 16000,
        step: 40,
        defaultValue: 2400,
        unit: "Hz",
      },
      { key: "Q", label: "Res", min: 0.5, max: 12, step: 0.1, defaultValue: 1.2 },
    ],
  },
  {
    type: "autofilter",
    label: "Filter Sweep",
    category: "Tone & Filter",
    defaultWet: 0.75,
    defaultParams: { frequency: 0.6, baseFrequency: 240, octaves: 3.2, depth: 0.85 },
    paramSpecs: [
      {
        key: "frequency",
        label: "Rate",
        min: 0.08,
        max: 8,
        step: 0.05,
        defaultValue: 0.6,
        unit: "Hz",
      },
      {
        key: "baseFrequency",
        label: "Base",
        min: 80,
        max: 2400,
        step: 20,
        defaultValue: 240,
        unit: "Hz",
      },
      {
        key: "octaves",
        label: "Range",
        min: 0.5,
        max: 5,
        step: 0.2,
        defaultValue: 3.2,
        unit: "oct",
      },
      { key: "depth", label: "Depth", min: 0, max: 1, step: 0.05, defaultValue: 0.85 },
    ],
  },
  {
    type: "compressor",
    label: "Compressor",
    category: "Dynamics",
    defaultWet: 1,
    defaultParams: { threshold: -18, ratio: 4, attack: 0.01, release: 0.18 },
    paramSpecs: [
      {
        key: "threshold",
        label: "Thresh",
        min: -48,
        max: 0,
        step: 1,
        defaultValue: -18,
        unit: "dB",
      },
      { key: "ratio", label: "Ratio", min: 1, max: 16, step: 0.5, defaultValue: 4, unit: ":1" },
      {
        key: "attack",
        label: "Attack",
        min: 0.003,
        max: 0.2,
        step: 0.005,
        defaultValue: 0.01,
        unit: "s",
      },
      {
        key: "release",
        label: "Release",
        min: 0.05,
        max: 0.8,
        step: 0.02,
        defaultValue: 0.18,
        unit: "s",
      },
    ],
  },
  {
    type: "limiter",
    label: "Limiter",
    category: "Dynamics",
    defaultWet: 1,
    defaultParams: { threshold: -1 },
    paramSpecs: [
      {
        key: "threshold",
        label: "Ceiling",
        min: -24,
        max: 0,
        step: 0.5,
        defaultValue: -1,
        unit: "dB",
      },
    ],
  },
  {
    type: "distortion",
    label: "Saturation",
    category: "Drive & Lo-Fi",
    defaultWet: 0.35,
    defaultParams: { distortion: 0.35 },
    paramSpecs: [
      { key: "distortion", label: "Drive", min: 0, max: 1, step: 0.02, defaultValue: 0.35 },
    ],
  },
  {
    type: "darktone",
    label: "Dark Tone",
    category: "Tone & Filter",
    defaultWet: 0.28,
    defaultParams: {
      cutoffHz: 720,
      lfoEnabled: 1,
      lfoRateHz: 0.16,
      lfoDepthHz: 220,
      lowMidDb: 3.5,
      lofi: 0.28,
      reverbDampHz: 1600,
      reverbSend: 0.32,
      sweepPreset: "underwater-drop",
    },
    paramSpecs: [
      {
        key: "cutoffHz",
        label: "Cutoff",
        min: 400,
        max: 12000,
        step: 20,
        defaultValue: 720,
        unit: "Hz",
      },
      {
        key: "lfoRateHz",
        label: "LFO Rate",
        min: 0.04,
        max: 2,
        step: 0.02,
        defaultValue: 0.16,
        unit: "Hz",
      },
      {
        key: "lfoDepthHz",
        label: "LFO Depth",
        min: 0,
        max: 1200,
        step: 10,
        defaultValue: 220,
        unit: "Hz",
      },
      {
        key: "lowMidDb",
        label: "Low-Mid",
        min: 0,
        max: 8,
        step: 0.5,
        defaultValue: 3.5,
        unit: "dB",
      },
      { key: "lofi", label: "Lo-Fi", min: 0, max: 1, step: 0.02, defaultValue: 0.28 },
      {
        key: "reverbDampHz",
        label: "Verb Damp",
        min: 1000,
        max: 4000,
        step: 50,
        defaultValue: 1600,
        unit: "Hz",
      },
    ],
  },
  {
    type: "bitcrusher",
    label: "Bitcrusher / Lo-Fi",
    category: "Drive & Lo-Fi",
    defaultWet: 0.55,
    defaultParams: { bits: 6, tone: 4200 },
    paramSpecs: [
      { key: "bits", label: "Bits", min: 2, max: 12, step: 1, defaultValue: 6, unit: "b" },
      {
        key: "tone",
        label: "Tone",
        min: 600,
        max: 14000,
        step: 100,
        defaultValue: 4200,
        unit: "Hz",
      },
    ],
  },
  {
    type: "chorus",
    label: "Chorus",
    category: "Modulation",
    defaultWet: 0.4,
    defaultParams: { frequency: 2.2, depth: 0.65, delayTime: 3.5 },
    paramSpecs: [
      {
        key: "frequency",
        label: "Rate",
        min: 0.2,
        max: 8,
        step: 0.1,
        defaultValue: 2.2,
        unit: "Hz",
      },
      { key: "depth", label: "Depth", min: 0, max: 1, step: 0.05, defaultValue: 0.65 },
      {
        key: "delayTime",
        label: "Delay",
        min: 1,
        max: 10,
        step: 0.25,
        defaultValue: 3.5,
        unit: "ms",
      },
    ],
  },
  {
    type: "phaser",
    label: "Phaser",
    category: "Modulation",
    defaultWet: 0.5,
    defaultParams: { frequency: 0.6, octaves: 3, baseFrequency: 420, Q: 6 },
    paramSpecs: [
      {
        key: "frequency",
        label: "Rate",
        min: 0.1,
        max: 6,
        step: 0.1,
        defaultValue: 0.6,
        unit: "Hz",
      },
      { key: "octaves", label: "Sweep", min: 1, max: 5, step: 0.5, defaultValue: 3, unit: "oct" },
      {
        key: "baseFrequency",
        label: "Base",
        min: 120,
        max: 1800,
        step: 20,
        defaultValue: 420,
        unit: "Hz",
      },
      { key: "Q", label: "Res", min: 1, max: 14, step: 0.5, defaultValue: 6 },
    ],
  },
  {
    type: "tremolo",
    label: "Stereo Tremolo",
    category: "Modulation",
    defaultWet: 0.7,
    defaultParams: { frequency: 4.5, depth: 0.65, spread: 160 },
    paramSpecs: [
      {
        key: "frequency",
        label: "Rate",
        min: 0.4,
        max: 16,
        step: 0.2,
        defaultValue: 4.5,
        unit: "Hz",
      },
      { key: "depth", label: "Depth", min: 0, max: 1, step: 0.05, defaultValue: 0.65 },
      { key: "spread", label: "Spread", min: 0, max: 180, step: 10, defaultValue: 160, unit: "°" },
    ],
  },
  {
    type: "reverb",
    label: "Lush Reverb",
    category: "Space",
    defaultWet: 0.35,
    defaultParams: { roomSize: 0.64, dampening: 2600 },
    paramSpecs: [
      { key: "roomSize", label: "Size", min: 0.05, max: 0.98, step: 0.02, defaultValue: 0.64 },
      {
        key: "dampening",
        label: "Damp",
        min: 400,
        max: 10000,
        step: 100,
        defaultValue: 2600,
        unit: "Hz",
      },
    ],
  },
  {
    type: "delay",
    label: "Stereo Delay",
    category: "Space",
    defaultWet: 0.3,
    defaultParams: { delayTime: 0.25, feedback: 0.35 },
    paramSpecs: [
      {
        key: "delayTime",
        label: "Time",
        min: 0.04,
        max: 1.0,
        step: 0.01,
        defaultValue: 0.25,
        unit: "s",
      },
      { key: "feedback", label: "Fdbk", min: 0, max: 0.85, step: 0.02, defaultValue: 0.35 },
    ],
  },
];

export function createDefaultEffectSlot(type: MixerEffectType, id?: string): MixerEffectSlot {
  const meta = FX_CATALOG.find((e) => e.type === type) ?? FX_CATALOG[0]!;
  return {
    id: id ?? `fx-${type}-${Math.random().toString(36).slice(2, 8)}`,
    type: meta.type,
    enabled: true,
    wet: meta.defaultWet,
    params: { ...meta.defaultParams },
  };
}

export function reorderEffects(
  slots: MixerEffectSlot[],
  fromIndex: number,
  toIndex: number,
): MixerEffectSlot[] {
  if (
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= slots.length ||
    toIndex >= slots.length ||
    fromIndex === toIndex
  ) {
    return slots.map((s) => ({ ...s, params: { ...s.params } }));
  }
  const copy = slots.map((s) => ({ ...s, params: { ...s.params } }));
  const [moved] = copy.splice(fromIndex, 1);
  if (moved) {
    copy.splice(toIndex, 0, moved);
  }
  return copy;
}

/**
 * Validates that mixer send routes form a strict DAG (no self-sends, no outgoing Master sends, no cycles).
 * Returns null if valid, or a human-readable error message if invalid.
 */
export function validateSendGraph(
  inserts: Array<{ insert_index: number; sends_json: MixerSendRoute[] }>,
): string | null {
  const adj = new Map<number, number[]>();
  for (const ins of inserts) {
    const targets: number[] = [];
    for (const send of ins.sends_json) {
      if (ins.insert_index === 0) {
        return "Master insert (0) cannot send to another insert.";
      }
      if (send.target_insert_index === ins.insert_index) {
        return `Insert ${ins.insert_index} cannot send to itself.`;
      }
      if (!targets.includes(send.target_insert_index)) {
        targets.push(send.target_insert_index);
      }
    }
    adj.set(ins.insert_index, targets);
  }

  const state = new Map<number, 0 | 1 | 2>();
  const dfs = (node: number): boolean => {
    state.set(node, 1);
    for (const nxt of adj.get(node) ?? []) {
      const s = state.get(nxt) ?? 0;
      if (s === 1) return true;
      if (s === 0 && dfs(nxt)) return true;
    }
    state.set(node, 2);
    return false;
  };

  for (const node of adj.keys()) {
    if ((state.get(node) ?? 0) === 0 && dfs(node)) {
      return "Feedback cycle detected in mixer send routing.";
    }
  }
  return null;
}

export function wouldCreateSendCycle(
  inserts: Array<{ insert_index: number; sends_json: MixerSendRoute[] }>,
  fromInsertIndex: number,
  toInsertIndex: number,
): string | null {
  const simulated = inserts.map((ins) => {
    if (ins.insert_index !== fromInsertIndex) {
      return { insert_index: ins.insert_index, sends_json: ins.sends_json };
    }
    const existing = ins.sends_json.filter((s) => s.target_insert_index !== toInsertIndex);
    return {
      insert_index: ins.insert_index,
      sends_json: [
        ...existing,
        { target_insert_index: toInsertIndex, amount: 0.35, pre_fader: false },
      ],
    };
  });
  return validateSendGraph(simulated);
}

interface FxNodeHandle {
  input: Tone.ToneAudioNode;
  output: Tone.ToneAudioNode;
  primaryNode: Record<string, unknown>;
  update: (slot: MixerEffectSlot) => void;
  dispose: () => void;
}

interface InsertBusNodes {
  input: Tone.Gain;
  fxChain: FxNodeHandle[];
  fxSlotIds: string[];
  fxSignature: string;
  trackTone: Tone.Filter | null;
  widener: Tone.StereoWidener;
  panner: Tone.Panner;
  fader: Tone.Gain;
  sendGains: Map<number, Tone.Gain>;
  meterTap: StereoMeterTap;
}

function buildFxSignature(slots: MixerEffectSlot[]): string {
  return slots.map((s) => `${s.id}:${s.type}:${s.enabled ? 1 : 0}`).join("|");
}

function buildQuantizerCurve(bits: number): Float32Array {
  const clampedBits = Math.max(2, Math.min(12, Math.round(bits)));
  const steps = Math.pow(2, clampedBits - 1);
  const length = 1025;
  const curve = new Float32Array(length);
  for (let i = 0; i < length; i++) {
    const x = (i / (length - 1)) * 2 - 1;
    curve[i] = Math.round(x * steps) / steps;
  }
  return curve;
}

function wrapSpaceEffect(
  node: Tone.ToneAudioNode,
  kind: "reverb" | "delay",
  update: (slot: MixerEffectSlot) => void,
): FxNodeHandle {
  const damper = createFxReturnDamper(kind);
  node.connect(damper);
  return {
    input: node,
    output: damper,
    primaryNode: node as unknown as Record<string, unknown>,
    update,
    dispose: () => {
      try {
        node.disconnect();
        node.dispose();
      } catch {
        // ignore
      }
      try {
        damper.disconnect();
        damper.dispose();
      } catch {
        // ignore
      }
    },
  };
}

function wrapSingleNode(
  node: Tone.ToneAudioNode,
  update: (slot: MixerEffectSlot) => void,
): FxNodeHandle {
  return {
    input: node,
    output: node,
    primaryNode: node as unknown as Record<string, unknown>,
    update,
    dispose: () => {
      try {
        node.disconnect();
        node.dispose();
      } catch {
        // ignore
      }
    },
  };
}

function createBitcrusherHandle(slot: MixerEffectSlot): FxNodeHandle {
  const p = slot.params ?? {};
  let currentBits = Math.max(2, Math.min(12, Math.round(Number(p.bits ?? 6))));
  const input = new Tone.Gain(1);
  const shaper = new Tone.WaveShaper(buildQuantizerCurve(currentBits));
  const toneFilter = new Tone.Filter({
    type: "lowpass",
    frequency: Math.max(400, Math.min(16000, Number(p.tone ?? 4200))),
    Q: 0.9,
  });
  const crossfade = new Tone.CrossFade(Math.max(0, Math.min(1, slot.wet)));

  input.connect(crossfade.a);
  input.connect(shaper);
  shaper.connect(toneFilter);
  toneFilter.connect(crossfade.b);

  return {
    input,
    output: crossfade,
    primaryNode: {
      wet: crossfade.fade,
      tone: toneFilter.frequency,
    },
    update: (nextSlot) => {
      const np = nextSlot.params ?? {};
      const nextBits = Math.max(2, Math.min(12, Math.round(Number(np.bits ?? 6))));
      if (nextBits !== currentBits) {
        currentBits = nextBits;
        shaper.setMap((val) => {
          const steps = Math.pow(2, nextBits - 1);
          return Math.round(val * steps) / steps;
        });
      }
      toneFilter.frequency.value = Math.max(400, Math.min(16000, Number(np.tone ?? 4200)));
      crossfade.fade.value = Math.max(0, Math.min(1, nextSlot.wet));
    },
    dispose: () => {
      for (const n of [input, shaper, toneFilter, crossfade]) {
        try {
          n.disconnect();
          n.dispose();
        } catch {
          // ignore
        }
      }
    },
  };
}

function createToneEffectHandle(slot: MixerEffectSlot): FxNodeHandle {
  const p = slot.params ?? {};
  switch (slot.type) {
    case "eq3": {
      const eq = new Tone.EQ3({
        low: Number(p.low ?? 0),
        mid: Number(p.mid ?? 0),
        high: Number(p.high ?? 0),
      });
      return wrapSingleNode(eq, (s) => {
        const sp = s.params ?? {};
        eq.low.value = Number(sp.low ?? 0);
        eq.mid.value = Number(sp.mid ?? 0);
        eq.high.value = Number(sp.high ?? 0);
      });
    }
    case "filter": {
      const flt = new Tone.Filter({
        frequency: Math.max(40, Math.min(18000, Number(p.frequency ?? 2400))),
        Q: Math.max(0.2, Math.min(18, Number(p.Q ?? 1.2))),
        type: (String(p.filterType ?? "lowpass") as BiquadFilterType) || "lowpass",
      });
      return wrapSingleNode(flt, (s) => {
        const sp = s.params ?? {};
        flt.frequency.value = Math.max(40, Math.min(18000, Number(sp.frequency ?? 2400)));
        flt.Q.value = Math.max(0.2, Math.min(18, Number(sp.Q ?? 1.2)));
        const nextType = String(sp.filterType ?? "lowpass") as BiquadFilterType;
        if (["lowpass", "highpass", "bandpass"].includes(nextType) && flt.type !== nextType) {
          flt.type = nextType;
        }
      });
    }
    case "autofilter": {
      const af = new Tone.AutoFilter({
        frequency: Math.max(0.05, Math.min(12, Number(p.frequency ?? 0.6))),
        baseFrequency: Math.max(60, Math.min(4000, Number(p.baseFrequency ?? 240))),
        octaves: Math.max(0.5, Math.min(6, Number(p.octaves ?? 3.2))),
        depth: Math.max(0, Math.min(1, Number(p.depth ?? 0.85))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      try {
        af.start();
      } catch {
        // ignore in restricted contexts
      }
      return wrapSingleNode(af, (s) => {
        const sp = s.params ?? {};
        af.frequency.value = Math.max(0.05, Math.min(12, Number(sp.frequency ?? 0.6)));
        af.baseFrequency = Math.max(60, Math.min(4000, Number(sp.baseFrequency ?? 240)));
        af.octaves = Math.max(0.5, Math.min(6, Number(sp.octaves ?? 3.2)));
        af.depth.value = Math.max(0, Math.min(1, Number(sp.depth ?? 0.85)));
        af.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "compressor": {
      const comp = new Tone.Compressor({
        threshold: Math.max(-60, Math.min(0, Number(p.threshold ?? -18))),
        ratio: Math.max(1, Math.min(20, Number(p.ratio ?? 4))),
        attack: Math.max(0.001, Math.min(1, Number(p.attack ?? 0.01))),
        release: Math.max(0.01, Math.min(1, Number(p.release ?? 0.18))),
      });
      return wrapSingleNode(comp, (s) => {
        const sp = s.params ?? {};
        comp.threshold.value = Math.max(-60, Math.min(0, Number(sp.threshold ?? -18)));
        comp.ratio.value = Math.max(1, Math.min(20, Number(sp.ratio ?? 4)));
        comp.attack.value = Math.max(0.001, Math.min(1, Number(sp.attack ?? 0.01)));
        comp.release.value = Math.max(0.01, Math.min(1, Number(sp.release ?? 0.18)));
      });
    }
    case "limiter": {
      const lim = new Tone.Limiter(Math.max(-24, Math.min(0, Number(p.threshold ?? -1))));
      return wrapSingleNode(lim, (s) => {
        const sp = s.params ?? {};
        lim.threshold.value = Math.max(-24, Math.min(0, Number(sp.threshold ?? -1)));
      });
    }
    case "reverb": {
      // Freeverb's comb-filter bank froze Chromium once a send was active.
      // A single feedback delay plus the existing return damper stays responsive
      // and still lets dampening darken the tail down to 1–2 kHz.
      const verb = new Tone.FeedbackDelay({
        delayTime: 0.19,
        feedback: Math.max(0.05, Math.min(0.82, Number(p.roomSize ?? 0.64) * 0.8)),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      const handle = wrapSpaceEffect(verb, "reverb", (s) => {
        const sp = s.params ?? {};
        verb.feedback.value = Math.max(0.05, Math.min(0.82, Number(sp.roomSize ?? 0.64) * 0.8));
        verb.wet.value = Math.max(0, Math.min(1, s.wet));
      });
      const applyDamp = (slot: MixerEffectSlot) => {
        const damp = Math.max(1000, Math.min(4000, Number(slot.params?.dampening ?? 2600)));
        try {
          (handle.output as Tone.Filter).frequency.value = damp;
        } catch {
          // ignore
        }
      };
      const baseUpdate = handle.update;
      handle.update = (slot) => {
        baseUpdate(slot);
        applyDamp(slot);
      };
      applyDamp(slot);
      return handle;
    }
    case "delay": {
      const del = new Tone.PingPongDelay({
        delayTime: Math.max(0.02, Math.min(1, Number(p.delayTime ?? 0.25))),
        feedback: Math.max(0, Math.min(0.9, Number(p.feedback ?? 0.35))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      return wrapSpaceEffect(del, "delay", (s) => {
        const sp = s.params ?? {};
        del.delayTime.value = Math.max(0.02, Math.min(1, Number(sp.delayTime ?? 0.25)));
        del.feedback.value = Math.max(0, Math.min(0.9, Number(sp.feedback ?? 0.35)));
        del.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "chorus": {
      const chorus = new Tone.Chorus({
        frequency: Math.max(0.1, Math.min(10, Number(p.frequency ?? 2.2))),
        depth: Math.max(0, Math.min(1, Number(p.depth ?? 0.65))),
        delayTime: Math.max(1, Math.min(12, Number(p.delayTime ?? 3.5))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      try {
        chorus.start();
      } catch {
        // ignore
      }
      return wrapSingleNode(chorus, (s) => {
        const sp = s.params ?? {};
        chorus.frequency.value = Math.max(0.1, Math.min(10, Number(sp.frequency ?? 2.2)));
        chorus.depth = Math.max(0, Math.min(1, Number(sp.depth ?? 0.65)));
        chorus.delayTime = Math.max(1, Math.min(12, Number(sp.delayTime ?? 3.5)));
        chorus.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "phaser": {
      const phaser = new Tone.Phaser({
        frequency: Math.max(0.1, Math.min(10, Number(p.frequency ?? 0.6))),
        octaves: Math.max(0.5, Math.min(6, Number(p.octaves ?? 3))),
        baseFrequency: Math.max(100, Math.min(3000, Number(p.baseFrequency ?? 420))),
        Q: Math.max(0.5, Math.min(16, Number(p.Q ?? 6))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      return wrapSingleNode(phaser, (s) => {
        const sp = s.params ?? {};
        phaser.frequency.value = Math.max(0.1, Math.min(10, Number(sp.frequency ?? 0.6)));
        phaser.octaves = Math.max(0.5, Math.min(6, Number(sp.octaves ?? 3)));
        phaser.baseFrequency = Math.max(100, Math.min(3000, Number(sp.baseFrequency ?? 420)));
        phaser.Q.value = Math.max(0.5, Math.min(16, Number(sp.Q ?? 6)));
        phaser.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "tremolo": {
      const trem = new Tone.Tremolo({
        frequency: Math.max(0.2, Math.min(20, Number(p.frequency ?? 4.5))),
        depth: Math.max(0, Math.min(1, Number(p.depth ?? 0.65))),
        spread: Math.max(0, Math.min(180, Number(p.spread ?? 160))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      try {
        trem.start();
      } catch {
        // ignore
      }
      return wrapSingleNode(trem, (s) => {
        const sp = s.params ?? {};
        trem.frequency.value = Math.max(0.2, Math.min(20, Number(sp.frequency ?? 4.5)));
        trem.depth.value = Math.max(0, Math.min(1, Number(sp.depth ?? 0.65)));
        trem.spread = Math.max(0, Math.min(180, Number(sp.spread ?? 160)));
        trem.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "distortion": {
      const dist = new Tone.Distortion({
        distortion: Math.max(0, Math.min(1, Number(p.distortion ?? 0.35))),
        oversample: "2x",
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      return wrapSingleNode(dist, (s) => {
        const sp = s.params ?? {};
        dist.distortion = Math.max(0, Math.min(1, Number(sp.distortion ?? 0.35)));
        dist.wet.value = Math.max(0, Math.min(1, s.wet));
      });
    }
    case "darktone": {
      // Settings carrier only. The steep master low-pass, LFO, and low-mid shelf
      // live on the dedicated master dark chain so this slot stays a unity pass-through.
      const pass = new Tone.Gain(1);
      return wrapSingleNode(pass, () => undefined);
    }
    case "bitcrusher":
      return createBitcrusherHandle(slot);
  }
}

export class MixerGraph {
  private readonly buses = new Map<number, InsertBusNodes>();
  private masterWarmth: MasterWarmthChain | null = null;
  private darkInput: Tone.Gain | null = null;
  private darkLowMid: Tone.Filter | null = null;
  private darkFilter: Tone.Filter | null = null;
  private darkLofi: Tone.Filter | null = null;
  private darkBreathTimer: number | null = null;
  private darkBreathDepth = 0;
  private darkBreathRate = 0.16;
  private darkBreathBase = DARK_CUTOFF_MAX_HZ;
  private initialized = false;

  private ensureInitialized(): void {
    if (this.initialized || typeof window === "undefined") return;
    this.initialized = true;
    this.masterWarmth = createMasterWarmthChain();
    this.masterWarmth.output.toDestination();
    this.darkInput = new Tone.Gain(1);
    this.darkInput.connect(this.masterWarmth.input);
    for (let i = 0; i <= 16; i++) {
      this.createBus(i);
    }
  }

  private masterDestination(): Tone.ToneAudioNode {
    return this.darkInput ?? this.masterWarmth?.input ?? Tone.getDestination();
  }

  private ensureDarkNodes(): void {
    if (this.darkFilter || !this.darkInput || !this.masterWarmth) return;
    this.darkLowMid = new Tone.Filter({ type: "lowshelf", frequency: 320, gain: 0 });
    this.darkFilter = new Tone.Filter({
      type: "lowpass",
      frequency: DARK_CUTOFF_MAX_HZ,
      rolloff: -24,
      Q: 0.7,
    });
    this.darkLofi = new Tone.Filter({
      type: "lowpass",
      frequency: 14000,
      rolloff: -12,
      Q: 0.6,
    });
    try {
      this.darkInput.disconnect();
    } catch {
      // ignore
    }
    this.darkInput.connect(this.darkLowMid);
    this.darkLowMid.connect(this.darkFilter);
    this.darkFilter.connect(this.darkLofi);
    this.darkLofi.connect(this.masterWarmth.input);
  }

  private stopDarkBreath(): void {
    if (this.darkBreathTimer !== null) {
      window.clearInterval(this.darkBreathTimer);
      this.darkBreathTimer = null;
    }
  }

  private startDarkBreath(): void {
    if (this.darkBreathTimer !== null || typeof window === "undefined") return;
    const started = performance.now();
    this.darkBreathTimer = window.setInterval(() => {
      if (!this.darkFilter || this.darkBreathDepth <= 1) return;
      const phase = ((performance.now() - started) / 1000) * this.darkBreathRate * Math.PI * 2;
      const next = this.darkBreathBase + Math.sin(phase) * this.darkBreathDepth;
      this.darkFilter.frequency.value = Math.max(
        DARK_CUTOFF_MIN_HZ,
        Math.min(DARK_CUTOFF_MAX_HZ, next),
      );
    }, 120);
  }

  applyMasterDarkTone(settings: MasterDarkTone): void {
    if (!settings.enabled) {
      this.stopDarkBreath();
      return;
    }
    this.ensureDarkNodes();
    if (!this.darkFilter || !this.darkLowMid || !this.darkLofi) return;
    const cutoff = Math.max(DARK_CUTOFF_MIN_HZ, Math.min(DARK_CUTOFF_MAX_HZ, settings.cutoffHz));
    this.darkBreathBase = cutoff;
    this.darkBreathRate = settings.lfoRateHz;
    this.darkBreathDepth = settings.lfoEnabled ? settings.lfoDepthHz : 0;
    this.darkFilter.frequency.value = cutoff;
    this.darkLowMid.gain.value = settings.lowMidDb;
    this.darkLofi.frequency.value = Math.max(1800, 14000 - settings.lofi * 11000);
    if (this.darkBreathDepth > 1) this.startDarkBreath();
    else this.stopDarkBreath();
  }

  setDarkCutoff(hz: number, time?: number, rampDurationSec?: number, rampToHz?: number): void {
    this.ensureDarkNodes();
    if (!this.darkFilter) return;
    const clampHz = (value: number) =>
      Math.max(DARK_CUTOFF_MIN_HZ, Math.min(DARK_CUTOFF_MAX_HZ, value));
    const next = clampHz(hz);
    this.darkBreathBase = next;
    try {
      if (time !== undefined) {
        this.darkFilter.frequency.setValueAtTime(next, time);
        if (rampDurationSec && rampDurationSec > 0.002 && rampToHz !== undefined) {
          this.darkFilter.frequency.linearRampToValueAtTime(
            clampHz(rampToHz),
            time + rampDurationSec,
          );
        }
      } else {
        this.darkFilter.frequency.value = next;
      }
    } catch {
      this.darkFilter.frequency.value = next;
    }
  }

  private createBus(insertIndex: number): InsertBusNodes {
    const input = new Tone.Gain(1);
    const trackTone = insertIndex === 0 ? null : createTrackToneFilter();
    const widener = new Tone.StereoWidener(0.5); // 0.5 = normal 1.0 stereo width
    const panner = new Tone.Panner(0);
    const fader = new Tone.Gain(0.85);

    if (trackTone) {
      input.connect(trackTone);
      trackTone.connect(widener);
    } else {
      input.connect(widener);
    }
    widener.connect(panner);
    panner.connect(fader);

    if (insertIndex === 0) {
      fader.connect(this.masterDestination());
    } else {
      const master = this.buses.get(0);
      if (master) {
        fader.connect(master.input);
      } else {
        fader.connect(this.masterDestination());
      }
    }

    const meterTap = new StereoMeterTap();
    try {
      const rawCtx = Tone.getContext().rawContext;
      const rawFader = (fader as unknown as { output?: AudioNode }).output ?? null;
      if (rawCtx && rawFader) {
        meterTap.attach(rawCtx, rawFader);
      }
    } catch {
      // Metering remains graceful no-op in unsupported contexts
    }

    const bus: InsertBusNodes = {
      input,
      fxChain: [],
      fxSlotIds: [],
      fxSignature: "",
      trackTone,
      widener,
      panner,
      fader,
      sendGains: new Map(),
      meterTap,
    };
    this.buses.set(insertIndex, bus);
    return bus;
  }

  getInsertInput(insertIndex: number): Tone.ToneAudioNode {
    this.ensureInitialized();
    const clamped = Math.max(0, Math.min(16, Math.round(insertIndex)));
    const bus = this.buses.get(clamped) ?? this.buses.get(0);
    return bus ? bus.input : Tone.getDestination();
  }

  syncInserts(inserts: MixerInsert[]): void {
    if (typeof window === "undefined") return;
    this.ensureInitialized();
    if (validateSendGraph(inserts) !== null) return;
    this.applyMasterDarkTone(readMasterDarkTone(inserts));

    const anySolo = inserts.some((ins) => ins.insert_index > 0 && ins.solo);

    for (const ins of inserts) {
      const bus = this.buses.get(ins.insert_index);
      if (!bus) continue;

      // 1. Gain / mute / solo / pan / width
      const isAudible = ins.insert_index === 0 ? !ins.muted : !ins.muted && (!anySolo || ins.solo);
      bus.fader.gain.value = isAudible ? Math.max(0, Math.min(2, ins.volume)) : 0;
      bus.panner.pan.value = Math.max(-1, Math.min(1, ins.pan));
      // Tone.StereoWidener width: 0=mono, 0.5=normal, 1=wide -> map stereo_width [0..2] -> [0..1]
      bus.widener.width.value = Math.max(0, Math.min(1, ins.stereo_width * 0.5));

      // 2. FX chain rebuild only when slot order/types/enabled changed
      const enabledSlots = ins.effects_json.filter((s) => s.enabled).slice(0, MAX_FX_SLOTS);
      const nextSig = buildFxSignature(enabledSlots);
      if (nextSig !== bus.fxSignature) {
        this.rebuildFxChain(bus, enabledSlots, nextSig);
      } else {
        for (let i = 0; i < enabledSlots.length; i++) {
          const handle = bus.fxChain[i];
          const slot = enabledSlots[i];
          if (handle && slot) {
            try {
              handle.update(slot);
            } catch {
              // Ignore transient AudioParam bounds in headless browsers
            }
          }
        }
      }

      // 3. Sends routing (DAG validated)
      this.syncBusSends(ins.insert_index, bus, ins.sends_json);
    }
  }

  private rebuildFxChain(
    bus: InsertBusNodes,
    enabledSlots: MixerEffectSlot[],
    signature: string,
  ): void {
    try {
      bus.input.disconnect();
    } catch {
      // ignore
    }
    for (const oldHandle of bus.fxChain) {
      oldHandle.dispose();
    }
    bus.fxChain = [];
    bus.fxSlotIds = [];
    bus.fxSignature = signature;

    let cursor: Tone.ToneAudioNode = bus.input;
    for (const slot of enabledSlots) {
      try {
        const fxHandle = createToneEffectHandle(slot);
        cursor.connect(fxHandle.input);
        cursor = fxHandle.output;
        bus.fxChain.push(fxHandle);
        bus.fxSlotIds.push(slot.id);
      } catch {
        // Skip effect if WebAudio node fails in headless environment
      }
    }
    if (bus.trackTone) {
      cursor.connect(bus.trackTone);
    } else {
      cursor.connect(bus.widener);
    }
  }

  private syncBusSends(sourceIndex: number, bus: InsertBusNodes, sends: MixerSendRoute[]): void {
    if (sourceIndex === 0) return;
    const wantedTargets = new Set<number>();

    for (const send of sends) {
      if (send.target_insert_index === sourceIndex) continue;
      const targetBus = this.buses.get(send.target_insert_index);
      if (!targetBus) continue;
      wantedTargets.add(send.target_insert_index);

      let sendGain = bus.sendGains.get(send.target_insert_index);
      if (!sendGain) {
        sendGain = new Tone.Gain(send.amount);
        const tap = send.pre_fader ? bus.panner : bus.fader;
        tap.connect(sendGain);
        sendGain.connect(targetBus.input);
        bus.sendGains.set(send.target_insert_index, sendGain);
      } else {
        sendGain.gain.value = Math.max(0, Math.min(1, send.amount));
      }
    }

    for (const [targetIdx, gainNode] of bus.sendGains.entries()) {
      if (!wantedTargets.has(targetIdx)) {
        try {
          gainNode.disconnect();
          gainNode.dispose();
        } catch {
          // ignore
        }
        bus.sendGains.delete(targetIdx);
      }
    }
  }

  getMeterReading(insertIndex: number): StereoMeterReading {
    const bus = this.buses.get(insertIndex);
    if (!bus) return SILENT_METER;
    return bus.meterTap.read();
  }

  resetMetersToSilence(): void {
    for (const bus of this.buses.values()) {
      bus.meterTap.resetToSilence();
    }
  }

  /**
   * Schedule or apply an automated parameter value onto a Mixer Insert, Master, or FX Slot AudioParam.
   */
  applyAutomatedParameter(
    targetType: "mixer_insert" | "fx_slot" | "channel" | "master",
    targetId: string,
    paramPath: string,
    value: number,
    time?: number,
    rampDurationSec?: number,
    rampToValue?: number,
  ): void {
    if (typeof window === "undefined") return;
    this.ensureInitialized();

    const applyParam = (
      param: {
        value: number;
        setValueAtTime?: (v: number, t: number) => unknown;
        linearRampToValueAtTime?: (v: number, t: number) => unknown;
      } | null,
      v0: number,
      v1?: number,
    ) => {
      if (!param) return;
      try {
        if (time !== undefined && typeof param.setValueAtTime === "function") {
          param.setValueAtTime(v0, time);
          if (
            rampDurationSec &&
            rampDurationSec > 0.002 &&
            v1 !== undefined &&
            typeof param.linearRampToValueAtTime === "function"
          ) {
            param.linearRampToValueAtTime(v1, time + rampDurationSec);
          }
        } else {
          param.value = v0;
        }
      } catch {
        // Ignore AudioParam bounds or context timing edge cases
      }
    };

    if (targetType === "master" || targetType === "mixer_insert") {
      const idx = targetType === "master" ? 0 : Number.parseInt(targetId, 10);
      const bus = this.buses.get(Number.isFinite(idx) ? idx : 0);
      if (!bus) return;
      if (paramPath === "volume") {
        applyParam(
          bus.fader.gain,
          Math.max(0, Math.min(2, value)),
          rampToValue !== undefined ? Math.max(0, Math.min(2, rampToValue)) : undefined,
        );
      } else if (paramPath === "pan") {
        applyParam(
          bus.panner.pan,
          Math.max(-1, Math.min(1, value)),
          rampToValue !== undefined ? Math.max(-1, Math.min(1, rampToValue)) : undefined,
        );
      } else if (paramPath === "stereo_width") {
        applyParam(
          bus.widener.width,
          Math.max(0, Math.min(1, value * 0.5)),
          rampToValue !== undefined ? Math.max(0, Math.min(1, rampToValue * 0.5)) : undefined,
        );
      } else if (paramPath === "filterCutoff" || paramPath === "cutoffHz") {
        this.setDarkCutoff(value, time, rampDurationSec, rampToValue);
      }
      return;
    }

    if (targetType === "fx_slot") {
      const [idxStr, slotId] = targetId.split(":");
      const idx = Number.parseInt(idxStr ?? "0", 10);
      const bus = this.buses.get(Number.isFinite(idx) ? idx : 0);
      if (!bus || !slotId) return;
      const slotPos = bus.fxSlotIds.indexOf(slotId);
      if (slotPos < 0) return;
      const handle = bus.fxChain[slotPos];
      if (!handle) return;
      const paramObj = handle.primaryNode[paramPath];
      if (paramObj && typeof paramObj === "object" && "value" in paramObj) {
        applyParam(
          paramObj as {
            value: number;
            setValueAtTime?: (v: number, t: number) => unknown;
            linearRampToValueAtTime?: (v: number, t: number) => unknown;
          },
          value,
          rampToValue,
        );
      }
    }
  }

  cancelAutomationSchedules(): void {
    if (typeof window === "undefined") return;
    for (const bus of this.buses.values()) {
      try {
        bus.fader.gain.cancelScheduledValues(0);
        bus.panner.pan.cancelScheduledValues(0);
        bus.widener.width.cancelScheduledValues(0);
      } catch {
        // Ignore in mocked/headless contexts
      }
    }
  }
}

export const mixerGraph = new MixerGraph();
