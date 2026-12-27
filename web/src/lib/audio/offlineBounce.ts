import * as Tone from "tone";

import type { AutomationClip, Channel, MixerInsert, Pattern, PlaylistLane } from "../api";
import { compileSongAutomationEvents, resolveAutomatedParamAtBeat } from "./automationScheduler";
import {
  expandHalfTimeEvents,
  expandSubOctaveEvents,
  readChannelDarkTone,
  readMasterDarkTone,
} from "./darkTone";
import { getChannelPreset } from "./presets";
import { createMasterWarmthChain, fallbackSynthCutoffHz } from "./warmth";
import {
  compilePatternSchedule,
  compileSongSchedule,
  type ScheduledNoteEvent,
  stepCountToBeats,
} from "./scheduler";

/** One-pole low-pass so software bounces share the live master's warmer top end. */
function applyWarmTopEnd(samples: Float32Array, sampleRate: number, cutoffHz = 9000): void {
  const rc = 1 / (2 * Math.PI * cutoffHz);
  const dt = 1 / Math.max(1, sampleRate);
  const alpha = dt / (rc + dt);
  let y = 0;
  for (let i = 0; i < samples.length; i++) {
    y += alpha * ((samples[i] ?? 0) - y);
    samples[i] = y;
  }
}

/**
 * Encodes stereo Float32 PCM channels (-1..+1) into a standard 16-bit signed PCM RIFF/WAVE file.
 */
export function encodeWav16Bit(
  left: Float32Array,
  right: Float32Array,
  sampleRate: number,
): Uint8Array {
  const numFrames = Math.min(left.length, right.length);
  const numChannels = 2;
  const bytesPerSample = 2;
  const blockAlign = numChannels * bytesPerSample;
  const byteRate = sampleRate * blockAlign;
  const dataSize = numFrames * blockAlign;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeAscii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) {
      view.setUint8(offset + i, text.charCodeAt(i));
    }
  };

  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true); // PCM fmt chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, byteRate, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(36, "data");
  view.setUint32(40, dataSize, true);

  let pos = 44;
  for (let i = 0; i < numFrames; i++) {
    const l = Math.max(-1, Math.min(1, left[i] ?? 0));
    const r = Math.max(-1, Math.min(1, right[i] ?? 0));
    view.setInt16(pos, l < 0 ? Math.round(l * 0x8000) : Math.round(l * 0x7fff), true);
    pos += 2;
    view.setInt16(pos, r < 0 ? Math.round(r * 0x8000) : Math.round(r * 0x7fff), true);
    pos += 2;
  }

  return new Uint8Array(buffer);
}

export interface ParsedWavHeader {
  riff: string;
  wave: string;
  channels: number;
  sampleRate: number;
  bitsPerSample: number;
  dataBytes: number;
  durationSec: number;
  hasNonZeroAudio: boolean;
}

export function inspectWavBytes(bytes: Uint8Array): ParsedWavHeader {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const ascii = (o: number, n: number) => String.fromCharCode(...Array.from(bytes.slice(o, o + n)));
  const channels = view.getUint16(22, true);
  const sampleRate = view.getUint32(24, true);
  const bitsPerSample = view.getUint16(34, true);
  const dataBytes = view.getUint32(40, true);
  const bytesPerFrame = channels * (bitsPerSample / 8);
  const durationSec =
    bytesPerFrame > 0 && sampleRate > 0 ? dataBytes / bytesPerFrame / sampleRate : 0;

  let hasNonZeroAudio = false;
  for (let i = 44; i + 1 < bytes.length; i += 2) {
    if (view.getInt16(i, true) !== 0) {
      hasNonZeroAudio = true;
      break;
    }
  }
  return {
    riff: ascii(0, 4),
    wave: ascii(8, 4),
    channels,
    sampleRate,
    bitsPerSample,
    dataBytes,
    durationSec,
    hasNonZeroAudio,
  };
}

function midiToFreq(pitch: number): number {
  return 440 * Math.pow(2, (pitch - 69) / 12);
}

/**
 * Deterministic software stereo PCM synthesizer used as an instant fallback
 * if WebAudio OfflineAudioContext is unavailable or yields silence in headless environments.
 */
export function synthesizeEventsToStereoPcm(
  events: ScheduledNoteEvent[],
  channels: Channel[],
  mixerInserts: MixerInsert[],
  bpm: number,
  durationSec: number,
  sampleRate = 44100,
  playlistLanes: PlaylistLane[] = [],
  automationClips: AutomationClip[] = [],
): { left: Float32Array; right: Float32Array } {
  const totalFrames = Math.max(1, Math.round(durationSec * sampleRate));
  const left = new Float32Array(totalFrames);
  const right = new Float32Array(totalFrames);

  const channelMap = new Map(channels.map((c) => [c.id, c]));
  const insertMap = new Map(mixerInserts.map((ins) => [ins.insert_index, ins]));
  const master = insertMap.get(0);
  const baseMasterGain = master && !master.muted ? master.volume : master ? 0 : 0.9;
  const secPerBeat = 60 / Math.max(20, bpm);

  for (const ev of events) {
    const ch = channelMap.get(ev.channelId);
    const ins = ch ? insertMap.get(ch.mixer_insert_index) : undefined;
    if (ins?.muted) continue;

    const autoMasterVol = resolveAutomatedParamAtBeat(
      playlistLanes,
      automationClips,
      "master",
      "0",
      "volume",
      ev.beat,
    );
    const autoInsVol = ch
      ? resolveAutomatedParamAtBeat(
          playlistLanes,
          automationClips,
          "mixer_insert",
          String(ch.mixer_insert_index),
          "volume",
          ev.beat,
        )
      : null;
    const autoChVol = ch
      ? resolveAutomatedParamAtBeat(
          playlistLanes,
          automationClips,
          "channel",
          ch.id,
          "volume",
          ev.beat,
        )
      : null;
    const autoInsPan = ch
      ? resolveAutomatedParamAtBeat(
          playlistLanes,
          automationClips,
          "mixer_insert",
          String(ch.mixer_insert_index),
          "pan",
          ev.beat,
        )
      : null;
    const autoChPan = ch
      ? resolveAutomatedParamAtBeat(
          playlistLanes,
          automationClips,
          "channel",
          ch.id,
          "pan",
          ev.beat,
        )
      : null;

    const masterGain = autoMasterVol !== null ? autoMasterVol : baseMasterGain;
    const chVol = autoChVol !== null ? autoChVol : (ch?.volume ?? 0.8);
    const insVol = autoInsVol !== null ? autoInsVol : (ins?.volume ?? 0.85);
    const gain = chVol * insVol * masterGain * ev.velocity * 0.25;
    if (gain <= 0.0001) continue;

    const pan = Math.max(
      -1,
      Math.min(1, (autoChPan ?? ch?.pan ?? 0) + (autoInsPan ?? ins?.pan ?? 0)),
    );
    const gainL = gain * Math.cos(((pan + 1) * Math.PI) / 4);
    const gainR = gain * Math.sin(((pan + 1) * Math.PI) / 4);

    const startFrame = Math.max(0, Math.round(ev.beat * secPerBeat * sampleRate));
    const durFrames = Math.max(64, Math.round(ev.durationBeats * secPerBeat * sampleRate));
    const endFrame = Math.min(totalFrames, startFrame + durFrames);
    const freq = midiToFreq(ev.pitch);
    const preset = ch ? getChannelPreset(ch) : null;
    const isPerc =
      ch?.kind === "sampler" ||
      ch?.kind === "drum_kit" ||
      preset?.category === "drums_perc" ||
      preset?.category === "fx_textures";
    const isSub = preset?.category === "bass_808";
    const isPadOrStrings =
      preset?.category === "strings_orchestral" || Boolean(preset?.id.includes("pad"));

    for (let f = startFrame; f < endFrame; f++) {
      const t = (f - startFrame) / sampleRate;
      const env = isPerc
        ? Math.exp(-t * 14)
        : isPadOrStrings
          ? Math.min(1, t / 0.08) * Math.min(1, (endFrame - f) / (sampleRate * 0.04 + 1))
          : Math.min(1, t / 0.01) * Math.min(1, (endFrame - f) / (sampleRate * 0.02 + 1));
      const darkCh = ch ? readChannelDarkTone(ch) : null;
      const sample = isPerc
        ? Math.sin(2 * Math.PI * (freq * 0.35 * Math.exp(-t * 10) + 45) * t) * env
        : isSub
          ? (Math.sin(2 * Math.PI * freq * t) * 0.85 + Math.sin(4 * Math.PI * freq * t) * 0.15) *
            env
          : (Math.sin(2 * Math.PI * freq * t) * 0.65 +
              Math.sin(4 * Math.PI * freq * t) * 0.25 +
              Math.sin(6 * Math.PI * freq * t) * 0.1) *
            env;
      const subSample =
        darkCh && darkCh.subMix > 0.01 && !isPerc
          ? Math.sin(2 * Math.PI * (freq * 0.5) * t) * env * darkCh.subMix * 0.7
          : 0;
      const voiced = sample + subSample;
      left[f] = (left[f] ?? 0) + voiced * gainL;
      right[f] = (right[f] ?? 0) + voiced * gainR;
    }
  }

  // Soft clip limiter to prevent harsh digital clipping
  for (let i = 0; i < totalFrames; i++) {
    left[i] = Math.tanh(left[i] ?? 0);
    right[i] = Math.tanh(right[i] ?? 0);
  }
  applyWarmTopEnd(left, sampleRate);
  applyWarmTopEnd(right, sampleRate);
  const dark = readMasterDarkTone(mixerInserts);
  if (dark.enabled) {
    applyWarmTopEnd(left, sampleRate, dark.cutoffHz);
    applyWarmTopEnd(right, sampleRate, dark.cutoffHz);
  }
  return { left, right };
}

export interface BounceWavOptions {
  mode: "pat" | "song";
  bpm: number;
  swing: number;
  channels: Channel[];
  patterns: Pattern[];
  activePattern: Pattern | null;
  playlistLanes: PlaylistLane[];
  mixerInserts: MixerInsert[];
  automationClips?: AutomationClip[];
  sampleRate?: number;
}

export async function renderDawToWavBytes(options: BounceWavOptions): Promise<Uint8Array> {
  const sampleRate = options.sampleRate ?? 44100;
  const secPerBeat = 60 / Math.max(20, options.bpm);

  let events: ScheduledNoteEvent[] = [];
  let totalBeats = 4;

  if (options.mode === "pat" && options.activePattern) {
    events = compilePatternSchedule(options.activePattern, options.channels, options.swing);
    totalBeats = Math.max(
      4,
      options.activePattern.length_beats || stepCountToBeats(options.activePattern.step_count),
    );
  } else {
    const song = compileSongSchedule(
      options.playlistLanes,
      options.patterns,
      options.channels,
      options.swing,
    );
    events = song.notes;
    totalBeats = song.totalBeats;
    if (events.length === 0 && options.activePattern) {
      events = compilePatternSchedule(options.activePattern, options.channels, options.swing);
      totalBeats = Math.max(
        4,
        options.activePattern.length_beats || stepCountToBeats(options.activePattern.step_count),
      );
    }
  }

  const baseEvents = events;
  events = [
    ...expandSubOctaveEvents(baseEvents, options.channels),
    ...expandHalfTimeEvents(baseEvents, options.channels, totalBeats).filter(
      (ev) => !baseEvents.includes(ev),
    ),
  ];
  const durationSec = Math.min(180, Math.max(1, totalBeats * secPerBeat + 0.35));

  // Attempt Tone.Offline rendering first in real browser environments
  if (typeof window !== "undefined" && typeof OfflineAudioContext !== "undefined") {
    try {
      const channelMap = new Map(options.channels.map((c) => [c.id, c]));
      const insertMap = new Map(options.mixerInserts.map((ins) => [ins.insert_index, ins]));
      const master = insertMap.get(0);
      const masterVol = master && !master.muted ? master.volume : master ? 0 : 0.9;

      const audioBuffer = await Tone.Offline(
        ({ transport }) => {
          const warmth = createMasterWarmthChain();
          warmth.output.toDestination();
          const dark = readMasterDarkTone(options.mixerInserts);
          const darkFilter = new Tone.Filter({
            type: "lowpass",
            frequency: dark.enabled ? dark.cutoffHz : 12000,
            rolloff: -24,
            Q: 0.7,
          }).connect(warmth.input);
          const lowMid = new Tone.Filter({
            type: "lowshelf",
            frequency: 320,
            gain: dark.enabled ? dark.lowMidDb : 0,
          }).connect(darkFilter);
          const masterGain = new Tone.Gain(masterVol).connect(lowMid);
          void darkFilter;
          void lowMid;
          const insertGainByIdx = new Map<number, Tone.Gain>();
          const insertPanByIdx = new Map<number, Tone.Panner>();
          const channelGainById = new Map<string, Tone.Gain>();
          const channelPanById = new Map<string, Tone.Panner>();
          const synthByCh = new Map<string, Tone.PolySynth>();

          for (const ch of options.channels) {
            const ins = insertMap.get(ch.mixer_insert_index);
            if (ins?.muted) continue;
            let insGain = insertGainByIdx.get(ch.mixer_insert_index);
            let insPan = insertPanByIdx.get(ch.mixer_insert_index);
            if (!insGain || !insPan) {
              insPan = new Tone.Panner(Math.max(-1, Math.min(1, ins?.pan ?? 0))).connect(
                masterGain,
              );
              insGain = new Tone.Gain(ins?.volume ?? 0.85).connect(insPan);
              insertGainByIdx.set(ch.mixer_insert_index, insGain);
              insertPanByIdx.set(ch.mixer_insert_index, insPan);
            }
            const chPan = new Tone.Panner(Math.max(-1, Math.min(1, ch.pan))).connect(insGain);
            const chGain = new Tone.Gain(ch.volume).connect(chPan);
            channelPanById.set(ch.id, chPan);
            channelGainById.set(ch.id, chGain);
            const preset = getChannelPreset(ch);
            const waveform =
              typeof ch.instrument_json?.waveform === "string" ? ch.instrument_json.waveform : null;
            const oscType =
              preset?.category === "bass_808"
                ? "sine"
                : preset?.category === "pianos_keys"
                  ? "triangle"
                  : waveform === "sine" ||
                      waveform === "triangle" ||
                      waveform === "sawtooth" ||
                      waveform === "square"
                    ? waveform
                    : ch.kind === "synth"
                      ? "triangle"
                      : "triangle";
            const isPercussive =
              ch.kind === "sampler" || ch.kind === "drum_kit" || preset?.category === "drums_perc";
            const isSlow =
              preset?.category === "strings_orchestral" || Boolean(preset?.id.includes("pad"));
            const tone = new Tone.Filter({
              type: "lowpass",
              frequency: isPercussive ? 7200 : fallbackSynthCutoffHz(oscType),
              Q: 0.75,
              rolloff: -12,
            }).connect(chGain);
            const synth = new Tone.PolySynth(Tone.Synth, {
              oscillator: { type: oscType },
              envelope: {
                attack: isPercussive ? 0.003 : isSlow ? 0.12 : 0.028,
                decay: isPercussive ? 0.14 : 0.28,
                sustain: isPercussive ? 0.05 : isSlow ? 0.75 : 0.42,
                release: isSlow ? 0.5 : 0.32,
              },
            }).connect(tone);
            synthByCh.set(ch.id, synth);
          }

          transport.bpm.value = options.bpm;

          // Schedule automation ramps inside Tone.Offline for accurate WAV bounce
          const autoClips = options.automationClips ?? [];
          if (autoClips.length > 0 && options.mode === "song") {
            const autoEvents = compileSongAutomationEvents(
              options.playlistLanes,
              autoClips,
              0,
              totalBeats,
            );
            for (const aev of autoEvents) {
              const tSec = aev.beat * secPerBeat;
              const rampSec =
                aev.rampToBeat !== undefined
                  ? Math.max(0, (aev.rampToBeat - aev.beat) * secPerBeat)
                  : 0;
              transport.schedule((time) => {
                let param: {
                  setValueAtTime: (v: number, t: number) => unknown;
                  linearRampToValueAtTime: (v: number, t: number) => unknown;
                } | null = null;
                if (aev.targetType === "master" && aev.paramPath === "volume") {
                  param = masterGain.gain;
                } else if (
                  aev.targetType === "master" &&
                  (aev.paramPath === "filterCutoff" || aev.paramPath === "cutoffHz")
                ) {
                  param = darkFilter.frequency;
                } else if (aev.targetType === "mixer_insert") {
                  const idx = Number.parseInt(aev.targetId, 10);
                  if (aev.paramPath === "volume") param = insertGainByIdx.get(idx)?.gain ?? null;
                  if (aev.paramPath === "pan") param = insertPanByIdx.get(idx)?.pan ?? null;
                } else if (aev.targetType === "channel") {
                  if (aev.paramPath === "volume") {
                    param = channelGainById.get(aev.targetId)?.gain ?? null;
                  }
                  if (aev.paramPath === "pan") {
                    param = channelPanById.get(aev.targetId)?.pan ?? null;
                  }
                }
                if (param) {
                  try {
                    param.setValueAtTime(aev.value, time);
                    if (rampSec > 0.002 && aev.rampToValue !== undefined) {
                      param.linearRampToValueAtTime(aev.rampToValue, time + rampSec);
                    }
                  } catch {
                    // ignore out-of-range automation ramp in offline context
                  }
                }
              }, tSec);
            }
          }

          for (const ev of events) {
            const synth = synthByCh.get(ev.channelId);
            if (!synth) continue;
            const timeSec = ev.beat * secPerBeat;
            const durSec = Math.max(0.04, ev.durationBeats * secPerBeat);
            const freq = midiToFreq(ev.pitch);
            transport.schedule((time) => {
              synth.triggerAttackRelease(freq, durSec, time, ev.velocity);
            }, timeSec);
          }
          transport.start(0);
        },
        durationSec,
        2,
        sampleRate,
      );

      const left = audioBuffer.getChannelData(0);
      const right = audioBuffer.numberOfChannels > 1 ? audioBuffer.getChannelData(1) : left;
      const wav = encodeWav16Bit(left, right, audioBuffer.sampleRate);
      if (events.length === 0 || inspectWavBytes(wav).hasNonZeroAudio) {
        return wav;
      }
      // If Tone.Offline produced silence despite active events (e.g., restricted headless context),
      // fall through to deterministic PCM synthesis.
      void channelMap;
    } catch {
      // Fall through to deterministic software PCM renderer
    }
  }

  const { left, right } = synthesizeEventsToStereoPcm(
    events,
    options.channels,
    options.mixerInserts,
    options.bpm,
    durationSec,
    sampleRate,
    options.playlistLanes,
    options.automationClips ?? [],
  );
  return encodeWav16Bit(left, right, sampleRate);
}

export async function downloadDawWav(
  projectTitle: string,
  options: BounceWavOptions,
): Promise<Uint8Array> {
  const bytes = await renderDawToWavBytes(options);
  const safeName =
    projectTitle
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "musico-mix";

  const copy = new Uint8Array(bytes.length);
  copy.set(bytes);
  const blob = new Blob([copy.buffer], { type: "audio/wav" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${safeName}.wav`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
  return bytes;
}
