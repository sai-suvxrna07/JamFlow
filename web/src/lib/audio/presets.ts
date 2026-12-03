import type { Channel, ChannelKind } from "../api";

export type InstrumentCategory =
  | "pianos_keys"
  | "bass_808"
  | "strings_orchestral"
  | "synths_guitars"
  | "drums_perc"
  | "fx_textures";

export interface InstrumentCategoryMeta {
  id: InstrumentCategory;
  label: string;
  shortLabel: string;
  color: string;
}

export const INSTRUMENT_CATEGORIES: InstrumentCategoryMeta[] = [
  { id: "pianos_keys", label: "Pianos & Keys", shortLabel: "Keys", color: "#38bdf8" },
  { id: "bass_808", label: "Sub-Bass & 808s", shortLabel: "Bass & 808", color: "#a78bfa" },
  {
    id: "strings_orchestral",
    label: "Strings & Orchestral",
    shortLabel: "Strings",
    color: "#fb7185",
  },
  {
    id: "synths_guitars",
    label: "Synths, Pads & Guitars",
    shortLabel: "Synths",
    color: "#2dd4bf",
  },
  { id: "drums_perc", label: "Drums & Percussion", shortLabel: "Drums", color: "#f97316" },
  { id: "fx_textures", label: "One-Shot FX & Textures", shortLabel: "FX", color: "#facc15" },
];

export type OscWaveSpec =
  | "sine"
  | "triangle"
  | "sawtooth"
  | "square"
  | "fatsine"
  | "fattriangle"
  | "fatsawtooth"
  | "fatsquare"
  | "pulse"
  | "custom";

export interface EnvelopeSpec {
  attack: number;
  decay: number;
  sustain: number;
  release: number;
}

export interface FilterSpec {
  type: BiquadFilterType;
  frequency: number;
  Q?: number;
  velocityCutoffBoost?: number;
}

export interface ModulationChainSpec {
  filter?: FilterSpec;
  highpassHz?: number;
  vibrato?: { frequency: number; depth: number };
  chorus?: { frequency: number; delayTime: number; depth: number; wet: number };
  tremolo?: { frequency: number; depth: number; spread?: number; wet?: number };
  distortion?: { amount: number; wet: number };
  bitcrushBits?: number;
  volumeDb?: number;
}

export interface PolyLayeredEngineSpec {
  archetype: "poly_layered";
  oscillator: {
    type: OscWaveSpec;
    count?: number;
    spread?: number;
    width?: number;
    partials?: number[];
  };
  envelope: EnvelopeSpec;
  layer?: {
    kind: "synth" | "fm";
    oscillatorType?: OscWaveSpec;
    harmonicity?: number;
    modulationIndex?: number;
    detuneSemitones?: number;
    envelope: EnvelopeSpec;
    volumeDb: number;
  };
  filterEnv?: {
    baseFrequency: number;
    octaves: number;
    attack: number;
    decay: number;
    sustain: number;
    release: number;
    Q?: number;
  };
  chain?: ModulationChainSpec;
}

export interface PolyFmEngineSpec {
  archetype: "poly_fm";
  harmonicity: number;
  modulationIndex: number;
  carrierType: "sine" | "triangle" | "sawtooth" | "square";
  modulatorType: "sine" | "triangle" | "sawtooth" | "square";
  envelope: EnvelopeSpec;
  modulationEnvelope: EnvelopeSpec;
  chain?: ModulationChainSpec;
}

export interface MonoSubEngineSpec {
  archetype: "mono_sub";
  mode: "mono_filter" | "membrane_808" | "poly_mono";
  oscillatorType?: OscWaveSpec;
  oscCount?: number;
  oscSpread?: number;
  portamento?: number;
  pitchDecay?: number;
  octaves?: number;
  envelope: EnvelopeSpec;
  filter?: {
    type: BiquadFilterType;
    Q: number;
    rolloff?: -12 | -24;
  };
  filterEnvelope?: {
    attack: number;
    decay: number;
    sustain: number;
    release: number;
    baseFrequency: number;
    octaves: number;
  };
  chain?: ModulationChainSpec;
}

export interface DrumSynthEngineSpec {
  archetype: "drum_synth";
  drumType: "kick" | "snare" | "clap" | "hat" | "rim" | "conga";
  baseFreq: number;
  pitchDecay?: number;
  octaves?: number;
  toneDecay: number;
  noiseType?: "white" | "pink" | "brown";
  noiseDecay?: number;
  noiseFilterType?: BiquadFilterType;
  noiseFilterFreq?: number;
  noiseFilterQ?: number;
  noiseLevelDb?: number;
  metalHarmonicity?: number;
  metalModIndex?: number;
  metalResonance?: number;
  metalOctaves?: number;
  chain?: ModulationChainSpec;
}

export interface FxSynthEngineSpec {
  archetype: "fx_synth";
  fxType: "riser" | "downlifter" | "sub_impact" | "vinyl_crackle";
  startFreq: number;
  endFreq: number;
  noiseType: "white" | "pink" | "brown";
  filterQ: number;
  durationSec: number;
  chain?: ModulationChainSpec;
}

export type PresetEngineSpec =
  | PolyLayeredEngineSpec
  | PolyFmEngineSpec
  | MonoSubEngineSpec
  | DrumSynthEngineSpec
  | FxSynthEngineSpec;

export interface InstrumentPreset {
  id: string;
  name: string;
  category: InstrumentCategory;
  tags: string[];
  description: string;
  channelKind: ChannelKind;
  color: string;
  rootNote: number;
  auditionNotes?: number[];
  auditionDurationSec?: number;
  engine: PresetEngineSpec;
}

export const BUILTIN_INSTRUMENT_PRESETS: InstrumentPreset[] = [
  // ── 1. PIANOS & KEYS ───────────────────────────────────────────────────────
  {
    id: "grand-piano",
    name: "Grand Piano",
    category: "pianos_keys",
    tags: ["piano", "acoustic", "warm", "concert", "keys", "ballad", "pop"],
    description: "Warm layered acoustic grand with hammer transient and velocity brightness",
    channelKind: "synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 71],
    auditionDurationSec: 0.7,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "custom", partials: [1, 0.52, 0.34, 0.18, 0.11, 0.06, 0.03] },
      envelope: { attack: 0.006, decay: 1.45, sustain: 0.18, release: 0.9 },
      layer: {
        kind: "fm",
        harmonicity: 3.0,
        modulationIndex: 2.8,
        envelope: { attack: 0.002, decay: 0.16, sustain: 0.0, release: 0.08 },
        volumeDb: -11,
      },
      chain: {
        filter: { type: "lowpass", frequency: 2800, Q: 0.9, velocityCutoffBoost: 3600 },
        chorus: { frequency: 0.9, delayTime: 3.2, depth: 0.22, wet: 0.14 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "electric-rhodes",
    name: "Electric Rhodes",
    category: "pianos_keys",
    tags: ["rhodes", "ep", "electric piano", "neo-soul", "rnb", "jazz", "lofi", "keys"],
    description: "Classic bell-tine electric piano with warm stereo tremolo",
    channelKind: "fm_synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 71],
    auditionDurationSec: 0.75,
    engine: {
      archetype: "poly_fm",
      harmonicity: 1,
      modulationIndex: 3.6,
      carrierType: "sine",
      modulatorType: "sine",
      envelope: { attack: 0.008, decay: 1.35, sustain: 0.26, release: 0.85 },
      modulationEnvelope: { attack: 0.003, decay: 0.32, sustain: 0.08, release: 0.2 },
      chain: {
        filter: { type: "lowpass", frequency: 2400, Q: 0.8, velocityCutoffBoost: 2400 },
        tremolo: { frequency: 4.2, depth: 0.32, spread: 140, wet: 0.45 },
        chorus: { frequency: 1.2, delayTime: 4.0, depth: 0.35, wet: 0.18 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "wurlitzer",
    name: "Wurlitzer EP",
    category: "pianos_keys",
    tags: ["wurlitzer", "wurli", "ep", "funk", "soul", "vintage", "keys"],
    description: "Reedy vintage electric piano with subtle tube bark and tremolo",
    channelKind: "fm_synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 70],
    auditionDurationSec: 0.6,
    engine: {
      archetype: "poly_fm",
      harmonicity: 2,
      modulationIndex: 5.2,
      carrierType: "triangle",
      modulatorType: "sine",
      envelope: { attack: 0.006, decay: 0.9, sustain: 0.22, release: 0.48 },
      modulationEnvelope: { attack: 0.002, decay: 0.22, sustain: 0.12, release: 0.14 },
      chain: {
        filter: { type: "lowpass", frequency: 2700, Q: 1.2, velocityCutoffBoost: 2800 },
        distortion: { amount: 0.18, wet: 0.24 },
        tremolo: { frequency: 5.6, depth: 0.4, spread: 90, wet: 0.42 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "lofi-felt-piano",
    name: "Lo-Fi Felt Piano",
    category: "pianos_keys",
    tags: ["lofi", "felt", "piano", "chill", "dusty", "intimate", "tape", "keys"],
    description: "Soft felt-muted upright piano with gentle tape wow and warmth",
    channelKind: "synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [57, 60, 64, 67],
    auditionDurationSec: 0.8,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "custom", partials: [1, 0.38, 0.14, 0.05, 0.02] },
      envelope: { attack: 0.018, decay: 1.2, sustain: 0.16, release: 0.85 },
      layer: {
        kind: "synth",
        oscillatorType: "sine",
        detuneSemitones: -12,
        envelope: { attack: 0.025, decay: 0.9, sustain: 0.12, release: 0.7 },
        volumeDb: -13,
      },
      chain: {
        filter: { type: "lowpass", frequency: 1250, Q: 0.7, velocityCutoffBoost: 950 },
        vibrato: { frequency: 2.1, depth: 0.05 },
        distortion: { amount: 0.1, wet: 0.16 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "bright-pop-piano",
    name: "Bright Pop Piano",
    category: "pianos_keys",
    tags: ["piano", "bright", "pop", "house", "edm", "chords", "keys"],
    description: "Punchy studio pop/house piano that slices through dense mixes",
    channelKind: "synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 0.55,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "custom", partials: [1, 0.72, 0.54, 0.36, 0.24, 0.15, 0.09] },
      envelope: { attack: 0.003, decay: 0.95, sustain: 0.16, release: 0.45 },
      layer: {
        kind: "fm",
        harmonicity: 2.0,
        modulationIndex: 4.5,
        detuneSemitones: 12,
        envelope: { attack: 0.002, decay: 0.14, sustain: 0.0, release: 0.06 },
        volumeDb: -12,
      },
      chain: {
        filter: { type: "lowpass", frequency: 4800, Q: 1.1, velocityCutoffBoost: 4200 },
        highpassHz: 95,
        chorus: { frequency: 1.4, delayTime: 2.5, depth: 0.2, wet: 0.16 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "clav-harpsichord",
    name: "Clav / Harpsichord",
    category: "pianos_keys",
    tags: ["clav", "clavinet", "harpsichord", "funk", "baroque", "plucky", "keys"],
    description: "Snappy plucked pulse-wave clavinet and baroque harpsichord",
    channelKind: "synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67],
    auditionDurationSec: 0.38,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "pulse", width: 0.22 },
      envelope: { attack: 0.002, decay: 0.32, sustain: 0.06, release: 0.16 },
      filterEnv: {
        baseFrequency: 420,
        octaves: 3.4,
        attack: 0.002,
        decay: 0.22,
        sustain: 0.15,
        release: 0.12,
        Q: 2.6,
      },
      chain: {
        highpassHz: 180,
        distortion: { amount: 0.14, wet: 0.2 },
        volumeDb: -4,
      },
    },
  },
  {
    id: "warm-organ",
    name: "Warm Organ",
    category: "pianos_keys",
    tags: ["organ", "hammond", "b3", "gospel", "house", "jazz", "keys"],
    description: "Rich drawbar organ partials with lush rotary vibrato",
    channelKind: "synth",
    color: "#38bdf8",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 0.75,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "custom", partials: [1, 0.78, 0.56, 0.35, 0.22, 0.14, 0.08, 0.05] },
      envelope: { attack: 0.015, decay: 0.05, sustain: 0.92, release: 0.18 },
      chain: {
        filter: { type: "lowpass", frequency: 3400, Q: 0.7 },
        vibrato: { frequency: 5.8, depth: 0.09 },
        chorus: { frequency: 2.2, delayTime: 3.8, depth: 0.55, wet: 0.35 },
        volumeDb: -4,
      },
    },
  },

  // ── 2. SUB-BASS & 808S ─────────────────────────────────────────────────────
  {
    id: "pure-sine-sub",
    name: "Deep Pure Sine Sub",
    category: "bass_808",
    tags: ["sub", "sine", "bass", "clean", "deep", "rnb", "ukg"],
    description: "Chest-rattling pure fundamental sine sub with subtle 2nd harmonic warmth",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.65,
    engine: {
      archetype: "mono_sub",
      mode: "mono_filter",
      oscillatorType: "sine",
      portamento: 0.025,
      envelope: { attack: 0.01, decay: 0.2, sustain: 0.9, release: 0.28 },
      filter: { type: "lowpass", Q: 0.8, rolloff: -24 },
      filterEnvelope: {
        attack: 0.01,
        decay: 0.2,
        sustain: 0.8,
        release: 0.25,
        baseFrequency: 180,
        octaves: 1.0,
      },
      chain: {
        distortion: { amount: 0.04, wet: 0.12 },
        volumeDb: 0,
      },
    },
  },
  {
    id: "trap-808",
    name: "Trap 808",
    category: "bass_808",
    tags: ["808", "trap", "hiphop", "punchy", "sub", "bass"],
    description: "Hard-hitting trap 808 with punchy pitch-drop attack and long sub tail",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.75,
    engine: {
      archetype: "mono_sub",
      mode: "membrane_808",
      pitchDecay: 0.045,
      octaves: 2.6,
      envelope: { attack: 0.002, decay: 0.85, sustain: 0.35, release: 0.45 },
      chain: {
        filter: { type: "lowpass", frequency: 420, Q: 1.0 },
        distortion: { amount: 0.2, wet: 0.28 },
        volumeDb: 0,
      },
    },
  },
  {
    id: "saturated-808",
    name: "Saturated / Distorted 808",
    category: "bass_808",
    tags: ["808", "distorted", "saturated", "phonk", "trap", "aggressive", "bass"],
    description: "Overdriven harmonic 808 that hits hard on both subs and laptop speakers",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.7,
    engine: {
      archetype: "mono_sub",
      mode: "membrane_808",
      pitchDecay: 0.04,
      octaves: 3.1,
      envelope: { attack: 0.002, decay: 0.78, sustain: 0.4, release: 0.35 },
      chain: {
        distortion: { amount: 0.62, wet: 0.65 },
        filter: { type: "lowpass", frequency: 1100, Q: 1.4 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "glide-808",
    name: "Glide / Slide 808",
    category: "bass_808",
    tags: ["808", "glide", "slide", "drill", "uk drill", "portamento", "bass"],
    description: "Smooth portamento-gliding drill 808 with warm low-mid grit",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36, 48],
    auditionDurationSec: 0.65,
    engine: {
      archetype: "mono_sub",
      mode: "mono_filter",
      oscillatorType: "triangle",
      portamento: 0.11,
      envelope: { attack: 0.006, decay: 0.65, sustain: 0.55, release: 0.32 },
      filter: { type: "lowpass", Q: 1.5, rolloff: -24 },
      filterEnvelope: {
        attack: 0.004,
        decay: 0.24,
        sustain: 0.3,
        release: 0.25,
        baseFrequency: 170,
        octaves: 2.2,
      },
      chain: {
        distortion: { amount: 0.32, wet: 0.42 },
        volumeDb: -1,
      },
    },
  },
  {
    id: "dark-reese-bass",
    name: "Dark Reese Bass",
    category: "bass_808",
    tags: ["reese", "dnb", "dark", "trap", "cinematic", "detuned", "bass"],
    description: "Thick detuned supersaw sub-bass with swirling dark lowpass modulation",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.8,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 3, spread: 28 },
      envelope: { attack: 0.04, decay: 0.3, sustain: 0.85, release: 0.45 },
      chain: {
        filter: { type: "lowpass", frequency: 480, Q: 2.2, velocityCutoffBoost: 420 },
        chorus: { frequency: 0.8, delayTime: 4.5, depth: 0.6, wet: 0.38 },
        distortion: { amount: 0.22, wet: 0.28 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "moog-analog-sub",
    name: "Warm Moog Analog Sub",
    category: "bass_808",
    tags: ["moog", "analog", "sub", "warm", "synthwave", "pop", "bass"],
    description: "Classic fat analog ladder-filter bass with woody punch and warmth",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.6,
    engine: {
      archetype: "mono_sub",
      mode: "mono_filter",
      oscillatorType: "fatsawtooth",
      oscCount: 2,
      oscSpread: 12,
      portamento: 0.04,
      envelope: { attack: 0.008, decay: 0.35, sustain: 0.65, release: 0.22 },
      filter: { type: "lowpass", Q: 2.4, rolloff: -24 },
      filterEnvelope: {
        attack: 0.006,
        decay: 0.28,
        sustain: 0.24,
        release: 0.2,
        baseFrequency: 140,
        octaves: 2.9,
      },
      chain: {
        distortion: { amount: 0.16, wet: 0.22 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "acid-303-bass",
    name: "Acid 303 Bass",
    category: "bass_808",
    tags: ["303", "acid", "techno", "house", "resonant", "squelch", "bass"],
    description: "Squelchy high-resonance acid synth bass with snappy filter sweep",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36, 43],
    auditionDurationSec: 0.45,
    engine: {
      archetype: "mono_sub",
      mode: "mono_filter",
      oscillatorType: "sawtooth",
      portamento: 0.06,
      envelope: { attack: 0.004, decay: 0.24, sustain: 0.3, release: 0.12 },
      filter: { type: "lowpass", Q: 7.2, rolloff: -24 },
      filterEnvelope: {
        attack: 0.004,
        decay: 0.2,
        sustain: 0.1,
        release: 0.1,
        baseFrequency: 180,
        octaves: 3.8,
      },
      chain: {
        distortion: { amount: 0.34, wet: 0.38 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "punchy-fm-bass",
    name: "Punchy FM Bass",
    category: "bass_808",
    tags: ["fm", "house", "deep house", "garage", "punchy", "donk", "bass"],
    description: "Snappy metallic-punch FM bass ideal for House, UKG, and Synthpop",
    channelKind: "fm_synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.45,
    engine: {
      archetype: "poly_fm",
      harmonicity: 2,
      modulationIndex: 9.5,
      carrierType: "sine",
      modulatorType: "sine",
      envelope: { attack: 0.003, decay: 0.38, sustain: 0.25, release: 0.14 },
      modulationEnvelope: { attack: 0.002, decay: 0.14, sustain: 0.05, release: 0.08 },
      chain: {
        filter: { type: "lowpass", frequency: 1400, Q: 1.1, velocityCutoffBoost: 1200 },
        volumeDb: -1,
      },
    },
  },
  {
    id: "pluck-synth-bass",
    name: "Pluck Synth Bass",
    category: "bass_808",
    tags: ["pluck", "synth", "pop", "synthwave", "tight", "bass"],
    description: "Tight, punchy sawtooth synth bass pluck with crisp low-mid knock",
    channelKind: "synth",
    color: "#a78bfa",
    rootNote: 36,
    auditionNotes: [36],
    auditionDurationSec: 0.35,
    engine: {
      archetype: "mono_sub",
      mode: "poly_mono",
      oscillatorType: "sawtooth",
      envelope: { attack: 0.003, decay: 0.26, sustain: 0.12, release: 0.12 },
      filter: { type: "lowpass", Q: 1.8, rolloff: -24 },
      filterEnvelope: {
        attack: 0.002,
        decay: 0.16,
        sustain: 0.08,
        release: 0.1,
        baseFrequency: 160,
        octaves: 3.1,
      },
      chain: { volumeDb: -2 },
    },
  },
  {
    id: "picked-electric-bass",
    name: "Picked Electric Bass",
    category: "bass_808",
    tags: ["electric bass", "picked", "rock", "funk", "indie", "organic", "bass"],
    description: "Round, warm picked bass guitar with string-attack transient",
    channelKind: "fm_synth",
    color: "#a78bfa",
    rootNote: 40,
    auditionNotes: [40],
    auditionDurationSec: 0.5,
    engine: {
      archetype: "poly_fm",
      harmonicity: 1.5,
      modulationIndex: 4.2,
      carrierType: "triangle",
      modulatorType: "sawtooth",
      envelope: { attack: 0.005, decay: 0.52, sustain: 0.32, release: 0.18 },
      modulationEnvelope: { attack: 0.002, decay: 0.08, sustain: 0.02, release: 0.05 },
      chain: {
        filter: { type: "lowpass", frequency: 920, Q: 1.3, velocityCutoffBoost: 900 },
        distortion: { amount: 0.12, wet: 0.18 },
        volumeDb: -1,
      },
    },
  },

  // ── 3. STRINGS & ORCHESTRAL ────────────────────────────────────────────────
  {
    id: "solo-violin",
    name: "Solo Violin",
    category: "strings_orchestral",
    tags: ["violin", "solo", "bowed", "orchestral", "strings", "expressive", "vibrato"],
    description: "Expressive bowed solo violin with gentle vibrato and resonant wood body",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 64,
    auditionNotes: [64, 67],
    auditionDurationSec: 0.85,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 2, spread: 8 },
      envelope: { attack: 0.14, decay: 0.3, sustain: 0.82, release: 0.42 },
      layer: {
        kind: "synth",
        oscillatorType: "triangle",
        detuneSemitones: 12,
        envelope: { attack: 0.18, decay: 0.25, sustain: 0.5, release: 0.35 },
        volumeDb: -16,
      },
      chain: {
        highpassHz: 210,
        filter: { type: "lowpass", frequency: 3400, Q: 1.8, velocityCutoffBoost: 1600 },
        vibrato: { frequency: 5.4, depth: 0.09 },
        volumeDb: -4,
      },
    },
  },
  {
    id: "lush-string-ensemble",
    name: "Lush String Ensemble",
    category: "strings_orchestral",
    tags: ["strings", "ensemble", "orchestral", "cinematic", "lush", "pad", "chords"],
    description: "Wide cinematic orchestral string section with slow bow bloom",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 1.0,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 4, spread: 24 },
      envelope: { attack: 0.3, decay: 0.4, sustain: 0.85, release: 0.9 },
      layer: {
        kind: "synth",
        oscillatorType: "fattriangle",
        detuneSemitones: -12,
        envelope: { attack: 0.36, decay: 0.4, sustain: 0.78, release: 0.95 },
        volumeDb: -10,
      },
      chain: {
        highpassHz: 110,
        filter: { type: "lowpass", frequency: 2800, Q: 0.9, velocityCutoffBoost: 1400 },
        vibrato: { frequency: 4.8, depth: 0.05 },
        chorus: { frequency: 1.1, delayTime: 4.5, depth: 0.55, wet: 0.38 },
        volumeDb: -5,
      },
    },
  },
  {
    id: "deep-cello",
    name: "Deep Cello",
    category: "strings_orchestral",
    tags: ["cello", "strings", "orchestral", "deep", "warm", "bowed", "cinematic"],
    description: "Warm low-register solo cello with resonant wood body and expressive vibrato",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 48,
    auditionNotes: [48],
    auditionDurationSec: 0.85,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 2, spread: 10 },
      envelope: { attack: 0.16, decay: 0.35, sustain: 0.84, release: 0.5 },
      chain: {
        highpassHz: 65,
        filter: { type: "lowpass", frequency: 1550, Q: 1.7, velocityCutoffBoost: 1100 },
        vibrato: { frequency: 4.6, depth: 0.08 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "pizzicato-strings",
    name: "Pizzicato Strings",
    category: "strings_orchestral",
    tags: ["pizzicato", "pizz", "strings", "orchestral", "pluck", "short"],
    description: "Crisp finger-plucked orchestral pizzicato strings",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 60,
    auditionNotes: [60, 64, 67],
    auditionDurationSec: 0.35,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fattriangle", count: 3, spread: 14 },
      envelope: { attack: 0.005, decay: 0.24, sustain: 0.02, release: 0.22 },
      filterEnv: {
        baseFrequency: 450,
        octaves: 2.8,
        attack: 0.004,
        decay: 0.16,
        sustain: 0.08,
        release: 0.14,
        Q: 1.9,
      },
      chain: {
        highpassHz: 140,
        volumeDb: -3,
      },
    },
  },
  {
    id: "harp-pluck",
    name: "Harp Pluck",
    category: "strings_orchestral",
    tags: ["harp", "orchestral", "pluck", "celestial", "shimmer", "strings"],
    description: "Sparkling concert harp with delicate upper harmonics and natural ring",
    channelKind: "fm_synth",
    color: "#fb7185",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 0.9,
    engine: {
      archetype: "poly_fm",
      harmonicity: 2,
      modulationIndex: 2.4,
      carrierType: "triangle",
      modulatorType: "sine",
      envelope: { attack: 0.005, decay: 1.25, sustain: 0.04, release: 1.1 },
      modulationEnvelope: { attack: 0.003, decay: 0.22, sustain: 0.02, release: 0.2 },
      chain: {
        filter: { type: "lowpass", frequency: 4400, Q: 0.8, velocityCutoffBoost: 2400 },
        chorus: { frequency: 1.0, delayTime: 3.0, depth: 0.25, wet: 0.2 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "cinematic-brass",
    name: "Cinematic Brass / Warm Horns",
    category: "strings_orchestral",
    tags: ["brass", "horns", "french horn", "cinematic", "orchestral", "epic", "trap"],
    description: "Bold orchestral brass swell with warm filter bloom and rich low-mids",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 55,
    auditionNotes: [55, 59, 62],
    auditionDurationSec: 0.85,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 3, spread: 16 },
      envelope: { attack: 0.09, decay: 0.35, sustain: 0.82, release: 0.42 },
      filterEnv: {
        baseFrequency: 340,
        octaves: 3.1,
        attack: 0.11,
        decay: 0.4,
        sustain: 0.58,
        release: 0.3,
        Q: 1.5,
      },
      chain: {
        distortion: { amount: 0.14, wet: 0.2 },
        chorus: { frequency: 0.8, delayTime: 3.5, depth: 0.3, wet: 0.22 },
        volumeDb: -4,
      },
    },
  },
  {
    id: "ethereal-choir-pad",
    name: "Ethereal Choir Pad",
    category: "strings_orchestral",
    tags: ["choir", "vocal", "ethereal", "pad", "ambient", "orchestral", "cinematic"],
    description: "Airy formant-shaped vocal choir pad with lush slow bloom",
    channelKind: "synth",
    color: "#fb7185",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 71],
    auditionDurationSec: 1.1,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "custom", partials: [1, 0.65, 0.22, 0.48, 0.32, 0.12, 0.08] },
      envelope: { attack: 0.45, decay: 0.5, sustain: 0.86, release: 1.2 },
      layer: {
        kind: "synth",
        oscillatorType: "fatsine",
        detuneSemitones: 12,
        envelope: { attack: 0.55, decay: 0.5, sustain: 0.6, release: 1.3 },
        volumeDb: -12,
      },
      chain: {
        highpassHz: 180,
        filter: { type: "lowpass", frequency: 2200, Q: 2.1, velocityCutoffBoost: 1200 },
        vibrato: { frequency: 4.5, depth: 0.07 },
        chorus: { frequency: 0.9, delayTime: 5.0, depth: 0.65, wet: 0.48 },
        volumeDb: -4,
      },
    },
  },

  // ── 4. SYNTHS, LEADS, PADS & GUITARS ───────────────────────────────────────
  {
    id: "supersaw-lead",
    name: "Supersaw Lead",
    category: "synths_guitars",
    tags: ["supersaw", "lead", "edm", "trance", "future bass", "hyperpop", "synth"],
    description: "Wide 5-voice detuned supersaw stack for massive leads and chords",
    channelKind: "synth",
    color: "#2dd4bf",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 0.65,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 5, spread: 34 },
      envelope: { attack: 0.012, decay: 0.25, sustain: 0.78, release: 0.35 },
      chain: {
        highpassHz: 120,
        filter: { type: "lowpass", frequency: 6500, Q: 1.0, velocityCutoffBoost: 3000 },
        chorus: { frequency: 1.6, delayTime: 3.2, depth: 0.45, wet: 0.28 },
        volumeDb: -5,
      },
    },
  },
  {
    id: "detuned-analog-lead",
    name: "Detuned Analog Lead",
    category: "synths_guitars",
    tags: ["analog", "lead", "synthwave", "retro", "detuned", "synth"],
    description: "Warm retro detuned analog lead with filter punch and expressive vibrato",
    channelKind: "synth",
    color: "#2dd4bf",
    rootNote: 64,
    auditionNotes: [64],
    auditionDurationSec: 0.55,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsquare", count: 2, spread: 18 },
      envelope: { attack: 0.008, decay: 0.25, sustain: 0.68, release: 0.28 },
      filterEnv: {
        baseFrequency: 520,
        octaves: 3.3,
        attack: 0.006,
        decay: 0.24,
        sustain: 0.45,
        release: 0.25,
        Q: 2.2,
      },
      chain: {
        vibrato: { frequency: 5.0, depth: 0.06 },
        distortion: { amount: 0.14, wet: 0.18 },
        volumeDb: -4,
      },
    },
  },
  {
    id: "warm-analog-pad",
    name: "Warm Analog Pad",
    category: "synths_guitars",
    tags: ["pad", "analog", "warm", "lush", "ambient", "rnb", "synth"],
    description: "Silky detuned analog pad with lush chorus shimmer and soft envelope",
    channelKind: "synth",
    color: "#2dd4bf",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 71],
    auditionDurationSec: 1.05,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 3, spread: 24 },
      envelope: { attack: 0.42, decay: 0.5, sustain: 0.82, release: 1.15 },
      chain: {
        filter: { type: "lowpass", frequency: 1750, Q: 1.0, velocityCutoffBoost: 1200 },
        chorus: { frequency: 0.75, delayTime: 4.8, depth: 0.68, wet: 0.45 },
        volumeDb: -5,
      },
    },
  },
  {
    id: "dark-atmospheric-pad",
    name: "Dark Atmospheric Pad",
    category: "synths_guitars",
    tags: ["dark", "atmospheric", "pad", "ambient", "trap", "drill", "cinematic", "moody"],
    description: "Brooding low-filtered atmospheric texture pad with eerie FM movement",
    channelKind: "fm_synth",
    color: "#2dd4bf",
    rootNote: 55,
    auditionNotes: [55, 58, 62],
    auditionDurationSec: 1.1,
    engine: {
      archetype: "poly_fm",
      harmonicity: 0.5,
      modulationIndex: 3.4,
      carrierType: "sawtooth",
      modulatorType: "triangle",
      envelope: { attack: 0.55, decay: 0.6, sustain: 0.85, release: 1.4 },
      modulationEnvelope: { attack: 0.7, decay: 0.8, sustain: 0.55, release: 1.2 },
      chain: {
        filter: { type: "lowpass", frequency: 920, Q: 2.0, velocityCutoffBoost: 700 },
        vibrato: { frequency: 1.8, depth: 0.08 },
        chorus: { frequency: 0.6, delayTime: 5.5, depth: 0.72, wet: 0.52 },
        volumeDb: -4,
      },
    },
  },
  {
    id: "glass-bell-kalimba",
    name: "Glass Bell / Kalimba",
    category: "synths_guitars",
    tags: ["bell", "kalimba", "mallet", "marimba", "glass", "trap", "lofi", "melodic"],
    description: "Crystalline FM bell and wooden kalimba mallet with pure sweet overtones",
    channelKind: "fm_synth",
    color: "#2dd4bf",
    rootNote: 67,
    auditionNotes: [67, 71, 74],
    auditionDurationSec: 0.75,
    engine: {
      archetype: "poly_fm",
      harmonicity: 3.5,
      modulationIndex: 6.2,
      carrierType: "sine",
      modulatorType: "sine",
      envelope: { attack: 0.002, decay: 0.95, sustain: 0.05, release: 0.85 },
      modulationEnvelope: { attack: 0.001, decay: 0.16, sustain: 0.0, release: 0.1 },
      chain: {
        filter: { type: "lowpass", frequency: 6400, Q: 0.7 },
        chorus: { frequency: 1.3, delayTime: 2.8, depth: 0.3, wet: 0.24 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "acoustic-guitar-pluck",
    name: "Acoustic Guitar Pluck",
    category: "synths_guitars",
    tags: ["guitar", "acoustic", "pluck", "nylon", "pop", "rnb", "trap", "organic"],
    description: "Warm plucked acoustic guitar with crisp pick transient and woody body",
    channelKind: "fm_synth",
    color: "#2dd4bf",
    rootNote: 57,
    auditionNotes: [57, 60, 64, 69],
    auditionDurationSec: 0.7,
    engine: {
      archetype: "poly_fm",
      harmonicity: 1.5,
      modulationIndex: 4.8,
      carrierType: "triangle",
      modulatorType: "sawtooth",
      envelope: { attack: 0.003, decay: 0.85, sustain: 0.06, release: 0.45 },
      modulationEnvelope: { attack: 0.001, decay: 0.09, sustain: 0.01, release: 0.06 },
      chain: {
        highpassHz: 110,
        filter: { type: "lowpass", frequency: 2700, Q: 1.2, velocityCutoffBoost: 2400 },
        chorus: { frequency: 0.8, delayTime: 2.4, depth: 0.18, wet: 0.15 },
        volumeDb: -2,
      },
    },
  },
  {
    id: "muted-funk-guitar",
    name: "Muted Funk Guitar",
    category: "synths_guitars",
    tags: ["guitar", "funk", "muted", "disco", "nu-disco", "staccato", "chords"],
    description: "Tight palm-muted funk guitar with snappy resonant wah-style filter",
    channelKind: "synth",
    color: "#2dd4bf",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 70],
    auditionDurationSec: 0.28,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "pulse", width: 0.28 },
      envelope: { attack: 0.002, decay: 0.14, sustain: 0.02, release: 0.08 },
      filterEnv: {
        baseFrequency: 380,
        octaves: 3.4,
        attack: 0.003,
        decay: 0.11,
        sustain: 0.05,
        release: 0.07,
        Q: 4.2,
      },
      chain: {
        highpassHz: 220,
        distortion: { amount: 0.16, wet: 0.2 },
        volumeDb: -3,
      },
    },
  },
  {
    id: "arp-synth-pluck",
    name: "Arp Synth Pluck",
    category: "synths_guitars",
    tags: ["arp", "pluck", "synth", "house", "synthwave", "melodic", "edm"],
    description: "Crisp melodic sawtooth pluck built for shimmering arpeggios and chords",
    channelKind: "synth",
    color: "#2dd4bf",
    rootNote: 60,
    auditionNotes: [60, 64, 67, 72],
    auditionDurationSec: 0.45,
    engine: {
      archetype: "poly_layered",
      oscillator: { type: "fatsawtooth", count: 3, spread: 18 },
      envelope: { attack: 0.003, decay: 0.32, sustain: 0.08, release: 0.24 },
      filterEnv: {
        baseFrequency: 320,
        octaves: 4.0,
        attack: 0.002,
        decay: 0.22,
        sustain: 0.1,
        release: 0.2,
        Q: 1.8,
      },
      chain: {
        highpassHz: 110,
        chorus: { frequency: 1.8, delayTime: 3.0, depth: 0.35, wet: 0.24 },
        volumeDb: -3,
      },
    },
  },

  // ── 5. DRUMS & PERCUSSION ──────────────────────────────────────────────────
  {
    id: "kick-trap",
    name: "Trap Kick",
    category: "drums_perc",
    tags: ["kick", "trap", "hiphop", "punchy", "drums", "hard"],
    description: "Tight sub-punch trap kick with fast transient click",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.28,
    engine: {
      archetype: "drum_synth",
      drumType: "kick",
      baseFreq: 52,
      pitchDecay: 0.032,
      octaves: 5.5,
      toneDecay: 0.28,
      noiseType: "white",
      noiseDecay: 0.015,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 3200,
      noiseFilterQ: 1.2,
      noiseLevelDb: -16,
      chain: { distortion: { amount: 0.24, wet: 0.3 }, volumeDb: 1 },
    },
  },
  {
    id: "kick-boombap",
    name: "Boom Bap Kick",
    category: "drums_perc",
    tags: ["kick", "boom bap", "hiphop", "vintage", "dusty", "drums"],
    description: "Warm mid-thump 90s boom bap kick with subtle analog grit",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.26,
    engine: {
      archetype: "drum_synth",
      drumType: "kick",
      baseFreq: 62,
      pitchDecay: 0.042,
      octaves: 3.8,
      toneDecay: 0.24,
      noiseType: "pink",
      noiseDecay: 0.025,
      noiseFilterType: "lowpass",
      noiseFilterFreq: 1800,
      noiseLevelDb: -14,
      chain: {
        filter: { type: "lowpass", frequency: 2400, Q: 0.9 },
        distortion: { amount: 0.28, wet: 0.32 },
        volumeDb: 1,
      },
    },
  },
  {
    id: "kick-house",
    name: "House 4x4 Kick",
    category: "drums_perc",
    tags: ["kick", "house", "edm", "club", "techno", "four on floor", "drums"],
    description: "Focused club-ready house kick with clean 55Hz thump and crisp beater",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.28,
    engine: {
      archetype: "drum_synth",
      drumType: "kick",
      baseFreq: 55,
      pitchDecay: 0.026,
      octaves: 6.2,
      toneDecay: 0.25,
      noiseType: "white",
      noiseDecay: 0.012,
      noiseFilterType: "highpass",
      noiseFilterFreq: 2600,
      noiseLevelDb: -18,
      chain: { distortion: { amount: 0.14, wet: 0.2 }, volumeDb: 1 },
    },
  },
  {
    id: "kick-lofi",
    name: "Lo-Fi Kick",
    category: "drums_perc",
    tags: ["kick", "lofi", "chill", "soft", "muted", "drums"],
    description: "Soft rounded lo-fi kick with warm lowpass filter",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.25,
    engine: {
      archetype: "drum_synth",
      drumType: "kick",
      baseFreq: 58,
      pitchDecay: 0.048,
      octaves: 2.8,
      toneDecay: 0.22,
      chain: {
        filter: { type: "lowpass", frequency: 750, Q: 0.8 },
        distortion: { amount: 0.18, wet: 0.25 },
        volumeDb: 0,
      },
    },
  },
  {
    id: "kick-drill",
    name: "Drill Kick",
    category: "drums_perc",
    tags: ["kick", "drill", "uk drill", "hard", "aggressive", "drums"],
    description: "Hard aggressive drill kick with tight punch and forward snap",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.24,
    engine: {
      archetype: "drum_synth",
      drumType: "kick",
      baseFreq: 58,
      pitchDecay: 0.022,
      octaves: 7.0,
      toneDecay: 0.19,
      noiseType: "white",
      noiseDecay: 0.014,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 4000,
      noiseFilterQ: 1.5,
      noiseLevelDb: -13,
      chain: { distortion: { amount: 0.42, wet: 0.45 }, volumeDb: 1 },
    },
  },
  {
    id: "snare-trap",
    name: "Trap Snare",
    category: "drums_perc",
    tags: ["snare", "trap", "hiphop", "crisp", "tight", "drums"],
    description: "Snappy pitched trap snare with crisp bright noise snap",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.22,
    engine: {
      archetype: "drum_synth",
      drumType: "snare",
      baseFreq: 215,
      pitchDecay: 0.025,
      octaves: 1.6,
      toneDecay: 0.11,
      noiseType: "white",
      noiseDecay: 0.16,
      noiseFilterType: "highpass",
      noiseFilterFreq: 1800,
      noiseLevelDb: -3,
      chain: { distortion: { amount: 0.15, wet: 0.2 }, volumeDb: 0 },
    },
  },
  {
    id: "snare-boombap",
    name: "Boom Bap Snare",
    category: "drums_perc",
    tags: ["snare", "boom bap", "hiphop", "woody", "dusty", "acoustic", "drums"],
    description: "Dusty woody boom bap snare with warm mid crack and pink-noise rattle",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.26,
    engine: {
      archetype: "drum_synth",
      drumType: "snare",
      baseFreq: 185,
      pitchDecay: 0.03,
      octaves: 1.4,
      toneDecay: 0.14,
      noiseType: "pink",
      noiseDecay: 0.2,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 2100,
      noiseFilterQ: 0.9,
      noiseLevelDb: -2,
      chain: { distortion: { amount: 0.24, wet: 0.3 }, volumeDb: 0 },
    },
  },
  {
    id: "snare-lofi",
    name: "Lo-Fi Snare",
    category: "drums_perc",
    tags: ["snare", "lofi", "chill", "soft", "vintage", "drums"],
    description: "Soft vintage filtered lo-fi snare with mellow tail",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.22,
    engine: {
      archetype: "drum_synth",
      drumType: "snare",
      baseFreq: 170,
      pitchDecay: 0.028,
      octaves: 1.2,
      toneDecay: 0.12,
      noiseType: "pink",
      noiseDecay: 0.15,
      noiseFilterType: "lowpass",
      noiseFilterFreq: 2400,
      noiseLevelDb: -4,
      chain: {
        filter: { type: "lowpass", frequency: 2800, Q: 0.8 },
        volumeDb: -1,
      },
    },
  },
  {
    id: "clap-house",
    name: "House / Club Clap",
    category: "drums_perc",
    tags: ["clap", "house", "edm", "club", "909", "drums"],
    description: "Classic multi-burst 909-style club clap with crisp stereo snap",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.24,
    engine: {
      archetype: "drum_synth",
      drumType: "clap",
      baseFreq: 1150,
      toneDecay: 0.21,
      noiseType: "white",
      noiseDecay: 0.21,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 1350,
      noiseFilterQ: 1.4,
      noiseLevelDb: 0,
      chain: {
        chorus: { frequency: 2.0, delayTime: 2.2, depth: 0.35, wet: 0.22 },
        volumeDb: 0,
      },
    },
  },
  {
    id: "clap-trap",
    name: "Trap Clap",
    category: "drums_perc",
    tags: ["clap", "trap", "808", "hiphop", "tight", "drums"],
    description: "Tight razor-sharp trap clap with focused upper-mid crack",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.2,
    engine: {
      archetype: "drum_synth",
      drumType: "clap",
      baseFreq: 1450,
      toneDecay: 0.16,
      noiseType: "white",
      noiseDecay: 0.16,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 1750,
      noiseFilterQ: 1.9,
      noiseLevelDb: 0,
      chain: { distortion: { amount: 0.14, wet: 0.18 }, volumeDb: 0 },
    },
  },
  {
    id: "hat-trap-closed",
    name: "Trap Closed Hat",
    category: "drums_perc",
    tags: ["hihat", "hat", "closed", "trap", "drill", "rolls", "drums"],
    description: "Razor-sharp tight trap hi-hat built for rapid 16th/32nd rolls",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.1,
    engine: {
      archetype: "drum_synth",
      drumType: "hat",
      baseFreq: 420,
      toneDecay: 0.055,
      noiseType: "white",
      noiseDecay: 0.05,
      noiseFilterType: "highpass",
      noiseFilterFreq: 7500,
      noiseLevelDb: -6,
      metalHarmonicity: 5.1,
      metalModIndex: 32,
      metalResonance: 4800,
      metalOctaves: 1.5,
      chain: { highpassHz: 5500, volumeDb: -4 },
    },
  },
  {
    id: "hat-drill-open",
    name: "Drill / House Open Hat",
    category: "drums_perc",
    tags: ["hihat", "hat", "open", "drill", "house", "shimmer", "drums"],
    description: "Sizzling metallic open hi-hat with controlled shimmering decay",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.36,
    engine: {
      archetype: "drum_synth",
      drumType: "hat",
      baseFreq: 340,
      toneDecay: 0.34,
      noiseType: "white",
      noiseDecay: 0.32,
      noiseFilterType: "highpass",
      noiseFilterFreq: 6200,
      noiseLevelDb: -5,
      metalHarmonicity: 5.4,
      metalModIndex: 36,
      metalResonance: 4200,
      metalOctaves: 1.8,
      chain: { highpassHz: 4800, volumeDb: -5 },
    },
  },
  {
    id: "perc-rim-wood",
    name: "Rimshot / Wood Perc",
    category: "drums_perc",
    tags: ["rim", "rimshot", "perc", "woodblock", "lofi", "afrobeat", "drill", "drums"],
    description: "Crisp woody rimshot & side-stick percussion hit",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.14,
    engine: {
      archetype: "drum_synth",
      drumType: "rim",
      baseFreq: 520,
      pitchDecay: 0.012,
      octaves: 1.8,
      toneDecay: 0.07,
      noiseType: "white",
      noiseDecay: 0.03,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 2600,
      noiseFilterQ: 3.0,
      noiseLevelDb: -8,
      chain: { highpassHz: 260, volumeDb: -2 },
    },
  },
  {
    id: "perc-conga-latin",
    name: "Tuned Conga / Perc",
    category: "drums_perc",
    tags: ["conga", "bongo", "tom", "perc", "afrobeat", "latin", "house", "drums"],
    description: "Bouncy tuned hand-drum percussion with organic skin resonance",
    channelKind: "drum_kit",
    color: "#f97316",
    rootNote: 60,
    auditionDurationSec: 0.25,
    engine: {
      archetype: "drum_synth",
      drumType: "conga",
      baseFreq: 195,
      pitchDecay: 0.038,
      octaves: 1.4,
      toneDecay: 0.24,
      noiseType: "pink",
      noiseDecay: 0.02,
      noiseFilterType: "bandpass",
      noiseFilterFreq: 1500,
      noiseFilterQ: 1.6,
      noiseLevelDb: -18,
      chain: { volumeDb: -1 },
    },
  },

  // ── 6. ONE-SHOT FX & TEXTURES ──────────────────────────────────────────────
  {
    id: "fx-riser",
    name: "Synth Riser",
    category: "fx_textures",
    tags: ["fx", "riser", "sweep", "buildup", "transition", "edm", "trap"],
    description: "Upward resonant white-noise & tonal pitch sweep for drops and build-ups",
    channelKind: "synth",
    color: "#facc15",
    rootNote: 60,
    auditionDurationSec: 1.1,
    engine: {
      archetype: "fx_synth",
      fxType: "riser",
      startFreq: 180,
      endFreq: 5200,
      noiseType: "white",
      filterQ: 4.5,
      durationSec: 1.4,
      chain: { chorus: { frequency: 2.0, delayTime: 3.5, depth: 0.5, wet: 0.3 }, volumeDb: -4 },
    },
  },
  {
    id: "fx-downlifter",
    name: "Downlifter / Sweep",
    category: "fx_textures",
    tags: ["fx", "downlifter", "sweep", "drop", "impact", "transition", "edm"],
    description: "Dramatic downward resonant sweep to accentuate section drops",
    channelKind: "synth",
    color: "#facc15",
    rootNote: 60,
    auditionDurationSec: 1.0,
    engine: {
      archetype: "fx_synth",
      fxType: "downlifter",
      startFreq: 4800,
      endFreq: 140,
      noiseType: "pink",
      filterQ: 3.8,
      durationSec: 1.2,
      chain: { volumeDb: -3 },
    },
  },
  {
    id: "fx-sub-impact",
    name: "Sub Impact / Boom",
    category: "fx_textures",
    tags: ["fx", "impact", "boom", "sub", "cinematic", "drop", "trailer"],
    description: "Deep cinematic sub-bass drop impact with dark airy wash",
    channelKind: "drum_kit",
    color: "#facc15",
    rootNote: 36,
    auditionDurationSec: 1.0,
    engine: {
      archetype: "fx_synth",
      fxType: "sub_impact",
      startFreq: 110,
      endFreq: 34,
      noiseType: "brown",
      filterQ: 1.2,
      durationSec: 1.1,
      chain: { distortion: { amount: 0.25, wet: 0.28 }, volumeDb: -1 },
    },
  },
  {
    id: "fx-vinyl-crackle",
    name: "Vinyl Crackle / Texture",
    category: "fx_textures",
    tags: ["fx", "vinyl", "crackle", "lofi", "dust", "texture", "ambient", "noise"],
    description: "Warm dusty lo-fi vinyl noise bed for chill beats and intros",
    channelKind: "synth",
    color: "#facc15",
    rootNote: 60,
    auditionDurationSec: 0.9,
    engine: {
      archetype: "fx_synth",
      fxType: "vinyl_crackle",
      startFreq: 2600,
      endFreq: 1800,
      noiseType: "pink",
      filterQ: 2.2,
      durationSec: 1.0,
      chain: {
        highpassHz: 950,
        tremolo: { frequency: 11, depth: 0.65, spread: 160, wet: 0.6 },
        volumeDb: -8,
      },
    },
  },
];

const PRESET_BY_ID = new Map<string, InstrumentPreset>(
  BUILTIN_INSTRUMENT_PRESETS.map((preset) => [preset.id, preset]),
);

export function getInstrumentPresetById(id: string | null | undefined): InstrumentPreset | null {
  if (!id) return null;
  return PRESET_BY_ID.get(id) ?? null;
}

export function getChannelPresetId(channel: Pick<Channel, "instrument_json">): string | null {
  const raw = channel.instrument_json?.presetId;
  return typeof raw === "string" && raw.trim().length > 0 ? raw : null;
}

export function getChannelPreset(
  channel: Pick<Channel, "instrument_json">,
): InstrumentPreset | null {
  return getInstrumentPresetById(getChannelPresetId(channel));
}

export function getCategoryMeta(category: InstrumentCategory): InstrumentCategoryMeta {
  return INSTRUMENT_CATEGORIES.find((c) => c.id === category) ?? INSTRUMENT_CATEGORIES[0]!;
}

export function filterInstrumentPresets(
  query: string,
  category: InstrumentCategory | "all" = "all",
): InstrumentPreset[] {
  const q = query.trim().toLowerCase();
  return BUILTIN_INSTRUMENT_PRESETS.filter((preset) => {
    if (category !== "all" && preset.category !== category) {
      return false;
    }
    if (!q) return true;
    const catMeta = getCategoryMeta(preset.category);
    return (
      preset.name.toLowerCase().includes(q) ||
      preset.id.toLowerCase().includes(q) ||
      preset.description.toLowerCase().includes(q) ||
      catMeta.label.toLowerCase().includes(q) ||
      preset.tags.some((t) => t.toLowerCase().includes(q))
    );
  });
}

export function buildPresetInstrumentJson(preset: InstrumentPreset): Record<string, unknown> {
  return {
    presetId: preset.id,
    presetCategory: preset.category,
    rootNote: preset.rootNote,
  };
}
