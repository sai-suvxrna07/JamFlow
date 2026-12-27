import type { Channel, MixerInsert } from "../api";
import type { ScheduledNoteEvent } from "./scheduler";

export const DARK_CUTOFF_MIN_HZ = 400;
export const DARK_CUTOFF_MAX_HZ = 12000;
export const DARK_REVERB_DAMP_MIN_HZ = 1000;
export const DARK_REVERB_DAMP_MAX_HZ = 4000;

export type DarkSweepPreset = "manual" | "underwater-drop" | "breathing";

export interface ChannelDarkTone {
  filterEnabled: boolean;
  filterCutoffHz: number;
  subMix: number;
  halfTimeMix: number;
  lofi: number;
}

export interface MasterDarkTone {
  enabled: boolean;
  cutoffHz: number;
  lfoEnabled: boolean;
  lfoRateHz: number;
  lfoDepthHz: number;
  lowMidDb: number;
  lofi: number;
  reverbDampHz: number;
  reverbSend: number;
  sweepPreset: DarkSweepPreset;
}

export const DEFAULT_CHANNEL_DARK: ChannelDarkTone = {
  filterEnabled: false,
  filterCutoffHz: 8000,
  subMix: 0,
  halfTimeMix: 0,
  lofi: 0,
};

export const DEFAULT_MASTER_DARK: MasterDarkTone = {
  enabled: false,
  cutoffHz: 12000,
  lfoEnabled: false,
  lfoRateHz: 0.18,
  lfoDepthHz: 180,
  lowMidDb: 0,
  lofi: 0,
  reverbDampHz: 2600,
  reverbSend: 0,
  sweepPreset: "manual",
};

export const DARK_MODE_MASTER: MasterDarkTone = {
  enabled: true,
  cutoffHz: 720,
  lfoEnabled: true,
  lfoRateHz: 0.16,
  lfoDepthHz: 220,
  lowMidDb: 3.5,
  lofi: 0.28,
  reverbDampHz: 1600,
  reverbSend: 0.32,
  sweepPreset: "underwater-drop",
};

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function num(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

export function readChannelDarkTone(
  channel: Pick<Channel, "instrument_json" | "kind">,
): ChannelDarkTone {
  const raw = channel.instrument_json?.darkTone;
  const src = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  return {
    filterEnabled: Boolean(src.filterEnabled),
    filterCutoffHz: clamp(num(src.filterCutoffHz, DEFAULT_CHANNEL_DARK.filterCutoffHz), 200, 14000),
    subMix: clamp(num(src.subMix, 0), 0, 1),
    halfTimeMix: clamp(num(src.halfTimeMix, 0), 0, 1),
    lofi: clamp(num(src.lofi, 0), 0, 1),
  };
}

export function channelDarkSignature(channel: Pick<Channel, "instrument_json" | "kind">): string {
  const dark = readChannelDarkTone(channel);
  return [
    dark.filterEnabled ? 1 : 0,
    Math.round(dark.filterCutoffHz),
    dark.subMix.toFixed(2),
    dark.lofi.toFixed(2),
  ].join(":");
}

export function readMasterDarkTone(inserts: MixerInsert[]): MasterDarkTone {
  const master = inserts.find((ins) => ins.insert_index === 0);
  const slot = master?.effects_json.find((fx) => fx.type === "darktone" && fx.enabled);
  if (!slot) return { ...DEFAULT_MASTER_DARK };
  const p = slot.params ?? {};
  const preset = p.sweepPreset;
  return {
    enabled: true,
    cutoffHz: clamp(
      num(p.cutoffHz, DARK_MODE_MASTER.cutoffHz),
      DARK_CUTOFF_MIN_HZ,
      DARK_CUTOFF_MAX_HZ,
    ),
    lfoEnabled: Boolean(p.lfoEnabled),
    lfoRateHz: clamp(num(p.lfoRateHz, 0.16), 0.04, 2),
    lfoDepthHz: clamp(num(p.lfoDepthHz, 180), 0, 1200),
    lowMidDb: clamp(num(p.lowMidDb, 0), 0, 8),
    lofi: clamp(num(p.lofi, slot.wet), 0, 1),
    reverbDampHz: clamp(
      num(p.reverbDampHz, 1600),
      DARK_REVERB_DAMP_MIN_HZ,
      DARK_REVERB_DAMP_MAX_HZ,
    ),
    reverbSend: clamp(num(p.reverbSend, 0.28), 0, 1),
    sweepPreset:
      preset === "underwater-drop" || preset === "breathing" || preset === "manual"
        ? preset
        : "manual",
  };
}

export function masterDarkParams(settings: MasterDarkTone): Record<string, number | string> {
  return {
    cutoffHz: settings.cutoffHz,
    lfoEnabled: settings.lfoEnabled ? 1 : 0,
    lfoRateHz: settings.lfoRateHz,
    lfoDepthHz: settings.lfoDepthHz,
    lowMidDb: settings.lowMidDb,
    lofi: settings.lofi,
    reverbDampHz: settings.reverbDampHz,
    reverbSend: settings.reverbSend,
    sweepPreset: settings.sweepPreset,
  };
}

/** Half-time layer: stretch starts and durations, drop an octave, keep events inside the loop. */
export function expandSubOctaveEvents(
  events: ScheduledNoteEvent[],
  channels: Channel[],
): ScheduledNoteEvent[] {
  const byId = new Map(channels.map((ch) => [ch.id, ch]));
  const extra: ScheduledNoteEvent[] = [];
  for (const ev of events) {
    const channel = byId.get(ev.channelId);
    if (!channel || channel.kind === "sampler" || channel.kind === "drum_kit") continue;
    const mix = readChannelDarkTone(channel).subMix;
    if (mix <= 0.01) continue;
    extra.push({
      ...ev,
      pitch: Math.max(0, ev.pitch - 12),
      velocity: ev.velocity * mix,
    });
  }
  return extra.length === 0 ? events : [...events, ...extra];
}

export function expandHalfTimeEvents(
  events: ScheduledNoteEvent[],
  channels: Channel[],
  loopBeats: number,
): ScheduledNoteEvent[] {
  const byId = new Map(channels.map((ch) => [ch.id, ch]));
  const extra: ScheduledNoteEvent[] = [];
  const span = Math.max(1, loopBeats);
  for (const ev of events) {
    const channel = byId.get(ev.channelId);
    if (!channel) continue;
    if (channel.kind === "sampler" || channel.kind === "drum_kit") continue;
    const mix = readChannelDarkTone(channel).halfTimeMix;
    if (mix <= 0.01) continue;
    const beat = ev.beat * 2;
    if (beat >= span) continue;
    extra.push({
      ...ev,
      beat,
      durationBeats: Math.max(0.25, ev.durationBeats * 2),
      pitch: Math.max(0, ev.pitch - 12),
      velocity: ev.velocity * mix,
    });
  }
  return extra.length === 0 ? events : [...events, ...extra];
}

export function sweepPoints(
  preset: DarkSweepPreset,
  lengthBeats: number,
): Array<{ beat: number; value: number }> {
  const end = Math.max(4, lengthBeats);
  if (preset === "underwater-drop") {
    const dropAt = Math.max(2, end * 0.5);
    return [
      { beat: 0, value: 520 },
      { beat: dropAt, value: 780 },
      { beat: Math.min(end, dropAt + 0.5), value: 8600 },
      { beat: end, value: 9200 },
    ];
  }
  if (preset === "breathing") {
    const points: Array<{ beat: number; value: number }> = [];
    const steps = 8;
    for (let i = 0; i <= steps; i += 1) {
      const beat = (end * i) / steps;
      const value = i % 2 === 0 ? 640 : 1450;
      points.push({ beat, value });
    }
    return points;
  }
  return [
    { beat: 0, value: 720 },
    { beat: end, value: 720 },
  ];
}
