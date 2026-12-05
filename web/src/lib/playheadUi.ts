/**
 * Helpers that keep high-frequency transport ticks from freezing the Vue UI.
 *
 * Audio engines update playhead position on every animation frame. Writing those
 * values straight into reactive Pinia state forces Vue to re-render large
 * trees (piano roll canvas, channel rack step cells, transport LCD) ~60 times
 * per second. Throttling the reactive publish rate keeps the UI responsive
 * while playback remains sample-accurate inside Tone.js.
 */

export const DEFAULT_PLAYHEAD_UI_INTERVAL_MS = 50;

export interface PlayheadUiGate {
  /** Returns true when the caller should publish the latest beat to Vue state. */
  shouldPublish(nowMs?: number): boolean;
  /** Force the next tick to publish (e.g. on seek / stop). */
  flush(): void;
  /** Reset timing state. */
  reset(): void;
}

export function createPlayheadUiGate(
  intervalMs: number = DEFAULT_PLAYHEAD_UI_INTERVAL_MS,
): PlayheadUiGate {
  const minInterval = Math.max(0, intervalMs);
  let lastPublishMs = Number.NEGATIVE_INFINITY;
  let forceNext = true;

  return {
    shouldPublish(nowMs = typeof performance !== "undefined" ? performance.now() : Date.now()) {
      if (forceNext || nowMs - lastPublishMs >= minInterval) {
        lastPublishMs = nowMs;
        forceNext = false;
        return true;
      }
      return false;
    },
    flush() {
      forceNext = true;
    },
    reset() {
      lastPublishMs = Number.NEGATIVE_INFINITY;
      forceNext = true;
    },
  };
}
