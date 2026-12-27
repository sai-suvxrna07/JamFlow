import * as Tone from "tone";

/** Presence band that tends to make default synths feel glassy. */
export const MASTER_PRESENCE_HZ = 4500;
export const MASTER_PRESENCE_CUT_DB = -3.4;
/** High shelf that rolls off air above 7 kHz. */
export const MASTER_SHELF_HZ = 7000;
export const MASTER_SHELF_CUT_DB = -4.8;
export const MASTER_LOWPASS_HZ = 11500;
export const TRACK_SHELF_HZ = 7000;
export const TRACK_SHELF_CUT_DB = -2.4;
/** Reverb / delay return damping so tails stay warm instead of fizzy. */
export const REVERB_RETURN_LPF_HZ = 3200;
export const DELAY_RETURN_LPF_HZ = 3400;

export interface MasterWarmthChain {
  input: Tone.Gain;
  output: Tone.Limiter;
  nodes: Tone.ToneAudioNode[];
  dispose: () => void;
}

function disposeNode(node: Tone.ToneAudioNode): void {
  try {
    node.disconnect();
    node.dispose();
  } catch {
    // Ignore teardown races in restricted audio contexts.
  }
}

/**
 * Warm master bus: presence dip, high-shelf roll-off, gentle low-pass,
 * low-mid body, glue compression, and a limiter that rounds peaks.
 */
export function createMasterWarmthChain(): MasterWarmthChain {
  const input = new Tone.Gain(1);
  const presence = new Tone.Filter({
    type: "peaking",
    frequency: MASTER_PRESENCE_HZ,
    Q: 1.15,
    gain: MASTER_PRESENCE_CUT_DB,
  });
  const shelf = new Tone.Filter({
    type: "highshelf",
    frequency: MASTER_SHELF_HZ,
    gain: MASTER_SHELF_CUT_DB,
  });
  const air = new Tone.Filter({
    type: "lowpass",
    frequency: MASTER_LOWPASS_HZ,
    Q: 0.6,
    rolloff: -12,
  });
  const body = new Tone.EQ3({
    low: 1.6,
    mid: 0.5,
    high: -2.0,
    lowFrequency: 280,
    highFrequency: 3200,
  });
  const glue = new Tone.Compressor({
    threshold: -16,
    ratio: 2.4,
    attack: 0.018,
    release: 0.18,
    knee: 18,
  });
  const limiter = new Tone.Limiter(-1.0);

  input.connect(presence);
  presence.connect(shelf);
  shelf.connect(air);
  air.connect(body);
  body.connect(glue);
  glue.connect(limiter);

  const nodes: Tone.ToneAudioNode[] = [input, presence, shelf, air, body, glue, limiter];
  return {
    input,
    output: limiter,
    nodes,
    dispose: () => {
      for (const node of nodes) disposeNode(node);
    },
  };
}

/** Gentle per-track high-shelf so individual channels are less brittle. */
export function createTrackToneFilter(): Tone.Filter {
  return new Tone.Filter({
    type: "highshelf",
    frequency: TRACK_SHELF_HZ,
    gain: TRACK_SHELF_CUT_DB,
  });
}

export function createFxReturnDamper(kind: "reverb" | "delay"): Tone.Filter {
  return new Tone.Filter({
    type: "lowpass",
    frequency: kind === "reverb" ? REVERB_RETURN_LPF_HZ : DELAY_RETURN_LPF_HZ,
    Q: 0.7,
    rolloff: -24,
  });
}

/** Low-pass cutoff for un-preset fallback synths, keyed by waveform brightness. */
export function fallbackSynthCutoffHz(waveform: string): number {
  switch (waveform) {
    case "sine":
      return 5200;
    case "triangle":
      return 3600;
    case "square":
      return 2400;
    case "sawtooth":
    default:
      return 2600;
  }
}
