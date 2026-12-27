import * as Tone from "tone";

import type { Channel } from "../api";
import {
  type DrumSynthEngineSpec,
  type FxSynthEngineSpec,
  getChannelPreset,
  type InstrumentPreset,
  type ModulationChainSpec,
  type MonoSubEngineSpec,
  type OscWaveSpec,
  type PolyFmEngineSpec,
  type PolyLayeredEngineSpec,
} from "./presets";
import { channelDarkSignature, readChannelDarkTone } from "./darkTone";
import { getChannelRootNote } from "./scheduler";
import { fallbackSynthCutoffHz } from "./warmth";

interface VoiceTriggerFn {
  (pitch: number, durationSec: number, time: number | undefined, velocity: number): void;
}

interface VoiceRecord {
  channelId: string;
  kind: Channel["kind"];
  sampleUrl: string | null;
  waveform: string;
  presetId: string | null;
  mixerInsertIndex: number;
  darkSignature: string;
  trigger: VoiceTriggerFn;
  panner: Tone.Panner;
  gain: Tone.Gain;
  disposables: Array<{ dispose: () => void }>;
}

const MAX_POLYPHONY = 10;

function midiToFreq(midi: number): number {
  return Tone.Frequency(midi, "midi").toFrequency();
}

function midiToNoteName(midi: number): string {
  return Tone.Frequency(midi, "midi").toNote();
}

function semitoneRatio(semitones: number): number {
  return Math.pow(2, semitones / 12);
}

function buildOscillatorOptions(spec: {
  type: OscWaveSpec;
  count?: number;
  spread?: number;
  width?: number;
  partials?: number[];
}): Record<string, unknown> {
  if (spec.type === "custom" && spec.partials && spec.partials.length > 0) {
    return { type: "custom", partials: spec.partials };
  }
  if (spec.type === "pulse") {
    return { type: "pulse", width: spec.width ?? 0.3 };
  }
  if (
    spec.type === "fatsine" ||
    spec.type === "fattriangle" ||
    spec.type === "fatsawtooth" ||
    spec.type === "fatsquare"
  ) {
    return {
      type: spec.type,
      count: spec.count ?? 3,
      spread: spec.spread ?? 20,
    };
  }
  return { type: spec.type };
}

interface BuiltModChain {
  input: Tone.ToneAudioNode;
  velocityFilter: { filter: Tone.Filter; baseFreq: number; boost: number } | null;
  disposables: Array<{ dispose: () => void }>;
}

/**
 * Builds an optional per-instrument tonal shaping chain (highpass, filter, distortion,
 * vibrato, chorus, tremolo, output trim) ending at `destination`.
 */
function buildModulationChain(
  chain: ModulationChainSpec | undefined,
  destination: Tone.ToneAudioNode,
): BuiltModChain {
  const disposables: Array<{ dispose: () => void }> = [];
  const nodes: Tone.ToneAudioNode[] = [];
  let velocityFilter: { filter: Tone.Filter; baseFreq: number; boost: number } | null = null;

  if (chain?.highpassHz && chain.highpassHz > 20) {
    const hp = new Tone.Filter({ type: "highpass", frequency: chain.highpassHz, Q: 0.7 });
    nodes.push(hp);
    disposables.push(hp);
  }

  if (chain?.filter) {
    const flt = new Tone.Filter({
      type: chain.filter.type,
      frequency: chain.filter.frequency,
      Q: chain.filter.Q ?? 1,
    });
    nodes.push(flt);
    disposables.push(flt);
    if (chain.filter.velocityCutoffBoost && chain.filter.velocityCutoffBoost > 0) {
      velocityFilter = {
        filter: flt,
        baseFreq: chain.filter.frequency,
        boost: chain.filter.velocityCutoffBoost,
      };
    }
  }

  if (chain?.distortion && chain.distortion.amount > 0) {
    const dist = new Tone.Distortion({
      distortion: Math.max(0, Math.min(1, chain.distortion.amount)),
      oversample: "2x",
      wet: Math.max(0, Math.min(1, chain.distortion.wet)),
    });
    nodes.push(dist);
    disposables.push(dist);
  }

  if (chain?.vibrato && chain.vibrato.depth > 0) {
    const vib = new Tone.Vibrato({
      frequency: chain.vibrato.frequency,
      depth: Math.max(0, Math.min(0.5, chain.vibrato.depth)),
    });
    nodes.push(vib);
    disposables.push(vib);
  }

  if (chain?.chorus && chain.chorus.wet > 0) {
    const ch = new Tone.Chorus({
      frequency: chain.chorus.frequency,
      delayTime: chain.chorus.delayTime,
      depth: chain.chorus.depth,
      wet: Math.max(0, Math.min(1, chain.chorus.wet)),
    });
    try {
      ch.start();
    } catch {
      // Ignore in restricted contexts
    }
    nodes.push(ch);
    disposables.push(ch);
  }

  if (chain?.tremolo && chain.tremolo.depth > 0) {
    const trem = new Tone.Tremolo({
      frequency: chain.tremolo.frequency,
      depth: Math.max(0, Math.min(1, chain.tremolo.depth)),
      spread: chain.tremolo.spread ?? 120,
      wet: Math.max(0, Math.min(1, chain.tremolo.wet ?? 0.5)),
    });
    try {
      trem.start();
    } catch {
      // Ignore in restricted contexts
    }
    nodes.push(trem);
    disposables.push(trem);
  }

  if (chain?.volumeDb !== undefined && chain.volumeDb !== 0) {
    const vol = new Tone.Volume(chain.volumeDb);
    nodes.push(vol);
    disposables.push(vol);
  }

  if (nodes.length === 0) {
    return { input: destination, velocityFilter: null, disposables };
  }

  for (let i = 0; i < nodes.length - 1; i++) {
    nodes[i]!.connect(nodes[i + 1]!);
  }
  nodes[nodes.length - 1]!.connect(destination);

  return { input: nodes[0]!, velocityFilter, disposables };
}

function applyVelocityBrightness(
  velocityFilter: { filter: Tone.Filter; baseFreq: number; boost: number } | null,
  velocity: number,
  time: number | undefined,
): void {
  if (!velocityFilter) return;
  const targetFreq = Math.max(
    120,
    Math.min(16000, velocityFilter.baseFreq + (velocity - 0.5) * velocityFilter.boost),
  );
  try {
    if (time !== undefined) {
      velocityFilter.filter.frequency.setValueAtTime(targetFreq, time);
    } else {
      velocityFilter.filter.frequency.rampTo(targetFreq, 0.015);
    }
  } catch {
    velocityFilter.filter.frequency.value = targetFreq;
  }
}

interface BuiltPresetVoice {
  trigger: VoiceTriggerFn;
  disposables: Array<{ dispose: () => void }>;
}

function buildPolyLayeredVoice(
  spec: PolyLayeredEngineSpec,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const modChain = buildModulationChain(spec.chain, destination);
  const disposables = [...modChain.disposables];
  const oscOpts = buildOscillatorOptions(spec.oscillator);

  let mainPoly: Tone.PolySynth;
  if (spec.filterEnv) {
    mainPoly = new Tone.PolySynth(Tone.MonoSynth, {
      oscillator: oscOpts as never,
      envelope: spec.envelope,
      filter: {
        type: "lowpass",
        Q: spec.filterEnv.Q ?? 1.5,
        rolloff: -24,
      },
      filterEnvelope: {
        attack: spec.filterEnv.attack,
        decay: spec.filterEnv.decay,
        sustain: spec.filterEnv.sustain,
        release: spec.filterEnv.release,
        baseFrequency: spec.filterEnv.baseFrequency,
        octaves: spec.filterEnv.octaves,
      },
    }).connect(modChain.input);
  } else {
    mainPoly = new Tone.PolySynth(Tone.Synth, {
      oscillator: oscOpts as never,
      envelope: spec.envelope,
    }).connect(modChain.input);
  }
  mainPoly.maxPolyphony = MAX_POLYPHONY;
  disposables.push(mainPoly);

  let layerPoly: Tone.PolySynth | null = null;
  const layerOffset = spec.layer?.detuneSemitones ?? 0;

  if (spec.layer) {
    if (spec.layer.kind === "fm") {
      layerPoly = new Tone.PolySynth(Tone.FMSynth, {
        harmonicity: spec.layer.harmonicity ?? 2,
        modulationIndex: spec.layer.modulationIndex ?? 3,
        envelope: spec.layer.envelope,
        volume: spec.layer.volumeDb,
      }).connect(modChain.input);
    } else {
      layerPoly = new Tone.PolySynth(Tone.Synth, {
        oscillator: buildOscillatorOptions({
          type: spec.layer.oscillatorType ?? "sine",
        }) as never,
        envelope: spec.layer.envelope,
        volume: spec.layer.volumeDb,
      }).connect(modChain.input);
    }
    layerPoly.maxPolyphony = MAX_POLYPHONY;
    disposables.push(layerPoly);
  }

  return {
    disposables,
    trigger: (pitch, durationSec, time, velocity) => {
      applyVelocityBrightness(modChain.velocityFilter, velocity, time);
      mainPoly.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
      if (layerPoly) {
        const layerPitch = Math.max(0, Math.min(127, pitch + layerOffset));
        layerPoly.triggerAttackRelease(midiToFreq(layerPitch), durationSec, time, velocity);
      }
    },
  };
}

function buildPolyFmVoice(
  spec: PolyFmEngineSpec,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const modChain = buildModulationChain(spec.chain, destination);
  const disposables = [...modChain.disposables];

  const fm = new Tone.PolySynth(Tone.FMSynth, {
    harmonicity: spec.harmonicity,
    modulationIndex: spec.modulationIndex,
    oscillator: { type: spec.carrierType },
    modulation: { type: spec.modulatorType },
    envelope: spec.envelope,
    modulationEnvelope: spec.modulationEnvelope,
  }).connect(modChain.input);
  fm.maxPolyphony = MAX_POLYPHONY;
  disposables.push(fm);

  return {
    disposables,
    trigger: (pitch, durationSec, time, velocity) => {
      applyVelocityBrightness(modChain.velocityFilter, velocity, time);
      fm.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
    },
  };
}

function buildMonoSubVoice(
  spec: MonoSubEngineSpec,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const modChain = buildModulationChain(spec.chain, destination);
  const disposables = [...modChain.disposables];

  if (spec.mode === "membrane_808") {
    const membrane = new Tone.MembraneSynth({
      pitchDecay: spec.pitchDecay ?? 0.045,
      octaves: spec.octaves ?? 2.6,
      oscillator: { type: "sine" },
      envelope: spec.envelope,
    }).connect(modChain.input);
    disposables.push(membrane);

    return {
      disposables,
      trigger: (pitch, durationSec, time, velocity) => {
        applyVelocityBrightness(modChain.velocityFilter, velocity, time);
        const holdDur = Math.max(0.18, durationSec);
        membrane.triggerAttackRelease(midiToFreq(pitch), holdDur, time, velocity);
      },
    };
  }

  const oscOpts = buildOscillatorOptions({
    type: spec.oscillatorType ?? "triangle",
    count: spec.oscCount,
    spread: spec.oscSpread,
  });

  if (spec.mode === "poly_mono") {
    const poly = new Tone.PolySynth(Tone.MonoSynth, {
      oscillator: oscOpts as never,
      envelope: spec.envelope,
      filter: {
        type: spec.filter?.type ?? "lowpass",
        Q: spec.filter?.Q ?? 1.5,
        rolloff: spec.filter?.rolloff ?? -24,
      },
      filterEnvelope: spec.filterEnvelope ?? {
        attack: 0.004,
        decay: 0.2,
        sustain: 0.2,
        release: 0.15,
        baseFrequency: 180,
        octaves: 2.5,
      },
    }).connect(modChain.input);
    poly.maxPolyphony = 6;
    disposables.push(poly);

    return {
      disposables,
      trigger: (pitch, durationSec, time, velocity) => {
        applyVelocityBrightness(modChain.velocityFilter, velocity, time);
        poly.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
      },
    };
  }

  const mono = new Tone.MonoSynth({
    oscillator: oscOpts as never,
    portamento: spec.portamento ?? 0,
    envelope: spec.envelope,
    filter: {
      type: spec.filter?.type ?? "lowpass",
      Q: spec.filter?.Q ?? 1.5,
      rolloff: spec.filter?.rolloff ?? -24,
    },
    filterEnvelope: spec.filterEnvelope ?? {
      attack: 0.005,
      decay: 0.2,
      sustain: 0.3,
      release: 0.2,
      baseFrequency: 160,
      octaves: 2.0,
    },
  }).connect(modChain.input);
  disposables.push(mono);

  return {
    disposables,
    trigger: (pitch, durationSec, time, velocity) => {
      applyVelocityBrightness(modChain.velocityFilter, velocity, time);
      mono.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
    },
  };
}

function buildDrumSynthVoice(
  spec: DrumSynthEngineSpec,
  rootNote: number,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const modChain = buildModulationChain(spec.chain, destination);
  const disposables = [...modChain.disposables];

  if (spec.drumType === "hat") {
    const metal = new Tone.MetalSynth({
      harmonicity: spec.metalHarmonicity ?? 5.1,
      modulationIndex: spec.metalModIndex ?? 32,
      resonance: spec.metalResonance ?? 4400,
      octaves: spec.metalOctaves ?? 1.5,
      envelope: {
        attack: 0.001,
        decay: spec.toneDecay,
        sustain: 0,
        release: Math.min(0.08, spec.toneDecay * 0.5),
      },
    }).connect(modChain.input);
    disposables.push(metal);

    const noiseFilter = new Tone.Filter({
      type: spec.noiseFilterType ?? "highpass",
      frequency: spec.noiseFilterFreq ?? 7000,
      Q: spec.noiseFilterQ ?? 1.0,
    }).connect(modChain.input);
    const noise = new Tone.NoiseSynth({
      noise: { type: spec.noiseType ?? "white" },
      envelope: {
        attack: 0.001,
        decay: spec.noiseDecay ?? spec.toneDecay,
        sustain: 0,
        release: 0.02,
      },
      volume: spec.noiseLevelDb ?? -6,
    }).connect(noiseFilter);
    disposables.push(noiseFilter, noise);

    return {
      disposables,
      trigger: (pitch, _durationSec, time, velocity) => {
        const freq = Math.max(120, Math.min(2000, spec.baseFreq * semitoneRatio(pitch - rootNote)));
        metal.triggerAttackRelease(freq, spec.toneDecay, time, velocity);
        noise.triggerAttackRelease(spec.noiseDecay ?? spec.toneDecay, time, velocity * 0.85);
      },
    };
  }

  if (spec.drumType === "clap") {
    const clapFilter = new Tone.Filter({
      type: spec.noiseFilterType ?? "bandpass",
      frequency: spec.noiseFilterFreq ?? 1500,
      Q: spec.noiseFilterQ ?? 1.6,
    }).connect(modChain.input);
    const clapNoise = new Tone.NoiseSynth({
      noise: { type: spec.noiseType ?? "white" },
      envelope: {
        attack: 0.002,
        decay: spec.noiseDecay ?? 0.18,
        sustain: 0,
        release: 0.05,
      },
      volume: spec.noiseLevelDb ?? 0,
    }).connect(clapFilter);
    const burstNoise = new Tone.NoiseSynth({
      noise: { type: spec.noiseType ?? "white" },
      envelope: {
        attack: 0.001,
        decay: 0.022,
        sustain: 0,
        release: 0.01,
      },
      volume: (spec.noiseLevelDb ?? 0) - 3,
    }).connect(clapFilter);
    disposables.push(clapFilter, clapNoise, burstNoise);

    return {
      disposables,
      trigger: (pitch, _durationSec, time, velocity) => {
        const shiftedFilter = Math.max(
          400,
          Math.min(6000, (spec.noiseFilterFreq ?? 1500) * semitoneRatio((pitch - rootNote) * 0.5)),
        );
        try {
          clapFilter.frequency.value = shiftedFilter;
        } catch {
          // ignore
        }
        const t0 = time ?? Tone.now();
        burstNoise.triggerAttackRelease(0.018, t0, velocity * 0.75);
        clapNoise.triggerAttackRelease(spec.noiseDecay ?? 0.18, t0 + 0.014, velocity);
      },
    };
  }

  // Kick, snare, rim, conga: tonal membrane body + optional filtered noise transient/rattle
  const body = new Tone.MembraneSynth({
    pitchDecay: spec.pitchDecay ?? 0.03,
    octaves: spec.octaves ?? 4.5,
    oscillator: { type: "sine" },
    envelope: {
      attack: 0.001,
      decay: spec.toneDecay,
      sustain: 0,
      release: Math.min(0.12, spec.toneDecay * 0.45),
    },
  }).connect(modChain.input);
  disposables.push(body);

  let noiseLayer: Tone.NoiseSynth | null = null;
  if (spec.noiseType && spec.noiseDecay) {
    const nFilter = new Tone.Filter({
      type: spec.noiseFilterType ?? "highpass",
      frequency: spec.noiseFilterFreq ?? 1800,
      Q: spec.noiseFilterQ ?? 1.0,
    }).connect(modChain.input);
    noiseLayer = new Tone.NoiseSynth({
      noise: { type: spec.noiseType },
      envelope: {
        attack: 0.001,
        decay: spec.noiseDecay,
        sustain: 0,
        release: Math.min(0.06, spec.noiseDecay * 0.4),
      },
      volume: spec.noiseLevelDb ?? -6,
    }).connect(nFilter);
    disposables.push(nFilter, noiseLayer);
  }

  return {
    disposables,
    trigger: (pitch, _durationSec, time, velocity) => {
      const freq = Math.max(28, Math.min(1800, spec.baseFreq * semitoneRatio(pitch - rootNote)));
      body.triggerAttackRelease(freq, spec.toneDecay, time, velocity);
      if (noiseLayer && spec.noiseDecay) {
        noiseLayer.triggerAttackRelease(spec.noiseDecay, time, velocity);
      }
    },
  };
}

function buildFxSynthVoice(
  spec: FxSynthEngineSpec,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const modChain = buildModulationChain(spec.chain, destination);
  const disposables = [...modChain.disposables];

  if (spec.fxType === "sub_impact") {
    const boom = new Tone.MembraneSynth({
      pitchDecay: 0.14,
      octaves: 3.2,
      oscillator: { type: "sine" },
      envelope: { attack: 0.004, decay: spec.durationSec, sustain: 0.05, release: 0.35 },
    }).connect(modChain.input);
    const washFilter = new Tone.Filter({
      type: "lowpass",
      frequency: 650,
      Q: spec.filterQ,
    }).connect(modChain.input);
    const wash = new Tone.NoiseSynth({
      noise: { type: spec.noiseType },
      envelope: { attack: 0.008, decay: spec.durationSec * 0.85, sustain: 0, release: 0.25 },
      volume: -9,
    }).connect(washFilter);
    disposables.push(boom, washFilter, wash);

    return {
      disposables,
      trigger: (pitch, durationSec, time, velocity) => {
        const dur = Math.max(spec.durationSec * 0.6, durationSec);
        const freq = Math.max(28, Math.min(110, midiToFreq(Math.min(48, pitch))));
        boom.triggerAttackRelease(freq, dur, time, velocity);
        wash.triggerAttackRelease(dur * 0.85, time, velocity * 0.8);
      },
    };
  }

  if (spec.fxType === "vinyl_crackle") {
    const bp = new Tone.Filter({
      type: "bandpass",
      frequency: spec.startFreq,
      Q: spec.filterQ,
    }).connect(modChain.input);
    const bed = new Tone.NoiseSynth({
      noise: { type: spec.noiseType },
      envelope: { attack: 0.05, decay: 0.2, sustain: 0.85, release: 0.35 },
    }).connect(bp);
    disposables.push(bp, bed);

    return {
      disposables,
      trigger: (_pitch, durationSec, time, velocity) => {
        const dur = Math.max(0.35, durationSec);
        bed.triggerAttackRelease(dur, time, velocity * 0.6);
      },
    };
  }

  // Riser / Downlifter sweep: resonant sweeping filter over noise + tonal sweep
  const sweepFilter = new Tone.Filter({
    type: "bandpass",
    frequency: spec.startFreq,
    Q: spec.filterQ,
  }).connect(modChain.input);
  const noise = new Tone.NoiseSynth({
    noise: { type: spec.noiseType },
    envelope: {
      attack: spec.fxType === "riser" ? 0.35 : 0.015,
      decay: spec.durationSec,
      sustain: spec.fxType === "riser" ? 0.8 : 0.1,
      release: 0.22,
    },
  }).connect(sweepFilter);
  const tonal = new Tone.Synth({
    oscillator: { type: "sawtooth" },
    envelope: {
      attack: spec.fxType === "riser" ? 0.35 : 0.01,
      decay: spec.durationSec,
      sustain: spec.fxType === "riser" ? 0.7 : 0.05,
      release: 0.2,
    },
    volume: -13,
  }).connect(sweepFilter);
  disposables.push(sweepFilter, noise, tonal);

  return {
    disposables,
    trigger: (_pitch, durationSec, time, velocity) => {
      const dur = Math.max(0.45, Math.min(8, Math.max(durationSec, spec.durationSec * 0.65)));
      const t0 = time ?? Tone.now();
      try {
        sweepFilter.frequency.cancelScheduledValues(t0);
        sweepFilter.frequency.setValueAtTime(Math.max(40, spec.startFreq), t0);
        sweepFilter.frequency.exponentialRampToValueAtTime(Math.max(40, spec.endFreq), t0 + dur);
      } catch {
        sweepFilter.frequency.value = spec.startFreq;
      }
      noise.triggerAttackRelease(dur, t0, velocity);
      const startTone = spec.fxType === "riser" ? 110 : 880;
      const endTone = spec.fxType === "riser" ? 880 : 90;
      tonal.triggerAttackRelease(startTone, dur, t0, velocity * 0.65);
      try {
        tonal.frequency.setValueAtTime(startTone, t0);
        tonal.frequency.exponentialRampToValueAtTime(endTone, t0 + dur);
      } catch {
        // ignore
      }
    },
  };
}

function buildPresetVoice(
  preset: InstrumentPreset,
  destination: Tone.ToneAudioNode,
): BuiltPresetVoice {
  const spec = preset.engine;
  switch (spec.archetype) {
    case "poly_layered":
      return buildPolyLayeredVoice(spec, destination);
    case "poly_fm":
      return buildPolyFmVoice(spec, destination);
    case "mono_sub":
      return buildMonoSubVoice(spec, destination);
    case "drum_synth":
      return buildDrumSynthVoice(spec, preset.rootNote, destination);
    case "fx_synth":
      return buildFxSynthVoice(spec, destination);
  }
}

/**
 * Persistent instrument voice pool for the Channel Rack.
 * Synths, presets, and samplers remain alive across play/stop cycles so live auditioning
 * and parameter tweaks work without clicks or node teardown.
 */
export class ChannelVoicePool {
  private readonly voices = new Map<string, VoiceRecord>();
  private destination: Tone.ToneAudioNode | null = null;
  private destinationResolver: ((insertIndex: number) => Tone.ToneAudioNode) | null = null;
  private previewPlayer: Tone.Player | null = null;
  private previewGain: Tone.Gain | null = null;
  private previewPresetId: string | null = null;
  private previewPresetVoice: BuiltPresetVoice | null = null;

  setDestinationResolver(resolver: (insertIndex: number) => Tone.ToneAudioNode): void {
    this.destinationResolver = resolver;
    for (const voice of this.voices.values()) {
      voice.gain.disconnect();
      voice.gain.connect(resolver(voice.mixerInsertIndex));
    }
    if (this.previewGain) {
      this.previewGain.disconnect();
      this.previewGain.connect(resolver(0));
    }
  }

  setDestination(dest: Tone.ToneAudioNode): void {
    this.destination = dest;
    if (!this.destinationResolver) {
      for (const voice of this.voices.values()) {
        voice.gain.disconnect();
        voice.gain.connect(dest);
      }
      if (this.previewGain) {
        this.previewGain.disconnect();
        this.previewGain.connect(dest);
      }
    }
  }

  private getOutput(insertIndex = 0): Tone.ToneAudioNode {
    if (this.destinationResolver) {
      return this.destinationResolver(insertIndex);
    }
    return this.destination ?? Tone.getDestination();
  }

  private createVoice(channel: Channel): VoiceRecord {
    const insertIdx = Math.max(0, Math.min(16, Math.round(channel.mixer_insert_index ?? 0)));
    const output = this.getOutput(insertIdx);
    const gain = new Tone.Gain(channel.muted ? 0 : channel.volume).connect(output);
    const panner = new Tone.Panner(channel.pan).connect(gain);
    const finish = (record: VoiceRecord): VoiceRecord => this.attachDarkStage(channel, record);

    const sampleUrl =
      typeof channel.instrument_json?.sampleUrl === "string"
        ? channel.instrument_json.sampleUrl
        : null;
    const waveform =
      typeof channel.instrument_json?.waveform === "string"
        ? channel.instrument_json.waveform
        : channel.kind === "fm_synth"
          ? "sine"
          : "triangle";

    const preset = getChannelPreset(channel);
    if (preset) {
      const built = buildPresetVoice(preset, panner);
      return finish({
        channelId: channel.id,
        kind: channel.kind,
        sampleUrl: null,
        waveform,
        presetId: preset.id,
        mixerInsertIndex: insertIdx,
        darkSignature: "",
        trigger: built.trigger,
        panner,
        gain,
        disposables: built.disposables,
      });
    }

    if ((channel.kind === "sampler" || channel.kind === "drum_kit") && sampleUrl) {
      const rootNoteName = midiToNoteName(getChannelRootNote(channel));
      const fallbackSynth = new Tone.Synth({
        oscillator: { type: "triangle" },
        envelope: { attack: 0.004, decay: 0.14, sustain: 0.0, release: 0.08 },
      }).connect(panner);

      let samplerLoaded = false;
      const sampler = new Tone.Sampler({
        urls: { [rootNoteName]: sampleUrl },
        onload: () => {
          samplerLoaded = true;
        },
        onerror: () => {
          samplerLoaded = false;
        },
      }).connect(panner);

      return finish({
        channelId: channel.id,
        kind: channel.kind,
        sampleUrl,
        waveform,
        presetId: null,
        mixerInsertIndex: insertIdx,
        darkSignature: "",
        trigger: (pitch, durationSec, time, velocity) => {
          if (samplerLoaded) {
            sampler.triggerAttackRelease(midiToNoteName(pitch), durationSec, time, velocity);
          } else {
            fallbackSynth.triggerAttackRelease(
              midiToFreq(pitch),
              durationSec,
              time,
              velocity * 0.7,
            );
          }
        },
        panner,
        gain,
        disposables: [sampler, fallbackSynth],
      });
    }

    if (channel.kind === "fm_synth") {
      const harmonicity =
        typeof channel.instrument_json?.harmonicity === "number"
          ? channel.instrument_json.harmonicity
          : 2;
      const modulationIndex =
        typeof channel.instrument_json?.modulationIndex === "number"
          ? channel.instrument_json.modulationIndex
          : 3.4;
      const tone = new Tone.Filter({
        type: "lowpass",
        frequency: 2800,
        Q: 0.75,
        rolloff: -12,
      }).connect(panner);
      const fm = new Tone.PolySynth(Tone.FMSynth, {
        harmonicity,
        modulationIndex,
        envelope: { attack: 0.022, decay: 0.45, sustain: 0.32, release: 0.55 },
      }).connect(tone);
      fm.maxPolyphony = MAX_POLYPHONY;
      return finish({
        channelId: channel.id,
        kind: channel.kind,
        sampleUrl: null,
        waveform,
        presetId: null,
        mixerInsertIndex: insertIdx,
        darkSignature: "",
        trigger: (pitch, durationSec, time, velocity) => {
          fm.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
        },
        panner,
        gain,
        disposables: [fm, tone],
      });
    }

    const oscType = (
      ["sine", "triangle", "sawtooth", "square"].includes(waveform) ? waveform : "triangle"
    ) as "sine" | "triangle" | "sawtooth" | "square";

    const tone = new Tone.Filter({
      type: "lowpass",
      frequency: fallbackSynthCutoffHz(oscType),
      Q: 0.75,
      rolloff: -12,
    }).connect(panner);
    const synth = new Tone.PolySynth(Tone.Synth, {
      oscillator: { type: oscType },
      envelope: { attack: 0.028, decay: 0.28, sustain: 0.42, release: 0.45 },
    }).connect(tone);
    synth.maxPolyphony = MAX_POLYPHONY;

    return finish({
      channelId: channel.id,
      kind: channel.kind,
      sampleUrl: null,
      waveform: oscType,
      presetId: null,
      mixerInsertIndex: insertIdx,
      darkSignature: "",
      trigger: (pitch, durationSec, time, velocity) => {
        synth.triggerAttackRelease(midiToFreq(pitch), durationSec, time, velocity);
      },
      panner,
      gain,
      disposables: [synth, tone],
    });
  }

  private attachDarkStage(channel: Channel, record: VoiceRecord): VoiceRecord {
    const dark = readChannelDarkTone(channel);
    record.darkSignature = channelDarkSignature(channel);
    const melody = channel.kind === "synth" || channel.kind === "fm_synth";
    const needsStage = dark.filterEnabled || dark.lofi > 0.01 || (melody && dark.subMix > 0.01);
    if (!needsStage) return record;

    try {
      record.panner.disconnect();
    } catch {
      // ignore
    }
    let cursor: Tone.ToneAudioNode = record.panner;
    if (dark.filterEnabled) {
      const filter = new Tone.Filter({
        type: "lowpass",
        frequency: dark.filterCutoffHz,
        rolloff: -12,
        Q: 0.8,
      });
      cursor.connect(filter);
      cursor = filter;
      record.disposables.push(filter);
    }
    if (dark.lofi > 0.01) {
      const grit = new Tone.Filter({
        type: "lowpass",
        frequency: Math.max(1400, 9000 - dark.lofi * 7000),
        rolloff: -12,
        Q: 0.7,
      });
      cursor.connect(grit);
      cursor = grit;
      record.disposables.push(grit);
    }
    cursor.connect(record.gain);

    return record;
  }

  syncChannels(channels: Channel[]): void {
    if (typeof window === "undefined") return;
    const anySolo = channels.some((ch) => ch.solo);
    const keepIds = new Set<string>();

    for (const channel of channels) {
      keepIds.add(channel.id);
      const sampleUrl =
        typeof channel.instrument_json?.sampleUrl === "string"
          ? channel.instrument_json.sampleUrl
          : null;
      const waveform =
        typeof channel.instrument_json?.waveform === "string"
          ? channel.instrument_json.waveform
          : channel.kind === "fm_synth"
            ? "sine"
            : "triangle";
      const presetId = getChannelPreset(channel)?.id ?? null;

      const existing = this.voices.get(channel.id);
      const needsRebuild =
        !existing ||
        existing.kind !== channel.kind ||
        existing.sampleUrl !== sampleUrl ||
        existing.presetId !== presetId ||
        (!presetId && channel.kind === "synth" && existing.waveform !== waveform) ||
        existing.darkSignature !== channelDarkSignature(channel);

      let voice: VoiceRecord;
      if (needsRebuild) {
        if (existing) {
          this.disposeVoice(existing);
        }
        voice = this.createVoice(channel);
        this.voices.set(channel.id, voice);
      } else {
        voice = existing;
        const nextInsert = Math.max(0, Math.min(16, Math.round(channel.mixer_insert_index ?? 0)));
        if (voice.mixerInsertIndex !== nextInsert) {
          voice.mixerInsertIndex = nextInsert;
          try {
            voice.gain.disconnect();
            voice.gain.connect(this.getOutput(nextInsert));
          } catch {
            // ignore disconnect errors in headless browsers
          }
        }
      }

      const effectiveGain = channel.muted || (anySolo && !channel.solo) ? 0 : channel.volume;
      try {
        voice.gain.gain.rampTo(effectiveGain, 0.02);
        voice.panner.pan.rampTo(Math.max(-1, Math.min(1, channel.pan)), 0.02);
      } catch {
        voice.gain.gain.value = effectiveGain;
        voice.panner.pan.value = Math.max(-1, Math.min(1, channel.pan));
      }
    }

    for (const [id, voice] of this.voices.entries()) {
      if (!keepIds.has(id)) {
        this.disposeVoice(voice);
        this.voices.delete(id);
      }
    }
  }

  triggerNote(
    channelId: string,
    pitch: number,
    durationSec: number,
    time?: number,
    velocity = 0.85,
  ): void {
    const voice = this.voices.get(channelId);
    if (!voice) return;
    const safeVel = Math.max(0.05, Math.min(1, velocity));
    const safeDur = Math.max(0.04, durationSec);
    try {
      voice.trigger(pitch, safeDur, time, safeVel);
    } catch {
      // Ignore transient WebAudio scheduling edge cases
    }
  }

  async auditionChannel(channel: Channel, pitch?: number): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    if (!this.voices.has(channel.id)) {
      this.syncChannels([channel]);
    }
    const preset = getChannelPreset(channel);
    const note = pitch ?? getChannelRootNote(channel);
    const dur = preset?.auditionDurationSec ?? 0.35;
    this.triggerNote(channel.id, note, dur, undefined, 0.85);
  }

  async auditionPreset(preset: InstrumentPreset): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    if (!this.previewGain) {
      this.previewGain = new Tone.Gain(0.85).connect(this.getOutput(0));
    }

    if (this.previewPresetId !== preset.id || !this.previewPresetVoice) {
      if (this.previewPresetVoice) {
        for (const node of this.previewPresetVoice.disposables) {
          try {
            node.dispose();
          } catch {
            // ignore
          }
        }
      }
      this.previewPresetVoice = buildPresetVoice(preset, this.previewGain);
      this.previewPresetId = preset.id;
    }

    const notes =
      preset.auditionNotes && preset.auditionNotes.length > 0
        ? preset.auditionNotes
        : [preset.rootNote];
    const dur = preset.auditionDurationSec ?? 0.55;
    const now = Tone.now() + 0.01;
    const isMonoSlide =
      preset.engine.archetype === "mono_sub" && preset.engine.mode === "mono_filter";

    if (isMonoSlide && notes.length > 1) {
      notes.forEach((n, idx) => {
        this.previewPresetVoice?.trigger(n, dur * 0.55, now + idx * 0.24, 0.88);
      });
      return;
    }

    const staggerSec = notes.length > 1 ? 0.032 : 0;
    notes.forEach((n, idx) => {
      this.previewPresetVoice?.trigger(n, dur, now + idx * staggerSec, 0.82);
    });
  }

  async auditionSampleUrl(url: string): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    if (!this.previewGain) {
      this.previewGain = new Tone.Gain(0.85).connect(this.getOutput());
    }
    if (this.previewPlayer) {
      try {
        this.previewPlayer.stop();
        this.previewPlayer.dispose();
      } catch {
        // Ignore teardown race in rapid clicks
      }
      this.previewPlayer = null;
    }
    const player = new Tone.Player({
      url,
      autostart: true,
      onerror: () => {
        player.dispose();
      },
    }).connect(this.previewGain);
    this.previewPlayer = player;
  }

  getVoiceCount(): number {
    return this.voices.size;
  }

  private disposeVoice(voice: VoiceRecord): void {
    for (const node of voice.disposables) {
      try {
        node.dispose();
      } catch {
        // Ignore audio node disposal errors during teardown
      }
    }
    try {
      voice.panner.dispose();
      voice.gain.dispose();
    } catch {
      // Ignore audio node disposal errors during teardown
    }
  }

  dispose(): void {
    for (const voice of this.voices.values()) {
      this.disposeVoice(voice);
    }
    this.voices.clear();
    if (this.previewPresetVoice) {
      for (const node of this.previewPresetVoice.disposables) {
        try {
          node.dispose();
        } catch {
          // ignore
        }
      }
      this.previewPresetVoice = null;
      this.previewPresetId = null;
    }
    this.previewPlayer?.dispose();
    this.previewPlayer = null;
    this.previewGain?.dispose();
    this.previewGain = null;
  }
}
