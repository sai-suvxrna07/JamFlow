import * as Tone from "tone";

import type { Channel } from "../api";
import { getChannelRootNote } from "./scheduler";

interface VoiceRecord {
  channelId: string;
  kind: Channel["kind"];
  sampleUrl: string | null;
  waveform: string;
  mixerInsertIndex: number;
  instrument: Tone.Sampler | Tone.PolySynth;
  fallbackSynth: Tone.Synth | null;
  panner: Tone.Panner;
  gain: Tone.Gain;
  samplerLoaded: boolean;
}

const MAX_POLYPHONY = 8;

function midiToFreq(midi: number): number {
  return Tone.Frequency(midi, "midi").toFrequency();
}

function midiToNoteName(midi: number): string {
  return Tone.Frequency(midi, "midi").toNote();
}

/**
 * Persistent instrument voice pool for the Channel Rack.
 * Synths and samplers remain alive across play/stop cycles so live auditioning
 * and parameter tweaks work without clicks or node teardown.
 */
export class ChannelVoicePool {
  private readonly voices = new Map<string, VoiceRecord>();
  private destination: Tone.ToneAudioNode | null = null;
  private destinationResolver: ((insertIndex: number) => Tone.ToneAudioNode) | null = null;
  private previewPlayer: Tone.Player | null = null;
  private previewGain: Tone.Gain | null = null;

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

    const sampleUrl =
      typeof channel.instrument_json?.sampleUrl === "string"
        ? channel.instrument_json.sampleUrl
        : null;
    const waveform =
      typeof channel.instrument_json?.waveform === "string"
        ? channel.instrument_json.waveform
        : channel.kind === "fm_synth"
          ? "sine"
          : "sawtooth";

    if ((channel.kind === "sampler" || channel.kind === "drum_kit") && sampleUrl) {
      const rootNoteName = midiToNoteName(getChannelRootNote(channel));
      const fallbackSynth = new Tone.Synth({
        oscillator: { type: "triangle" },
        envelope: { attack: 0.004, decay: 0.14, sustain: 0.0, release: 0.08 },
      }).connect(panner);

      const record: VoiceRecord = {
        channelId: channel.id,
        kind: channel.kind,
        sampleUrl,
        waveform,
        mixerInsertIndex: insertIdx,
        instrument: null as unknown as Tone.Sampler,
        fallbackSynth,
        panner,
        gain,
        samplerLoaded: false,
      };

      const sampler = new Tone.Sampler({
        urls: { [rootNoteName]: sampleUrl },
        onload: () => {
          record.samplerLoaded = true;
        },
        onerror: () => {
          record.samplerLoaded = false;
        },
      }).connect(panner);
      record.instrument = sampler;
      return record;
    }

    if (channel.kind === "fm_synth") {
      const harmonicity =
        typeof channel.instrument_json?.harmonicity === "number"
          ? channel.instrument_json.harmonicity
          : 2.5;
      const modulationIndex =
        typeof channel.instrument_json?.modulationIndex === "number"
          ? channel.instrument_json.modulationIndex
          : 6;
      const fm = new Tone.PolySynth(Tone.FMSynth, {
        harmonicity,
        modulationIndex,
        envelope: { attack: 0.01, decay: 0.25, sustain: 0.35, release: 0.35 },
      }).connect(panner);
      fm.maxPolyphony = MAX_POLYPHONY;
      return {
        channelId: channel.id,
        kind: channel.kind,
        sampleUrl: null,
        waveform,
        mixerInsertIndex: insertIdx,
        instrument: fm,
        fallbackSynth: null,
        panner,
        gain,
        samplerLoaded: true,
      };
    }

    const oscType = (
      ["sine", "triangle", "sawtooth", "square"].includes(waveform) ? waveform : "sawtooth"
    ) as "sine" | "triangle" | "sawtooth" | "square";

    const synth = new Tone.PolySynth(Tone.Synth, {
      oscillator: { type: oscType },
      envelope: { attack: 0.012, decay: 0.22, sustain: 0.4, release: 0.3 },
    }).connect(panner);
    synth.maxPolyphony = MAX_POLYPHONY;

    return {
      channelId: channel.id,
      kind: channel.kind,
      sampleUrl: null,
      waveform: oscType,
      mixerInsertIndex: insertIdx,
      instrument: synth,
      fallbackSynth: null,
      panner,
      gain,
      samplerLoaded: true,
    };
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
            : "sawtooth";

      const existing = this.voices.get(channel.id);
      const needsRebuild =
        !existing ||
        existing.kind !== channel.kind ||
        existing.sampleUrl !== sampleUrl ||
        (channel.kind === "synth" && existing.waveform !== waveform);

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

    if (voice.instrument instanceof Tone.Sampler) {
      if (voice.samplerLoaded) {
        voice.instrument.triggerAttackRelease(midiToNoteName(pitch), safeDur, time, safeVel);
      } else if (voice.fallbackSynth) {
        voice.fallbackSynth.triggerAttackRelease(midiToFreq(pitch), safeDur, time, safeVel * 0.7);
      }
      return;
    }

    voice.instrument.triggerAttackRelease(midiToFreq(pitch), safeDur, time, safeVel);
  }

  async auditionChannel(channel: Channel, pitch?: number): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    if (!this.voices.has(channel.id)) {
      this.syncChannels([channel]);
    }
    const note = pitch ?? getChannelRootNote(channel);
    this.triggerNote(channel.id, note, 0.25, undefined, 0.85);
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
    try {
      voice.instrument.dispose();
      voice.fallbackSynth?.dispose();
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
    this.previewPlayer?.dispose();
    this.previewPlayer = null;
    this.previewGain?.dispose();
    this.previewGain = null;
  }
}
