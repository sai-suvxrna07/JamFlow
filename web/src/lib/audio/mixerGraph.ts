import * as Tone from "tone";

import type { MixerEffectSlot, MixerEffectType, MixerInsert, MixerSendRoute } from "../api";
import { SILENT_METER, StereoMeterTap, type StereoMeterReading } from "./meterWorklet";

export const MAX_FX_SLOTS = 6;

export interface FxParamSpec {
  key: string;
  label: string;
  min: number;
  max: number;
  step: number;
  defaultValue: number;
  unit?: string;
}

export interface FxCatalogEntry {
  type: MixerEffectType;
  label: string;
  defaultWet: number;
  defaultParams: Record<string, number | string>;
  paramSpecs: FxParamSpec[];
}

export const FX_CATALOG: FxCatalogEntry[] = [
  {
    type: "eq3",
    label: "3-Band EQ",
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
    defaultWet: 1,
    defaultParams: { frequency: 2400, Q: 1.2, filterType: "lowpass" },
    paramSpecs: [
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
    type: "compressor",
    label: "Compressor",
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
    type: "reverb",
    label: "Reverb",
    defaultWet: 0.35,
    defaultParams: { roomSize: 0.72, dampening: 3200 },
    paramSpecs: [
      { key: "roomSize", label: "Size", min: 0.05, max: 0.98, step: 0.02, defaultValue: 0.72 },
      {
        key: "dampening",
        label: "Damp",
        min: 400,
        max: 10000,
        step: 100,
        defaultValue: 3200,
        unit: "Hz",
      },
    ],
  },
  {
    type: "delay",
    label: "Stereo Delay",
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
  {
    type: "chorus",
    label: "Chorus",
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
    type: "distortion",
    label: "Saturation",
    defaultWet: 0.35,
    defaultParams: { distortion: 0.35 },
    paramSpecs: [
      { key: "distortion", label: "Drive", min: 0, max: 1, step: 0.02, defaultValue: 0.35 },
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

interface InsertBusNodes {
  input: Tone.Gain;
  fxChain: Tone.ToneAudioNode[];
  fxSlotIds: string[];
  fxSignature: string;
  widener: Tone.StereoWidener;
  panner: Tone.Panner;
  fader: Tone.Gain;
  sendGains: Map<number, Tone.Gain>;
  meterTap: StereoMeterTap;
}

function buildFxSignature(slots: MixerEffectSlot[]): string {
  return slots.map((s) => `${s.id}:${s.type}:${s.enabled ? 1 : 0}`).join("|");
}

function createToneEffectNode(slot: MixerEffectSlot): Tone.ToneAudioNode {
  const p = slot.params ?? {};
  switch (slot.type) {
    case "eq3":
      return new Tone.EQ3({
        low: Number(p.low ?? 0),
        mid: Number(p.mid ?? 0),
        high: Number(p.high ?? 0),
      });
    case "filter":
      return new Tone.Filter({
        frequency: Math.max(40, Math.min(18000, Number(p.frequency ?? 2400))),
        Q: Math.max(0.2, Math.min(18, Number(p.Q ?? 1.2))),
        type: (String(p.filterType ?? "lowpass") as BiquadFilterType) || "lowpass",
      });
    case "compressor":
      return new Tone.Compressor({
        threshold: Math.max(-60, Math.min(0, Number(p.threshold ?? -18))),
        ratio: Math.max(1, Math.min(20, Number(p.ratio ?? 4))),
        attack: Math.max(0.001, Math.min(1, Number(p.attack ?? 0.01))),
        release: Math.max(0.01, Math.min(1, Number(p.release ?? 0.18))),
      });
    case "limiter":
      return new Tone.Limiter(Math.max(-24, Math.min(0, Number(p.threshold ?? -1))));
    case "reverb":
      return new Tone.JCReverb({
        roomSize: Math.max(0.05, Math.min(0.95, Number(p.roomSize ?? 0.72))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
    case "delay":
      return new Tone.FeedbackDelay({
        delayTime: Math.max(0.02, Math.min(1, Number(p.delayTime ?? 0.25))),
        feedback: Math.max(0, Math.min(0.9, Number(p.feedback ?? 0.35))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
    case "chorus": {
      const chorus = new Tone.Chorus({
        frequency: Math.max(0.1, Math.min(10, Number(p.frequency ?? 2.2))),
        depth: Math.max(0, Math.min(1, Number(p.depth ?? 0.65))),
        delayTime: Math.max(1, Math.min(12, Number(p.delayTime ?? 3.5))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
      chorus.start();
      return chorus;
    }
    case "distortion":
      return new Tone.Distortion({
        distortion: Math.max(0, Math.min(1, Number(p.distortion ?? 0.35))),
        wet: Math.max(0, Math.min(1, slot.wet)),
      });
  }
}

function updateToneEffectParams(node: Tone.ToneAudioNode, slot: MixerEffectSlot): void {
  const p = slot.params ?? {};
  try {
    if (slot.type === "eq3" && node instanceof Tone.EQ3) {
      node.low.value = Number(p.low ?? 0);
      node.mid.value = Number(p.mid ?? 0);
      node.high.value = Number(p.high ?? 0);
    } else if (slot.type === "filter" && node instanceof Tone.Filter) {
      node.frequency.value = Math.max(40, Math.min(18000, Number(p.frequency ?? 2400)));
      node.Q.value = Math.max(0.2, Math.min(18, Number(p.Q ?? 1.2)));
    } else if (slot.type === "compressor" && node instanceof Tone.Compressor) {
      node.threshold.value = Math.max(-60, Math.min(0, Number(p.threshold ?? -18)));
      node.ratio.value = Math.max(1, Math.min(20, Number(p.ratio ?? 4)));
    } else if (slot.type === "limiter" && node instanceof Tone.Limiter) {
      node.threshold.value = Math.max(-24, Math.min(0, Number(p.threshold ?? -1)));
    } else if (slot.type === "reverb" && node instanceof Tone.JCReverb) {
      node.roomSize.value = Math.max(0.05, Math.min(0.95, Number(p.roomSize ?? 0.72)));
      node.wet.value = Math.max(0, Math.min(1, slot.wet));
    } else if (slot.type === "delay" && node instanceof Tone.FeedbackDelay) {
      node.delayTime.value = Math.max(0.02, Math.min(1, Number(p.delayTime ?? 0.25)));
      node.feedback.value = Math.max(0, Math.min(0.9, Number(p.feedback ?? 0.35)));
      node.wet.value = Math.max(0, Math.min(1, slot.wet));
    } else if (slot.type === "chorus" && node instanceof Tone.Chorus) {
      node.depth = Math.max(0, Math.min(1, Number(p.depth ?? 0.65)));
      node.wet.value = Math.max(0, Math.min(1, slot.wet));
    } else if (slot.type === "distortion" && node instanceof Tone.Distortion) {
      node.distortion = Math.max(0, Math.min(1, Number(p.distortion ?? 0.35)));
      node.wet.value = Math.max(0, Math.min(1, slot.wet));
    }
  } catch {
    // Ignore transient AudioParam bounds in headless browsers
  }
}

export class MixerGraph {
  private readonly buses = new Map<number, InsertBusNodes>();
  private masterSafetyLimiter: Tone.Limiter | null = null;
  private initialized = false;

  private ensureInitialized(): void {
    if (this.initialized || typeof window === "undefined") return;
    this.initialized = true;
    this.masterSafetyLimiter = new Tone.Limiter(-0.3).toDestination();
    for (let i = 0; i <= 16; i++) {
      this.createBus(i);
    }
  }

  private createBus(insertIndex: number): InsertBusNodes {
    const input = new Tone.Gain(1);
    const widener = new Tone.StereoWidener(0.5); // 0.5 = normal 1.0 stereo width
    const panner = new Tone.Panner(0);
    const fader = new Tone.Gain(0.85);

    input.connect(widener);
    widener.connect(panner);
    panner.connect(fader);

    if (insertIndex === 0) {
      fader.connect(this.masterSafetyLimiter ?? Tone.getDestination());
    } else {
      const master = this.buses.get(0);
      if (master) {
        fader.connect(master.input);
      } else {
        fader.connect(this.masterSafetyLimiter ?? Tone.getDestination());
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
      const enabledSlots = ins.effects_json.filter((s) => s.enabled).slice(0, 6);
      const nextSig = buildFxSignature(enabledSlots);
      if (nextSig !== bus.fxSignature) {
        this.rebuildFxChain(bus, enabledSlots, nextSig);
      } else {
        for (let i = 0; i < enabledSlots.length; i++) {
          const node = bus.fxChain[i];
          const slot = enabledSlots[i];
          if (node && slot) {
            updateToneEffectParams(node, slot);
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
    for (const oldNode of bus.fxChain) {
      try {
        oldNode.disconnect();
        oldNode.dispose();
      } catch {
        // ignore
      }
    }
    bus.fxChain = [];
    bus.fxSlotIds = [];
    bus.fxSignature = signature;

    let cursor: Tone.ToneAudioNode = bus.input;
    for (const slot of enabledSlots) {
      try {
        const fxNode = createToneEffectNode(slot);
        cursor.connect(fxNode);
        cursor = fxNode;
        bus.fxChain.push(fxNode);
        bus.fxSlotIds.push(slot.id);
      } catch {
        // Skip effect if WebAudio node fails in headless environment
      }
    }
    cursor.connect(bus.widener);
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
      const node = bus.fxChain[slotPos];
      if (!node) return;
      const paramObj = (node as unknown as Record<string, unknown>)[paramPath];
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
