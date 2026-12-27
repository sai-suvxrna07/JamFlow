import * as Tone from "tone";

import type { AutomationClip, Channel, MixerInsert, Pattern, PlaylistLane } from "../api";
import { compileSongAutomationEvents } from "./automationScheduler";
import { ChannelVoicePool } from "./instruments";
import type { StereoMeterReading } from "./meterWorklet";
import { expandHalfTimeEvents, expandSubOctaveEvents } from "./darkTone";
import { mixerGraph } from "./mixerGraph";
import type { InstrumentPreset } from "./presets";
import { createMasterWarmthChain, type MasterWarmthChain } from "./warmth";
import {
  compilePatternSchedule,
  compileSongSchedule,
  STEPS_PER_BEAT,
  stepCountToBeats,
} from "./scheduler";

export interface DawPlayheadCallbacks {
  onTick?: (beat: number, stepIndex: number) => void;
  onStop?: () => void;
}

export interface SongLoopRange {
  enabled: boolean;
  startBeat: number;
  endBeat: number;
}

class DawAudioEngine {
  private readonly voicePool = new ChannelVoicePool();
  private masterCompressor: Tone.Compressor | null = null;
  private masterWarmth: MasterWarmthChain | null = null;
  private metronomeSynth: Tone.MembraneSynth | null = null;
  private metronomeEventId: number | null = null;
  private scheduledEventIds: number[] = [];
  private audioPlayers: Tone.Player[] = [];
  private rafId: number | null = null;
  private metronomeEnabled = false;
  private loopBeats = 4;
  private loopStartBeat = 0;
  private activeStepCount = 16;
  private mode: "idle" | "pat" | "song" = "idle";

  private ensureMasterBus(): void {
    if (typeof window === "undefined") return;
    if (!this.masterWarmth) {
      this.masterWarmth = createMasterWarmthChain();
      this.masterWarmth.output.toDestination();
    }
    if (!this.masterCompressor) {
      this.masterCompressor = new Tone.Compressor({
        threshold: -14,
        ratio: 3,
        attack: 0.01,
        release: 0.15,
      }).connect(this.masterWarmth.input);
      this.voicePool.setDestinationResolver((insertIdx) => mixerGraph.getInsertInput(insertIdx));
    }
  }

  syncMixerInserts(inserts: MixerInsert[]): void {
    if (typeof window === "undefined") return;
    this.ensureMasterBus();
    mixerGraph.syncInserts(inserts);
  }

  getMeterReading(insertIndex: number): StereoMeterReading {
    return mixerGraph.getMeterReading(insertIndex);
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
    if (this.mode !== "idle") {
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
    for (const player of this.audioPlayers) {
      try {
        player.unsync();
        player.stop();
        player.dispose();
      } catch {
        // Ignore already-disposed Tone.Player instances.
      }
    }
    this.audioPlayers = [];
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
    this.stopAll(false);

    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    this.activeStepCount = pattern.step_count;
    this.loopStartBeat = 0;
    this.loopBeats = Math.max(1, pattern.length_beats || stepCountToBeats(pattern.step_count));
    transport.loop = true;
    transport.loopStart = 0;
    transport.loopEnd = this.loopBeats * secPerBeat;
    transport.seconds = 0;

    const baseEvents = compilePatternSchedule(pattern, channels, projectSwing);
    const events = [
      ...expandSubOctaveEvents(baseEvents, channels),
      ...expandHalfTimeEvents(baseEvents, channels, this.loopBeats).filter(
        (ev) => !baseEvents.includes(ev),
      ),
    ];
    for (const ev of events) {
      const eventSec = ev.beat * secPerBeat;
      const durationSec = Math.max(0.04, ev.durationBeats * secPerBeat);
      const id = transport.schedule((time) => {
        this.voicePool.triggerNote(ev.channelId, ev.pitch, durationSec, time, ev.velocity);
      }, eventSec);
      this.scheduledEventIds.push(id);
    }

    this.mode = "pat";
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
    if (this.mode !== "pat" || typeof window === "undefined") return;
    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    this.activeStepCount = pattern.step_count;
    this.loopStartBeat = 0;
    this.loopBeats = Math.max(1, pattern.length_beats || stepCountToBeats(pattern.step_count));
    transport.loopEnd = this.loopBeats * secPerBeat;

    this.clearScheduledEvents();
    const baseEvents = compilePatternSchedule(pattern, channels, projectSwing);
    const events = [
      ...expandSubOctaveEvents(baseEvents, channels),
      ...expandHalfTimeEvents(baseEvents, channels, this.loopBeats).filter(
        (ev) => !baseEvents.includes(ev),
      ),
    ];
    for (const ev of events) {
      const eventSec = ev.beat * secPerBeat;
      const durationSec = Math.max(0.04, ev.durationBeats * secPerBeat);
      const id = transport.schedule((time) => {
        this.voicePool.triggerNote(ev.channelId, ev.pitch, durationSec, time, ev.velocity);
      }, eventSec);
      this.scheduledEventIds.push(id);
    }
  }

  async playSong(
    lanes: PlaylistLane[],
    patterns: Pattern[],
    channels: Channel[],
    bpm: number,
    projectSwing: number,
    startBeat = 0,
    loopRange?: SongLoopRange,
    callbacks: DawPlayheadCallbacks = {},
    automationClips: AutomationClip[] = [],
  ): Promise<void> {
    if (typeof window === "undefined") return;
    await Tone.start();
    this.ensureMasterBus();
    this.stopAll(false);

    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    const schedule = compileSongSchedule(lanes, patterns, channels, projectSwing);
    this.activeStepCount = 16;
    const effectiveLoopStart = loopRange?.enabled ? Math.max(0, loopRange.startBeat) : 0;
    const effectiveLoopEnd =
      loopRange?.enabled && loopRange.endBeat > effectiveLoopStart + 0.5
        ? loopRange.endBeat
        : schedule.totalBeats;
    this.loopStartBeat = effectiveLoopStart;
    this.loopBeats = Math.max(4, effectiveLoopEnd);

    transport.loop = true;
    transport.loopStart = effectiveLoopStart * secPerBeat;
    transport.loopEnd = this.loopBeats * secPerBeat;
    const clampedStart = Math.max(0, Math.min(startBeat, this.loopBeats - 0.1));
    transport.seconds = clampedStart * secPerBeat;

    this.scheduleSongEvents(schedule, channels, secPerBeat);
    this.scheduleAutomationEvents(
      lanes,
      automationClips,
      effectiveLoopStart,
      this.loopBeats,
      secPerBeat,
    );

    this.mode = "song";
    this.scheduleMetronome();
    transport.start("+0.03");
    this.startPlayheadLoop(callbacks);
  }

  updateLiveSong(
    lanes: PlaylistLane[],
    patterns: Pattern[],
    channels: Channel[],
    bpm: number,
    projectSwing: number,
    loopRange?: SongLoopRange,
    automationClips: AutomationClip[] = [],
  ): void {
    if (this.mode !== "song" || typeof window === "undefined") return;
    this.voicePool.syncChannels(channels);
    const transport = Tone.getTransport();
    transport.bpm.value = Math.max(20, Math.min(300, bpm));
    const secPerBeat = 60 / transport.bpm.value;

    const schedule = compileSongSchedule(lanes, patterns, channels, projectSwing);
    const effectiveLoopStart = loopRange?.enabled ? Math.max(0, loopRange.startBeat) : 0;
    const effectiveLoopEnd =
      loopRange?.enabled && loopRange.endBeat > effectiveLoopStart + 0.5
        ? loopRange.endBeat
        : schedule.totalBeats;
    this.loopStartBeat = effectiveLoopStart;
    this.loopBeats = Math.max(4, effectiveLoopEnd);
    transport.loopStart = effectiveLoopStart * secPerBeat;
    transport.loopEnd = this.loopBeats * secPerBeat;

    this.clearScheduledEvents();
    mixerGraph.cancelAutomationSchedules();
    this.scheduleSongEvents(schedule, channels, secPerBeat);
    this.scheduleAutomationEvents(
      lanes,
      automationClips,
      effectiveLoopStart,
      this.loopBeats,
      secPerBeat,
    );
  }

  private scheduleAutomationEvents(
    lanes: PlaylistLane[],
    automationClips: AutomationClip[],
    loopStartBeat: number,
    loopEndBeat: number,
    secPerBeat: number,
  ): void {
    if (!automationClips.length) return;
    const transport = Tone.getTransport();
    const events = compileSongAutomationEvents(lanes, automationClips, loopStartBeat, loopEndBeat);
    for (const ev of events) {
      const eventSec = ev.beat * secPerBeat;
      const rampDur =
        ev.rampToBeat !== undefined ? Math.max(0, (ev.rampToBeat - ev.beat) * secPerBeat) : 0;
      const id = transport.schedule((time) => {
        mixerGraph.applyAutomatedParameter(
          ev.targetType,
          ev.targetId,
          ev.paramPath,
          ev.value,
          time,
          rampDur,
          ev.rampToValue,
        );
      }, eventSec);
      this.scheduledEventIds.push(id);
    }
  }

  private scheduleSongEvents(
    schedule: ReturnType<typeof compileSongSchedule>,
    channels: Channel[],
    secPerBeat: number,
  ): void {
    const transport = Tone.getTransport();
    const notes = [
      ...expandSubOctaveEvents(schedule.notes, channels),
      ...expandHalfTimeEvents(schedule.notes, channels, schedule.totalBeats).filter(
        (ev) => !schedule.notes.includes(ev),
      ),
    ];
    for (const ev of notes) {
      const eventSec = ev.beat * secPerBeat;
      const durationSec = Math.max(0.04, ev.durationBeats * secPerBeat);
      const id = transport.schedule((time) => {
        this.voicePool.triggerNote(ev.channelId, ev.pitch, durationSec, time, ev.velocity);
      }, eventSec);
      this.scheduledEventIds.push(id);
    }

    for (const clip of schedule.audioClips) {
      try {
        const player = new Tone.Player({
          url: clip.url,
          autostart: false,
          onload: () => {
            if (this.mode !== "song") return;
            const startSec = clip.startBeat * secPerBeat;
            const offsetSec = clip.offsetBeats * secPerBeat;
            const durSec = clip.lengthBeats * secPerBeat;
            try {
              player.sync().start(startSec, offsetSec, durSec);
            } catch {
              // Ignore invalid player sync bounds.
            }
          },
          onerror: () => {
            // Silently skip unloadable sample paths in headless test runs.
          },
        }).connect(this.masterCompressor ?? Tone.getDestination());
        this.audioPlayers.push(player);
      } catch {
        // Ignore Tone.Player constructor issues in constrained contexts.
      }
    }
  }

  seekBeat(beat: number, bpm: number): void {
    if (typeof window === "undefined") return;
    mixerGraph.cancelAutomationSchedules();
    const secPerBeat = 60 / Math.max(20, bpm);
    Tone.getTransport().seconds = Math.max(0, beat) * secPerBeat;
  }

  /** Sample-accurate playhead in beats; safe to read from DOM/rAF outside Vue. */
  getPlayheadBeat(): number {
    if (typeof window === "undefined" || this.mode === "idle") {
      return 0;
    }
    const transport = Tone.getTransport();
    const secPerBeat = 60 / Math.max(20, transport.bpm.value);
    const rawBeat = transport.seconds / secPerBeat;
    const span = Math.max(1, this.loopBeats - this.loopStartBeat);
    if (this.mode === "pat") {
      return ((rawBeat % this.loopBeats) + this.loopBeats) % this.loopBeats;
    }
    return this.loopStartBeat + ((((rawBeat - this.loopStartBeat) % span) + span) % span);
  }

  isTransportRunning(): boolean {
    return this.mode !== "idle";
  }

  stopPattern(notify = true, callbacks?: DawPlayheadCallbacks): void {
    this.stopAll(notify, callbacks);
  }

  stopAll(notify = true, callbacks?: DawPlayheadCallbacks): void {
    if (this.rafId !== null && typeof window !== "undefined") {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.mode = "idle";
    if (typeof window !== "undefined") {
      this.clearScheduledEvents();
      this.clearMetronome();
      mixerGraph.cancelAutomationSchedules();
      const transport = Tone.getTransport();
      transport.stop();
      transport.seconds = 0;
      mixerGraph.resetMetersToSilence();
    }
    if (notify) {
      callbacks?.onStop?.();
    }
  }

  private startPlayheadLoop(callbacks: DawPlayheadCallbacks): void {
    if (typeof window === "undefined") return;
    const tick = () => {
      if (this.mode === "idle") return;
      const wrappedBeat = this.getPlayheadBeat();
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

  async auditionPreset(preset: InstrumentPreset): Promise<void> {
    this.ensureMasterBus();
    await this.voicePool.auditionPreset(preset);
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
