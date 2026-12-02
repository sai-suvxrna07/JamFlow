import type { Channel, Pattern, PatternStep, PlaylistLane } from "../api";

export interface ScheduledNoteEvent {
  channelId: string;
  beat: number;
  durationBeats: number;
  pitch: number;
  velocity: number;
  stepIndex: number | null;
}

export interface ScheduledAudioClipEvent {
  itemId: string;
  laneId: string;
  url: string;
  startBeat: number;
  lengthBeats: number;
  offsetBeats: number;
}

export interface SongSchedule {
  notes: ScheduledNoteEvent[];
  audioClips: ScheduledAudioClipEvent[];
  totalBeats: number;
}

export const STEPS_PER_BEAT = 4; // 16th-note resolution (16 steps = 4 beats = 1 bar in 4/4)

export function stepCountToBeats(stepCount: 16 | 32 | 64): number {
  return stepCount / STEPS_PER_BEAT;
}

export function createEmptySteps(stepCount: number): PatternStep[] {
  return Array.from({ length: stepCount }, () => ({
    active: false,
    velocity: 0.85,
    pitch_offset: 0,
  }));
}

export function resizeSteps(steps: PatternStep[], nextCount: number): PatternStep[] {
  if (steps.length === nextCount) {
    return steps.map((step) => ({ ...step }));
  }
  if (steps.length > nextCount) {
    return steps.slice(0, nextCount).map((step) => ({ ...step }));
  }
  const padded = steps.map((step) => ({ ...step }));
  while (padded.length < nextCount) {
    padded.push({ active: false, velocity: 0.85, pitch_offset: 0 });
  }
  return padded;
}

export function buildStepFill(stepCount: number, interval: 2 | 4 | 8): PatternStep[] {
  return Array.from({ length: stepCount }, (_, idx) => ({
    active: idx % interval === 0,
    velocity: idx % 4 === 0 ? 0.92 : 0.78,
    pitch_offset: 0,
  }));
}

/**
 * Computes exact beat position for a 16th-note step with FL-style swing.
 * Odd 16th-note steps (1, 3, 5, ...) shift forward up to +50% of a step (triplet feel at swing ~0.66).
 */
export function computeStepBeat(stepIndex: number, swing: number): number {
  const stepDuration = 1 / STEPS_PER_BEAT; // 0.25 beats
  const clampedSwing = Math.max(0, Math.min(1, swing));
  const baseBeat = stepIndex * stepDuration;
  if (stepIndex % 2 === 1 && clampedSwing > 0) {
    const swingOffset = clampedSwing * 0.5 * stepDuration;
    return Number((baseBeat + swingOffset).toFixed(6));
  }
  return Number(baseBeat.toFixed(6));
}

export function isChannelAudible(channel: Channel, anySolo: boolean): boolean {
  if (channel.muted) return false;
  if (anySolo && !channel.solo) return false;
  return true;
}

export function getChannelRootNote(channel: Channel): number {
  const raw = channel.instrument_json?.rootNote;
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return Math.max(0, Math.min(127, Math.round(raw)));
  }
  return channel.kind === "synth" || channel.kind === "fm_synth" ? 60 : 60;
}

export function compilePatternSchedule(
  pattern: Pattern,
  channels: Channel[],
  projectSwing = 0,
): ScheduledNoteEvent[] {
  const events: ScheduledNoteEvent[] = [];
  const anySolo = channels.some((ch) => ch.solo);
  const effectiveSwing = Math.max(0, Math.min(1, pattern.swing > 0 ? pattern.swing : projectSwing));
  const stepDuration = 1 / STEPS_PER_BEAT;
  const maxBeats = Math.max(
    stepDuration,
    pattern.length_beats || stepCountToBeats(pattern.step_count),
  );

  for (const channel of channels) {
    if (!isChannelAudible(channel, anySolo)) continue;
    const chData = pattern.channel_data[channel.id];
    if (!chData) continue;

    const rootNote = getChannelRootNote(channel);
    const steps = chData.steps ?? [];
    for (let i = 0; i < Math.min(steps.length, pattern.step_count); i++) {
      const step = steps[i];
      if (!step || !step.active) continue;
      const beat = computeStepBeat(i, effectiveSwing);
      if (beat >= maxBeats) continue;
      const pitch = Math.max(0, Math.min(127, rootNote + (step.pitch_offset ?? 0)));
      const velocity = Math.max(0.05, Math.min(1, step.velocity ?? 0.85));
      events.push({
        channelId: channel.id,
        beat,
        durationBeats: stepDuration * 0.9,
        pitch,
        velocity,
        stepIndex: i,
      });
    }

    const notes = chData.notes ?? [];
    for (const note of notes) {
      if (note.start < 0 || note.start >= maxBeats) continue;
      events.push({
        channelId: channel.id,
        beat: Number(note.start.toFixed(6)),
        durationBeats: Math.max(0.0625, Math.min(note.duration, maxBeats - note.start)),
        pitch: Math.max(0, Math.min(127, Math.round(note.pitch))),
        velocity: Math.max(0.05, Math.min(1, note.velocity ?? 0.8)),
        stepIndex: null,
      });
    }
  }

  events.sort(
    (a, b) => a.beat - b.beat || a.channelId.localeCompare(b.channelId) || a.pitch - b.pitch,
  );
  return events;
}

export function isLaneAudible(lane: PlaylistLane, anyLaneSolo: boolean): boolean {
  if (lane.muted) return false;
  if (anyLaneSolo && !lane.solo) return false;
  return true;
}

/**
 * Compiles all audible Playlist lanes and items into an absolute-beat SONG schedule.
 * Pattern items longer than their source pattern tile cleanly; offset_beats slices into the pattern.
 */
export function compileSongSchedule(
  lanes: PlaylistLane[],
  patterns: Pattern[],
  channels: Channel[],
  projectSwing = 0,
): SongSchedule {
  const patternMap = new Map<string, Pattern>();
  for (const p of patterns) {
    patternMap.set(p.id, p);
  }
  const compiledCache = new Map<string, { events: ScheduledNoteEvent[]; lengthBeats: number }>();
  const getCompiledPattern = (patternId: string) => {
    const cached = compiledCache.get(patternId);
    if (cached) return cached;
    const pat = patternMap.get(patternId);
    if (!pat) return null;
    const lengthBeats = Math.max(0.25, pat.length_beats || stepCountToBeats(pat.step_count));
    const built = {
      events: compilePatternSchedule(pat, channels, projectSwing),
      lengthBeats,
    };
    compiledCache.set(patternId, built);
    return built;
  };

  const anyLaneSolo = lanes.some((lane) => lane.solo);
  const notes: ScheduledNoteEvent[] = [];
  const audioClips: ScheduledAudioClipEvent[] = [];
  let maxEndBeat = 0;

  for (const lane of lanes) {
    if (!isLaneAudible(lane, anyLaneSolo)) continue;
    for (const item of lane.items) {
      const itemStart = Math.max(0, item.start_beat);
      const itemLength = Math.max(0.25, item.length_beats);
      const itemEnd = itemStart + itemLength;
      if (itemEnd > maxEndBeat) maxEndBeat = itemEnd;

      if (item.kind === "pattern" && item.pattern_id) {
        const compiled = getCompiledPattern(item.pattern_id);
        if (!compiled) continue;
        const patLen = compiled.lengthBeats;
        const offset = Math.max(0, item.offset_beats || 0);
        // Tile pattern cycles from offset through offset + itemLength
        const firstCycle = Math.floor(offset / patLen);
        const lastCycle = Math.floor((offset + itemLength - 1e-6) / patLen);

        for (let cycle = firstCycle; cycle <= lastCycle; cycle++) {
          const cycleOrigin = cycle * patLen;
          for (const ev of compiled.events) {
            const localPos = cycleOrigin + ev.beat - offset;
            if (localPos < -1e-6 || localPos >= itemLength - 1e-6) continue;
            const remaining = itemLength - Math.max(0, localPos);
            const clippedDur = Math.max(0.0625, Math.min(ev.durationBeats, remaining));
            notes.push({
              channelId: ev.channelId,
              beat: Number((itemStart + Math.max(0, localPos)).toFixed(6)),
              durationBeats: Number(clippedDur.toFixed(6)),
              pitch: ev.pitch,
              velocity: ev.velocity,
              stepIndex: null,
            });
          }
        }
      } else if (item.kind === "audio" && item.storage_path) {
        audioClips.push({
          itemId: item.id,
          laneId: lane.id,
          url: item.storage_path,
          startBeat: itemStart,
          lengthBeats: itemLength,
          offsetBeats: Math.max(0, item.offset_beats || 0),
        });
      }
    }
  }

  notes.sort(
    (a, b) => a.beat - b.beat || a.channelId.localeCompare(b.channelId) || a.pitch - b.pitch,
  );
  audioClips.sort((a, b) => a.startBeat - b.startBeat || a.itemId.localeCompare(b.itemId));

  // Snap totalBeats up to at least 4 bars (16 beats) or the next whole bar (4 beats)
  const totalBeats = maxEndBeat > 0 ? Math.max(4, Math.ceil(maxEndBeat / 4) * 4) : 16;
  return { notes, audioClips, totalBeats };
}
