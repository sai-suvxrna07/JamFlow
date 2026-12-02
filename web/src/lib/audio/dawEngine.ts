import * as Tone from "tone";

import type { Channel, Pattern } from "../api";
import { ChannelVoicePool } from "./instruments";
import { compilePatternSchedule, STEPS_PER_BEAT, stepCountToBeats } from "./scheduler";

export interface DawPlayheadCallbacks {
  onTick?: (beat: number, stepIndex: number) => void;
  onStop?: () => void;
}

class DawAudioEngine {
  private readonly voicePool = new ChannelVoicePool();
  private masterCompressor: Tone.Compressor | null = null;
  private masterLimiter: Tone.Limiter | null = null;
  private metronomeSynth: Tone.MembraneSynth | null = null;
  private metronomeEventId: number | null = null;
  private scheduledEventIds: number[] = [];
  private rafId: number | null = null;
  private metronomeEnabled = false;
  private loopBeats = 4;
  private activeStepCount = 16;
  private isPlayingPat = false;

  private ensureMasterBus(): void {
    if (typeof window === "undefined") return;
    if (!this.masterLimiter) {
      this.masterLimiter = new Tone.Limiter(-0.5).toDestination();
    }
    if (!this.masterCompressor) {
      this.masterCompressor = new Tone.Compressor({
        threshold: -14,
        ratio: 3,
        attack: 0.01,
        release: 0.15,
      }).connect(this.masterLimiter);
      this.voicePool.setDestination(this.masterCompressor);
    }
  }

  syncChannels(channels: Channel[]): void {
    if (typeof window === "undefined") return;
    this.ensureMasterBus();
    this.voicePool.syncChannels(channels);
  }

  setBpm(bpm: number): void {
    if (typeof window === "undefined") return;
    Tone.getTransport().bpm.value = Math.max(20, Math.min(300, bpm));
  }

  setMetronome(enabled: boolean): void {
    this.metronomeEnabled = enabled;
    if (this.isPlayingPat) {
      this.scheduleMetronome();
    }
  }

  private clearMetronome(): void {
    if (this.metronomeEventId !== null) {
      Tone.getTransport().clear(this.metronomeEventId);
      this.metronomeEventId = null;
    }
  }

  private scheduleMetronome(): void {
    this.clearMetronome();
    if (!this.metronomeEnabled || typeof window === "undefined") return;
    this.ensureMasterBus();
    if (!this.metronomeSynth) {
      this.metronomeSynth = new Tone.MembraneSynth({
        octaves: 1.5,
        pitchDecay: 0.01,
        envelope: { attack: 0.001, decay: 0.04, sustain: 0, release: 0.02 },
        volume: -14,
      }).connect(this.masterCompressor ?? Tone.getDestination());
    }
    let beatCount = 0;
    this.metronomeEventId = Tone.getTransport().scheduleRepeat((time) => {
      const accent = beatCount % 4 === 0;
      beatCount += 1;
      this.metronomeSynth?.triggerAttackRelease(
        accent ? "G5" : "C5",
        "64n",
        time,
        accent ? 0.85 : 0.45,
      );
    }, "4n");
  }

  private clearScheduledEvents(): void {
    const transport = Tone.getTransport();
    for (const id of this.scheduledEventIds) {
      transport.clear(id);
    }
    this.scheduledEventIds = [];
  }

  async playPattern(
    pattern: Pattern,
    channels: Channel[],
    bpm: number,
    projectSwing: number,
    callbacks: DawPlayheadCallbacks = {},
  ): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    this.ensureMasterBus();
    this.stopPattern(false);

    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    this.activeStepCount = pattern.step_count;
    this.loopBeats = Math.max(1, pattern.length_beats || stepCountToBeats(pattern.step_count));
    transport.loop = true;
    transport.loopStart = 0;
    transport.loopEnd = this.loopBeats * secPerBeat;
    transport.seconds = 0;

    const events = compilePatternSchedule(pattern, channels, projectSwing);
    for (const ev of events) {
      const eventSec = ev.beat * secPerBeat;
      const durationSec = Math.max(0.04, ev.durationBeats * secPerBeat);
      const id = transport.schedule((time) => {
        this.voicePool.triggerNote(ev.channelId, ev.pitch, durationSec, time, ev.velocity);
      }, eventSec);
      this.scheduledEventIds.push(id);
    }

    this.isPlayingPat = true;
    this.scheduleMetronome();
    transport.start("+0.03");
    this.startPlayheadLoop(callbacks);
  }

  updateLivePattern(
    pattern: Pattern,
    channels: Channel[],
    bpm: number,
    projectSwing: number,
  ): void {
    if (!this.isPlayingPat || typeof window === "undefined") return;
    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    this.activeStepCount = pattern.step_count;
    this.loopBeats = Math.max(1, pattern.length_beats || stepCountToBeats(pattern.step_count));
    transport.loopEnd = this.loopBeats * secPerBeat;

    this.clearScheduledEvents();
    const events = compilePatternSchedule(pattern, channels, projectSwing);
    for (const ev of events) {
      const eventSec = ev.beat * secPerBeat;
      const durationSec = Math.max(0.04, ev.durationBeats * secPerBeat);
      const id = transport.schedule((time) => {
        this.voicePool.triggerNote(ev.channelId, ev.pitch, durationSec, time, ev.velocity);
      }, eventSec);
      this.scheduledEventIds.push(id);
    }
  }

  stopPattern(notify = true, callbacks?: DawPlayheadCallbacks): void {
    if (this.rafId !== null && typeof window !== "undefined") {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.isPlayingPat = false;
    if (typeof window !== "undefined") {
      this.clearScheduledEvents();
      this.clearMetronome();
      const transport = Tone.getTransport();
      transport.stop();
      transport.seconds = 0;
    }
    if (notify) {
      callbacks?.onStop?.();
    }
  }

  private startPlayheadLoop(callbacks: DawPlayheadCallbacks): void {
    if (typeof window === "undefined") return;
    const tick = () => {
      if (!this.isPlayingPat) return;
      const transport = Tone.getTransport();
      const secPerBeat = 60 / Math.max(20, transport.bpm.value);
      const rawBeat = transport.seconds / secPerBeat;
      const wrappedBeat = ((rawBeat % this.loopBeats) + this.loopBeats) % this.loopBeats;
      const stepIndex = Math.floor(wrappedBeat * STEPS_PER_BEAT) % this.activeStepCount;
      callbacks.onTick?.(wrappedBeat, stepIndex);
      this.rafId = window.requestAnimationFrame(tick);
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  async auditionChannel(channel: Channel, pitch?: number): Promise<void> {
    this.ensureMasterBus();
    await this.voicePool.auditionChannel(channel, pitch);
  }

  async auditionSampleUrl(url: string): Promise<void> {
    this.ensureMasterBus();
    await this.voicePool.auditionSampleUrl(url);
  }

  getAudioState(): { state: string; voiceCount: number } {
    if (typeof window === "undefined") {
      return { state: "unavailable", voiceCount: 0 };
    }
    const rawState = Tone.getContext().rawContext?.state ?? "suspended";
    return { state: rawState, voiceCount: this.voicePool.getVoiceCount() };
  }
}

export const dawAudioEngine = new DawAudioEngine();
