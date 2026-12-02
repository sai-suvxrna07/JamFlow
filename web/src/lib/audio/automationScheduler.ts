import type {
  AutomationClip,
  AutomationCurveType,
  AutomationPoint,
  PlaylistItem,
  PlaylistLane,
} from "../api";

export interface AutomationSegment {
  startBeat: number;
  endBeat: number;
  startValue: number;
  endValue: number;
  curve: AutomationCurveType;
  tension: number;
}

export interface CompiledAutomationEvent {
  beat: number;
  clipId: string;
  targetType: AutomationClip["target_type"];
  targetId: string;
  paramPath: string;
  value: number;
  rampToBeat?: number;
  rampToValue?: number;
}

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val));
}

export function sortAndClampPoints(
  points: AutomationPoint[],
  minVal: number,
  maxVal: number,
): AutomationPoint[] {
  return [...points]
    .map((pt) => ({
      beat: Math.max(0, Number(pt.beat)),
      value: clamp(Number(pt.value), minVal, maxVal),
      curve: pt.curve ?? "linear",
      tension: clamp(Number(pt.tension ?? 0), -1, 1),
    }))
    .sort((a, b) => a.beat - b.beat);
}

/**
 * Evaluate a single segment between p0 and p1 at normalized progress t in [0, 1].
 */
export function interpolateSegmentValue(
  startValue: number,
  endValue: number,
  t: number,
  curve: AutomationCurveType = "linear",
  tension = 0,
): number {
  const u = clamp(t, 0, 1);
  if (curve === "hold") {
    return u >= 1 ? endValue : startValue;
  }
  if (curve === "smooth") {
    // Smoothstep modulated by tension (-1..1 biases curvature exponential/logarithmic)
    const smooth = u * u * (3 - 2 * u);
    const exp = Math.pow(2, clamp(tension, -1, 1) * 1.5);
    const shaped = Math.pow(smooth, exp);
    return startValue + (endValue - startValue) * shaped;
  }
  // Linear with optional tension power warp
  const clampedTension = clamp(tension, -1, 1);
  const shaped = clampedTension === 0 ? u : Math.pow(u, Math.pow(2, clampedTension * 1.5));
  return startValue + (endValue - startValue) * shaped;
}

/**
 * Evaluate an AutomationClip at a clip-local beat offset.
 */
export function evaluateAutomationClip(clip: AutomationClip, localBeat: number): number {
  const pts = sortAndClampPoints(clip.points_json, clip.min_val, clip.max_val);
  if (pts.length === 0) {
    return (clip.min_val + clip.max_val) * 0.5;
  }
  if (localBeat <= pts[0].beat) {
    return pts[0].value;
  }
  const last = pts[pts.length - 1];
  if (localBeat >= last.beat) {
    return last.value;
  }

  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i];
    const p1 = pts[i + 1];
    if (localBeat >= p0.beat && localBeat <= p1.beat) {
      const span = p1.beat - p0.beat;
      if (span <= 1e-6) return p1.value;
      const t = (localBeat - p0.beat) / span;
      return clamp(
        interpolateSegmentValue(p0.value, p1.value, t, p0.curve, p0.tension ?? 0),
        clip.min_val,
        clip.max_val,
      );
    }
  }
  return last.value;
}

/**
 * Evaluate an AutomationClip placed as a PlaylistItem at an absolute song beat.
 * Returns null if songBeat lies outside [item.start_beat, item.start_beat + item.length_beats].
 */
export function evaluateAutomationAtSongBeat(
  clip: AutomationClip,
  item: Pick<PlaylistItem, "start_beat" | "length_beats" | "offset_beats">,
  songBeat: number,
): number | null {
  const itemEnd = item.start_beat + item.length_beats;
  if (songBeat < item.start_beat || songBeat > itemEnd) {
    return null;
  }
  const localBeat = songBeat - item.start_beat + (item.offset_beats ?? 0);
  return evaluateAutomationClip(clip, localBeat);
}

/**
 * Slice an AutomationClip placed on a Playlist item into song-beat segments clipped strictly
 * to [loopStartBeat, loopEndBeat], ensuring clean loop wraps & seek recalculation with no stale ramps.
 */
export function sliceAutomationSegmentsForLoop(
  clip: AutomationClip,
  item: Pick<PlaylistItem, "start_beat" | "length_beats" | "offset_beats">,
  loopStartBeat: number,
  loopEndBeat: number,
): AutomationSegment[] {
  const winStart = Math.max(item.start_beat, loopStartBeat);
  const winEnd = Math.min(item.start_beat + item.length_beats, loopEndBeat);
  if (winEnd <= winStart) {
    return [];
  }

  const pts = sortAndClampPoints(clip.points_json, clip.min_val, clip.max_val);
  if (pts.length === 0) {
    const mid = (clip.min_val + clip.max_val) * 0.5;
    return [
      {
        startBeat: winStart,
        endBeat: winEnd,
        startValue: mid,
        endValue: mid,
        curve: "hold",
        tension: 0,
      },
    ];
  }

  const offset = item.offset_beats ?? 0;
  // Collect all unique song-beat boundaries inside [winStart, winEnd]
  const boundaries = new Set<number>([winStart, winEnd]);
  for (const pt of pts) {
    const songBeat = item.start_beat + (pt.beat - offset);
    if (songBeat > winStart && songBeat < winEnd) {
      boundaries.add(songBeat);
    }
  }
  const sortedBounds = [...boundaries].sort((a, b) => a - b);

  const segments: AutomationSegment[] = [];
  for (let i = 0; i < sortedBounds.length - 1; i++) {
    const b0 = sortedBounds[i];
    const b1 = sortedBounds[i + 1];
    if (b1 - b0 <= 1e-6) continue;

    const local0 = b0 - item.start_beat + offset;
    const local1 = b1 - item.start_beat + offset;

    // Determine governing curve from the latest point at or before local0
    let curve: AutomationCurveType = "linear";
    let tension = 0;
    for (const pt of pts) {
      if (pt.beat <= local0 + 1e-6) {
        curve = pt.curve;
        tension = pt.tension ?? 0;
      } else {
        break;
      }
    }

    const v0 = evaluateAutomationClip(clip, local0);
    const v1 = curve === "hold" ? v0 : evaluateAutomationClip(clip, local1);
    segments.push({
      startBeat: b0,
      endBeat: b1,
      startValue: v0,
      endValue: v1,
      curve,
      tension,
    });
  }

  return segments;
}

/**
 * Compile all active (unmuted) playlist automation items within [loopStartBeat, loopEndBeat]
 * into densely sampled events (for smooth/curved segments) and exact breakpoint events
 * ready for Tone.Transport scheduling or Tone.Offline WAV bounce.
 */
export function compileSongAutomationEvents(
  lanes: PlaylistLane[],
  automationClips: AutomationClip[],
  loopStartBeat: number,
  loopEndBeat: number,
  curveSubdivisionBeats = 0.25,
): CompiledAutomationEvent[] {
  if (automationClips.length === 0) return [];
  const clipMap = new Map(automationClips.map((c) => [c.id, c]));
  const anySolo = lanes.some((l) => l.solo);
  const events: CompiledAutomationEvent[] = [];

  for (const lane of lanes) {
    const audible = !lane.muted && (!anySolo || lane.solo);
    if (!audible) continue;

    for (const item of lane.items) {
      if (item.kind !== "automation" || !item.automation_clip_id) continue;
      const clip = clipMap.get(item.automation_clip_id);
      if (!clip) continue;

      const segments = sliceAutomationSegmentsForLoop(clip, item, loopStartBeat, loopEndBeat);
      for (const seg of segments) {
        if (seg.curve === "hold") {
          events.push({
            beat: seg.startBeat,
            clipId: clip.id,
            targetType: clip.target_type,
            targetId: clip.target_id,
            paramPath: clip.param_path,
            value: seg.startValue,
          });
        } else if (seg.curve === "linear" && Math.abs(seg.tension) < 1e-4) {
          events.push({
            beat: seg.startBeat,
            clipId: clip.id,
            targetType: clip.target_type,
            targetId: clip.target_id,
            paramPath: clip.param_path,
            value: seg.startValue,
            rampToBeat: seg.endBeat,
            rampToValue: seg.endValue,
          });
        } else {
          // Subdivide smooth or tension-warped segments into tight linear micro-ramps
          const span = seg.endBeat - seg.startBeat;
          const steps = Math.max(2, Math.ceil(span / Math.max(0.0625, curveSubdivisionBeats)));
          for (let s = 0; s < steps; s++) {
            const t0 = s / steps;
            const t1 = (s + 1) / steps;
            const sb0 = seg.startBeat + span * t0;
            const sb1 = seg.startBeat + span * t1;
            const sv0 = evaluateAutomationAtSongBeat(clip, item, sb0) ?? seg.startValue;
            const sv1 = evaluateAutomationAtSongBeat(clip, item, sb1) ?? seg.endValue;
            events.push({
              beat: sb0,
              clipId: clip.id,
              targetType: clip.target_type,
              targetId: clip.target_id,
              paramPath: clip.param_path,
              value: sv0,
              rampToBeat: sb1,
              rampToValue: sv1,
            });
          }
        }
      }
    }
  }

  events.sort((a, b) => a.beat - b.beat);
  return events;
}

/**
 * Evaluate the effective automated value for a specific target & parameter at an exact song beat.
 * Used by both realtime seek recalculation and offline WAV bounce.
 */
export function resolveAutomatedParamAtBeat(
  lanes: PlaylistLane[],
  automationClips: AutomationClip[],
  targetType: AutomationClip["target_type"],
  targetId: string,
  paramPath: string,
  songBeat: number,
): number | null {
  if (automationClips.length === 0) return null;
  const clipMap = new Map(automationClips.map((c) => [c.id, c]));
  const anySolo = lanes.some((l) => l.solo);

  let resolved: number | null = null;
  for (const lane of lanes) {
    if (lane.muted || (anySolo && !lane.solo)) continue;
    for (const item of lane.items) {
      if (item.kind !== "automation" || !item.automation_clip_id) continue;
      const clip = clipMap.get(item.automation_clip_id);
      if (
        !clip ||
        clip.target_type !== targetType ||
        clip.target_id !== targetId ||
        clip.param_path !== paramPath
      ) {
        continue;
      }
      const val = evaluateAutomationAtSongBeat(clip, item, songBeat);
      if (val !== null) {
        resolved = val;
      }
    }
  }
  return resolved;
}
