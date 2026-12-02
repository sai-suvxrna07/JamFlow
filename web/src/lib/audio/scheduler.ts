import type { Channel, Pattern, PatternStep } from "../api";

export interface ScheduledNoteEvent {
  channelId: string;
  beat: number;
  durationBeats: number;
  pitch: number;
  velocity: number;
  stepIndex: number | null;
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
