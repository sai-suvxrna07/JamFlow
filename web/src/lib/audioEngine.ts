import type { Track } from "./api";

type ToneModule = typeof import("tone");

export interface ScheduledMidiEvent {
  trackId: string;
  pitch: number;
  timeSeconds: number;
  durationSeconds: number;
  velocity: number;
}

export interface ScheduledAudioEvent {
  trackId: string;
  clipId: string;
  url: string;
  startSeconds: number;
  durationSeconds: number;
}

export interface TimelineSchedule {
  bpm: number;
  totalDurationSeconds: number;
  midiEvents: ScheduledMidiEvent[];
  audioEvents: ScheduledAudioEvent[];
}

export function beatsToSeconds(beats: number, bpm: number): number {
  return (beats * 60) / bpm;
}

export function secondsToBeats(seconds: number, bpm: number): number {
  return (seconds * bpm) / 60;
}

export function isTrackAudible(track: Track, allTracks: Track[]): boolean {
  if (track.muted) {
    return false;
  }
  const hasSolo = allTracks.some((item) => item.solo);
  if (hasSolo) {
    return track.solo;
  }
  return true;
}

export function effectiveTrackGain(track: Track, allTracks: Track[]): number {
  return isTrackAudible(track, allTracks) ? Math.max(0, Math.min(2, track.gain)) : 0;
}

export function buildTimelineSchedule(
  tracks: Track[],
  bpm: number,
  audioUrlMap: Record<string, string> = {},
): TimelineSchedule {
  const midiEvents: ScheduledMidiEvent[] = [];
  const audioEvents: ScheduledAudioEvent[] = [];
  let maxEndSeconds = 0;

  for (const track of tracks) {
    for (const clip of track.clips) {
      const clipStartSec = beatsToSeconds(clip.start_beat, bpm);
      const clipDurationSec = beatsToSeconds(clip.length_beats, bpm);
      maxEndSeconds = Math.max(maxEndSeconds, clipStartSec + clipDurationSec);

      if (track.kind === "midi") {
        for (const note of clip.midi_json ?? []) {
          const noteStartSec = beatsToSeconds(clip.start_beat + note.start, bpm);
          const noteDurSec = beatsToSeconds(note.duration, bpm);
          maxEndSeconds = Math.max(maxEndSeconds, noteStartSec + noteDurSec);
          midiEvents.push({
            trackId: track.id,
            pitch: note.pitch,
            timeSeconds: noteStartSec,
            durationSeconds: noteDurSec,
            velocity: note.velocity,
          });
        }
      } else if (track.kind === "audio") {
        const resolvedUrl = audioUrlMap[clip.id] ?? clip.storage_path;
        if (resolvedUrl) {
          audioEvents.push({
            trackId: track.id,
            clipId: clip.id,
            url: resolvedUrl,
            startSeconds: clipStartSec,
            durationSeconds: clipDurationSec,
          });
        }
      }
    }
  }

  midiEvents.sort((a, b) => a.timeSeconds - b.timeSeconds);
  audioEvents.sort((a, b) => a.startSeconds - b.startSeconds);

  return {
    bpm,
    totalDurationSeconds: maxEndSeconds,
    midiEvents,
    audioEvents,
  };
}

export function midiPitchToNoteName(pitch: number): string {
  const names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const clamped = Math.max(0, Math.min(127, Math.round(pitch)));
  const octave = Math.floor(clamped / 12) - 1;
  return `${names[clamped % 12]}${octave}`;
}

export class TimelineAudioEngine {
  private tone: ToneModule | null = null;
  private masterBus: import("tone").Gain | null = null;
  private compressor: import("tone").Compressor | null = null;
  private limiter: import("tone").Limiter | null = null;
  private gains = new Map<string, import("tone").Gain>();
  private synths = new Map<string, import("tone").PolySynth>();
  private parts: import("tone").Part[] = [];
  private players: import("tone").Player[] = [];
  private metronomeSynth: import("tone").Synth | null = null;
  private metronomeLoop: import("tone").Loop | null = null;

  private ensureMasterBus(Tone: ToneModule): import("tone").Gain {
    if (!this.masterBus) {
      this.compressor = new Tone.Compressor({ threshold: -18, ratio: 3 });
      this.limiter = new Tone.Limiter(-1);
      this.masterBus = new Tone.Gain(1);
      this.masterBus.chain(this.compressor, this.limiter, Tone.getDestination());
    }
    return this.masterBus;
  }

  private getTrackGain(Tone: ToneModule, track: Track, allTracks: Track[]): import("tone").Gain {
    let node = this.gains.get(track.id);
    if (!node) {
      node = new Tone.Gain(effectiveTrackGain(track, allTracks)).connect(
        this.ensureMasterBus(Tone),
      );
      this.gains.set(track.id, node);
    }
    return node;
  }

  async play(
    tracks: Track[],
    bpm: number,
    options: {
      loopEnabled?: boolean;
      loopStartBeat?: number;
      loopEndBeat?: number;
      audioUrlMap?: Record<string, string>;
      metronomeEnabled?: boolean;
      beatsPerBar?: number;
    } = {},
  ): Promise<void> {
    const Tone = await import("tone");
    this.tone = Tone;
    await Tone.start();
    this.stop();

    const transport = Tone.getTransport();
    transport.bpm.value = bpm;
    transport.position = 0;

    const schedule = buildTimelineSchedule(tracks, bpm, options.audioUrlMap);

    if (options.loopEnabled && (options.loopEndBeat ?? 0) > (options.loopStartBeat ?? 0)) {
      transport.loop = true;
      transport.loopStart = beatsToSeconds(options.loopStartBeat ?? 0, bpm);
      transport.loopEnd = beatsToSeconds(options.loopEndBeat ?? 16, bpm);
    } else {
      transport.loop = false;
    }

    const trackById = new Map(tracks.map((track) => [track.id, track]));

    // Schedule MIDI tracks via Tone.Part locked to the Transport clock.
    const midiEventsByTrack = new Map<string, ScheduledMidiEvent[]>();
    for (const event of schedule.midiEvents) {
      const existing = midiEventsByTrack.get(event.trackId) ?? [];
      existing.push(event);
      midiEventsByTrack.set(event.trackId, existing);
    }

    for (const [trackId, events] of midiEventsByTrack.entries()) {
      const track = trackById.get(trackId);
      if (!track) continue;

      const gainNode = this.getTrackGain(Tone, track, tracks);
      const synth = new Tone.PolySynth(Tone.Synth, {
        oscillator: { type: "triangle" },
        envelope: { attack: 0.015, decay: 0.12, sustain: 0.55, release: 0.2 },
      }).connect(gainNode);
      this.synths.set(trackId, synth);

      const part = new Tone.Part(
        (time, value: ScheduledMidiEvent) => {
          synth.triggerAttackRelease(
            midiPitchToNoteName(value.pitch),
            value.durationSeconds,
            time,
            value.velocity,
          );
        },
        events.map((event) => [event.timeSeconds, event] as [number, ScheduledMidiEvent]),
      );
      part.start(0);
      this.parts.push(part);
    }

    // Load and transport-sync audio clips so they stay phase-locked with MIDI over 60s+.
    const loadPromises: Promise<void>[] = [];
    for (const audioEvent of schedule.audioEvents) {
      const track = trackById.get(audioEvent.trackId);
      if (!track) continue;
      if (!/^(https?:|blob:|data:)/.test(audioEvent.url)) {
        continue;
      }

      const gainNode = this.getTrackGain(Tone, track, tracks);
      const player = new Tone.Player().connect(gainNode);
      this.players.push(player);
      loadPromises.push(
        player.load(audioEvent.url).then(() => {
          player.sync().start(audioEvent.startSeconds, 0, audioEvent.durationSeconds);
        }),
      );
    }

    await Promise.all(loadPromises);

    if (options.metronomeEnabled) {
      const beatsPerBar = Math.max(1, options.beatsPerBar ?? 4);
      let beatCount = 0;
      const clickSynth = new Tone.Synth({
        oscillator: { type: "sine" },
        envelope: { attack: 0.002, decay: 0.04, sustain: 0, release: 0.02 },
        volume: -12,
      }).connect(this.ensureMasterBus(Tone));
      this.metronomeSynth = clickSynth;
      this.metronomeLoop = new Tone.Loop((time) => {
        const isDownbeat = beatCount % beatsPerBar === 0;
        clickSynth.triggerAttackRelease(isDownbeat ? "C6" : "G5", "32n", time, 0.7);
        beatCount += 1;
      }, "4n").start(0);
    }

    transport.start("+0.05");
  }

  async previewNote(pitch: number): Promise<void> {
    if (typeof window === "undefined") {
      return;
    }
    try {
      const Tone = await import("tone");
      await Tone.start();
      const synth = new Tone.Synth({
        oscillator: { type: "triangle" },
        volume: -10,
      }).toDestination();
      synth.triggerAttackRelease(midiPitchToNoteName(pitch), "8n");
      window.setTimeout(() => synth.dispose(), 500);
    } catch {
      // Ignore preview failures when Web Audio is unavailable.
    }
  }

  updateMix(tracks: Track[]): void {
    for (const track of tracks) {
      const node = this.gains.get(track.id);
      if (node) {
        node.gain.value = effectiveTrackGain(track, tracks);
      }
    }
  }

  setBpm(bpm: number): void {
    if (this.tone) {
      this.tone.getTransport().bpm.value = bpm;
    }
  }

  getCurrentBeat(bpm: number): number {
    if (!this.tone) {
      return 0;
    }
    return secondsToBeats(this.tone.getTransport().seconds, bpm);
  }

  stop(): void {
    if (this.tone) {
      const transport = this.tone.getTransport();
      transport.stop();
      transport.cancel();
      transport.position = 0;
    }
    for (const part of this.parts) {
      part.dispose();
    }
    for (const player of this.players) {
      player.unsync();
      player.dispose();
    }
    for (const synth of this.synths.values()) {
      synth.dispose();
    }
    for (const gain of this.gains.values()) {
      gain.dispose();
    }
    this.metronomeLoop?.dispose();
    this.metronomeLoop = null;
    this.metronomeSynth?.dispose();
    this.metronomeSynth = null;
    this.parts = [];
    this.players = [];
    this.synths.clear();
    this.gains.clear();
  }

  dispose(): void {
    this.stop();
    this.masterBus?.dispose();
    this.compressor?.dispose();
    this.limiter?.dispose();
    this.masterBus = null;
    this.compressor = null;
    this.limiter = null;
  }
}
