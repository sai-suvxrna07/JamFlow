import { defineStore } from "pinia";
import { computed, markRaw, ref } from "vue";

import {
  type AiArrangementSection,
  type AiGeneratedPart,
  type AssetRecord,
  type AutomationClip,
  type AutomationPoint,
  type AutomationTargetType,
  type Channel,
  type ChannelKind,
  getDawProject,
  listAssets,
  type MidiNote,
  type MixerEffectSlot,
  type MixerEffectType,
  type MixerInsert,
  type Pattern,
  type PatternChannelData,
  type PatternStep,
  type PlaylistItem,
  type PlaylistLane,
  saveDawProject,
} from "../lib/api";
import { markPatternEventsRaw, yieldToMain } from "../lib/aiGenerationPerf";
import { sortAndClampPoints } from "../lib/audio/automationScheduler";
import {
  DARK_MODE_MASTER,
  masterDarkParams,
  readChannelDarkTone,
  readMasterDarkTone,
  sweepPoints,
  type ChannelDarkTone,
  type DarkSweepPreset,
  type MasterDarkTone,
} from "../lib/audio/darkTone";
import { dawAudioEngine } from "../lib/audio/dawEngine";
import {
  createDefaultEffectSlot,
  MAX_FX_SLOTS,
  reorderEffects,
  wouldCreateSendCycle,
} from "../lib/audio/mixerGraph";
import { duplicateNotes, quantizeNotes, transposeNotes } from "../lib/audio/pianoRollUtils";
import {
  buildPresetInstrumentJson,
  BUILTIN_INSTRUMENT_PRESETS,
  getInstrumentPresetById,
  type InstrumentPreset,
} from "../lib/audio/presets";
import {
  buildStepFill,
  createEmptySteps,
  resizeSteps,
  stepCountToBeats,
} from "../lib/audio/scheduler";
import { createPlayheadUiGate } from "../lib/playheadUi";
import { useAuthStore } from "./auth";
import { useTimelineStore } from "./timeline";
import { useWorkspaceStore } from "./workspace";

export interface StarterSample {
  id: string;
  name: string;
  category: "drums" | "bass" | "melodic";
  url: string;
  rootNote: number;
  durationMs: number;
  license: string;
}

export const BUILTIN_STARTER_SAMPLES: StarterSample[] = [
  {
    id: "kick-punch",
    name: "Kick Punch",
    category: "drums",
    url: "/samples/kick-punch.wav",
    rootNote: 60,
    durationMs: 320,
    license: "CC0-1.0",
  },
  {
    id: "kick-808",
    name: "Kick 808",
    category: "drums",
    url: "/samples/kick-808.wav",
    rootNote: 60,
    durationMs: 650,
    license: "CC0-1.0",
  },
  {
    id: "snare-crisp",
    name: "Snare Crisp",
    category: "drums",
    url: "/samples/snare-crisp.wav",
    rootNote: 60,
    durationMs: 240,
    license: "CC0-1.0",
  },
  {
    id: "clap-tight",
    name: "Clap Tight",
    category: "drums",
    url: "/samples/clap-tight.wav",
    rootNote: 60,
    durationMs: 220,
    license: "CC0-1.0",
  },
  {
    id: "hat-closed",
    name: "Closed Hat",
    category: "drums",
    url: "/samples/hat-closed.wav",
    rootNote: 60,
    durationMs: 90,
    license: "CC0-1.0",
  },
  {
    id: "hat-open",
    name: "Open Hat",
    category: "drums",
    url: "/samples/hat-open.wav",
    rootNote: 60,
    durationMs: 380,
    license: "CC0-1.0",
  },
  {
    id: "perc-rim",
    name: "Rim Perc",
    category: "drums",
    url: "/samples/perc-rim.wav",
    rootNote: 60,
    durationMs: 140,
    license: "CC0-1.0",
  },
  {
    id: "tom-low",
    name: "Low Tom",
    category: "drums",
    url: "/samples/tom-low.wav",
    rootNote: 60,
    durationMs: 340,
    license: "CC0-1.0",
  },
  {
    id: "bass-808-c2",
    name: "Sub 808 (C2)",
    category: "bass",
    url: "/samples/bass-808-c2.wav",
    rootNote: 36,
    durationMs: 850,
    license: "CC0-1.0",
  },
  {
    id: "pluck-c4",
    name: "Warm Pluck (C4)",
    category: "melodic",
    url: "/samples/pluck-c4.wav",
    rootNote: 60,
    durationMs: 550,
    license: "CC0-1.0",
  },
];

export const CHANNEL_PALETTE = [
  "#f97316",
  "#2dd4bf",
  "#38bdf8",
  "#a78bfa",
  "#facc15",
  "#fb7185",
  "#84cc16",
];

const PATTERN_PALETTE = ["#2dd4bf", "#38bdf8", "#f59e0b", "#a78bfa", "#fb7185", "#84cc16"];

function createUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = Math.floor(Math.random() * 16);
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function deepClone<T>(value: T): T {
  if (typeof structuredClone === "function") {
    try {
      return structuredClone(value);
    } catch {
      // Fall through for values structuredClone rejects.
    }
  }
  return JSON.parse(JSON.stringify(value)) as T;
}

function normalizeMidiNotes(notes: MidiNote[] | undefined | null): MidiNote[] {
  return (notes ?? []).map((n) => ({
    pitch: Math.max(24, Math.min(108, Math.round(n.pitch))),
    start: Math.max(0, Number(n.start)),
    duration: Math.max(0.0625, Number(n.duration)),
    velocity: Math.max(0.05, Math.min(1, Number(n.velocity))),
  }));
}

export interface DawHistorySnapshot {
  channels: Channel[];
  patterns: Pattern[];
  playlistLanes: PlaylistLane[];
  mixerInserts: MixerInsert[];
  automationClips: AutomationClip[];
  activePatternId: string | null;
  selectedChannelId: string | null;
}

const LANE_PALETTE = ["#2dd4bf", "#38bdf8", "#f59e0b", "#a78bfa", "#fb7185", "#84cc16"];

export function createDefaultMixerInserts(pid: string): MixerInsert[] {
  const inserts: MixerInsert[] = [];
  for (let i = 0; i <= 16; i += 1) {
    let name = i === 0 ? "Master" : `Insert ${i}`;
    let effects: MixerEffectSlot[] = [];
    if (i === 15) {
      name = "Reverb Send";
      effects = [
        {
          id: `fx-reverb-send-${i}`,
          type: "reverb",
          enabled: true,
          wet: 1.0,
          params: { roomSize: 0.62, dampening: 2600 },
        },
      ];
    } else if (i === 16) {
      name = "Delay Send";
      effects = [
        {
          id: `fx-delay-send-${i}`,
          type: "delay",
          enabled: true,
          wet: 1.0,
          params: { delayTime: 0.375, feedback: 0.42 },
        },
      ];
    }
    inserts.push({
      id: createUuid(),
      project_id: pid,
      insert_index: i,
      name,
      color:
        i === 0 ? "#f97316" : i >= 15 ? "#a78bfa" : LANE_PALETTE[(i - 1) % LANE_PALETTE.length],
      volume: i === 0 ? 0.88 : 0.85,
      pan: 0,
      stereo_width: 1,
      muted: false,
      solo: false,
      effects_json: effects,
      sends_json: [],
    });
  }
  return inserts;
}

function mergeMixerInserts(pid: string, incoming?: MixerInsert[] | null): MixerInsert[] {
  const base = createDefaultMixerInserts(pid);
  if (!incoming || incoming.length === 0) {
    return base;
  }
  const byIdx = new Map<number, MixerInsert>();
  for (const ins of incoming) {
    if (ins.insert_index >= 0 && ins.insert_index <= 16) {
      byIdx.set(ins.insert_index, {
        ...ins,
        effects_json: Array.isArray(ins.effects_json) ? ins.effects_json : [],
        sends_json: Array.isArray(ins.sends_json) ? ins.sends_json : [],
      });
    }
  }
  return base.map((fallback) => byIdx.get(fallback.insert_index) ?? fallback);
}

export const useDawStore = defineStore("daw", () => {
  const projectId = ref<string | null>(null);
  const channels = ref<Channel[]>([]);
  const patterns = ref<Pattern[]>([]);
  const playlistLanes = ref<PlaylistLane[]>([]);
  const mixerInserts = ref<MixerInsert[]>([]);
  const automationClips = ref<AutomationClip[]>([]);
  const activePatternId = ref<string | null>(null);
  const selectedChannelId = ref<string | null>(null);
  const selectedPlaylistItemId = ref<string | null>(null);
  const selectedMixerInsertIndex = ref<number>(1);
  const mixerSendError = ref<string | null>(null);
  const starterSamples = ref<StarterSample[]>([...BUILTIN_STARTER_SAMPLES]);
  const assets = ref<AssetRecord[]>([]);
  const loading = ref(false);
  const saving = ref(false);
  const dirty = ref(false);
  const error = ref<string | null>(null);

  const isPlayingPattern = ref(false);
  const isPlayingSong = ref(false);
  const currentStep = ref<number | null>(null);
  const currentBeat = ref(0);
  const loopEnabled = ref(false);
  const loopStartBeat = ref(0);
  const loopEndBeat = ref(16);

  const isPlayingDaw = computed(() => isPlayingPattern.value || isPlayingSong.value);

  // Keep Tone.js ticks at full rate, but publish reactive Vue playhead state ~20Hz.
  // Unthrottled 60fps writes were freezing the piano roll / channel rack / transport.
  const playheadUiGate = createPlayheadUiGate();
  let latestTransportBeat = 0;

  function publishPlayheadToUi(beat: number, stepIndex: number, force = false): void {
    latestTransportBeat = beat;
    if (!force && !playheadUiGate.shouldPublish()) {
      return;
    }
    currentBeat.value = beat;
    currentStep.value = stepIndex;
    useTimelineStore().playheadBeat = beat;
  }

  /** Live beat for canvas overlays; prefers sample-accurate engine clock while playing. */
  function getLivePlayheadBeat(): number {
    if (dawAudioEngine.isTransportRunning()) {
      return dawAudioEngine.getPlayheadBeat();
    }
    return latestTransportBeat || currentBeat.value;
  }

  // Local undo/redo stack for DAW mutations
  const pastSnapshots = ref<DawHistorySnapshot[]>([]);
  const futureSnapshots = ref<DawHistorySnapshot[]>([]);

  const activePattern = computed<Pattern | null>(() => {
    if (patterns.value.length === 0) return null;
    return patterns.value.find((p) => p.id === activePatternId.value) ?? patterns.value[0];
  });

  const selectedChannel = computed<Channel | null>(() => {
    if (channels.value.length === 0) return null;
    return channels.value.find((c) => c.id === selectedChannelId.value) ?? channels.value[0];
  });

  const selectedMixerInsert = computed<MixerInsert | null>(() => {
    if (mixerInserts.value.length === 0) return null;
    return (
      mixerInserts.value.find((ins) => ins.insert_index === selectedMixerInsertIndex.value) ??
      mixerInserts.value[0]
    );
  });

  const canUndoDaw = computed(() => pastSnapshots.value.length > 0);
  const canRedoDaw = computed(() => futureSnapshots.value.length > 0);

  function captureSnapshot(): DawHistorySnapshot {
    // markRaw: history stacks must not deep-proxy entire song graphs (undo of a
    // 48-bar AI apply otherwise freezes the main thread on every checkpoint).
    return markRaw(
      deepClone({
        channels: channels.value,
        patterns: patterns.value,
        playlistLanes: playlistLanes.value,
        mixerInserts: mixerInserts.value,
        automationClips: automationClips.value,
        activePatternId: activePatternId.value,
        selectedChannelId: selectedChannelId.value,
      }),
    );
  }

  function recordUndoCheckpoint(): void {
    pastSnapshots.value.push(captureSnapshot());
    if (pastSnapshots.value.length > 40) {
      pastSnapshots.value.shift();
    }
    futureSnapshots.value = [];
  }

  let audioSyncRaf: number | null = null;
  let pendingLiveReschedule = false;

  function flushAudioEngineSync(options?: { rescheduleLive?: boolean }): void {
    if (typeof window !== "undefined" && audioSyncRaf !== null) {
      window.cancelAnimationFrame(audioSyncRaf);
      audioSyncRaf = null;
    }
    const timeline = useTimelineStore();
    dawAudioEngine.syncMixerInserts(mixerInserts.value);
    dawAudioEngine.syncChannels(channels.value);
    const shouldReschedule = options?.rescheduleLive ?? pendingLiveReschedule;
    pendingLiveReschedule = false;
    if (!shouldReschedule) return;
    if (isPlayingPattern.value && activePattern.value && timeline.project) {
      dawAudioEngine.updateLivePattern(
        activePattern.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
      );
    } else if (isPlayingSong.value && timeline.project) {
      dawAudioEngine.updateLiveSong(
        playlistLanes.value,
        patterns.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
        {
          enabled: loopEnabled.value,
          startBeat: loopStartBeat.value,
          endBeat: loopEndBeat.value,
        },
        automationClips.value,
      );
    }
  }

  function markDirtyAndSync(options?: { deferAudioSync?: boolean }): void {
    dirty.value = true;
    const timeline = useTimelineStore();
    timeline.dirty = true;
    const playing = isPlayingPattern.value || isPlayingSong.value;
    if (options?.deferAudioSync && typeof window !== "undefined") {
      pendingLiveReschedule = pendingLiveReschedule || playing;
      if (audioSyncRaf === null) {
        audioSyncRaf = window.requestAnimationFrame(() => {
          audioSyncRaf = null;
          flushAudioEngineSync({ rescheduleLive: true });
        });
      }
      return;
    }
    flushAudioEngineSync({ rescheduleLive: playing });
  }

  function hardenPatternEventArrays(pats: Pattern[]): Pattern[] {
    for (const pat of pats) {
      for (const key of Object.keys(pat.channel_data)) {
        const data = pat.channel_data[key];
        if (!data) continue;
        if (data.notes) data.notes = markRaw(data.notes);
        if (data.steps) data.steps = markRaw(data.steps);
      }
    }
    return pats;
  }

  function undoDaw(): boolean {
    const prev = pastSnapshots.value.pop();
    if (!prev) return false;
    futureSnapshots.value.push(captureSnapshot());
    channels.value = prev.channels;
    patterns.value = hardenPatternEventArrays(prev.patterns);
    playlistLanes.value = prev.playlistLanes;
    mixerInserts.value = prev.mixerInserts;
    automationClips.value = prev.automationClips;
    activePatternId.value = prev.activePatternId;
    selectedChannelId.value = prev.selectedChannelId;
    markDirtyAndSync({ deferAudioSync: true });
    return true;
  }

  function redoDaw(): boolean {
    const next = futureSnapshots.value.pop();
    if (!next) return false;
    pastSnapshots.value.push(captureSnapshot());
    channels.value = next.channels;
    patterns.value = hardenPatternEventArrays(next.patterns);
    playlistLanes.value = next.playlistLanes;
    mixerInserts.value = next.mixerInserts;
    automationClips.value = next.automationClips;
    activePatternId.value = next.activePatternId;
    selectedChannelId.value = next.selectedChannelId;
    markDirtyAndSync({ deferAudioSync: true });
    return true;
  }

  function createDefaultPlaylistLanes(pid: string, starterPattern?: Pattern): PlaylistLane[] {
    const laneNames = [
      "Track 1 · Drums",
      "Track 2 · Bass",
      "Track 3 · Chords",
      "Track 4 · Lead / Audio",
    ];
    return laneNames.map((name, idx) => {
      const laneId = createUuid();
      const items: PlaylistItem[] = [];
      if (idx === 0 && starterPattern) {
        items.push({
          id: createUuid(),
          lane_id: laneId,
          kind: "pattern",
          name: starterPattern.name,
          color: starterPattern.color,
          start_beat: 0,
          length_beats: starterPattern.length_beats || stepCountToBeats(starterPattern.step_count),
          offset_beats: 0,
          pattern_id: starterPattern.id,
          asset_id: null,
          automation_clip_id: null,
          storage_path: null,
        });
      }
      return {
        id: laneId,
        project_id: pid,
        name,
        color: LANE_PALETTE[idx % LANE_PALETTE.length],
        muted: false,
        solo: false,
        height_px: 56,
        order: idx,
        items,
      };
    });
  }

  function seedDefaultRack(pid: string): void {
    const kickId = createUuid();
    const snareId = createUuid();
    const clapId = createUuid();
    const hatId = createUuid();
    const synthId = createUuid();

    channels.value = [
      {
        id: kickId,
        project_id: pid,
        name: "Kick Punch",
        kind: "sampler",
        color: "#f97316",
        instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.92,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 1,
        order: 0,
      },
      {
        id: snareId,
        project_id: pid,
        name: "Snare Crisp",
        kind: "sampler",
        color: "#2dd4bf",
        instrument_json: { sampleUrl: "/samples/snare-crisp.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.85,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 2,
        order: 1,
      },
      {
        id: clapId,
        project_id: pid,
        name: "Clap Tight",
        kind: "sampler",
        color: "#fb7185",
        instrument_json: { sampleUrl: "/samples/clap-tight.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.8,
        pan: 0.08,
        muted: false,
        solo: false,
        mixer_insert_index: 3,
        order: 2,
      },
      {
        id: hatId,
        project_id: pid,
        name: "Closed Hat",
        kind: "sampler",
        color: "#facc15",
        instrument_json: { sampleUrl: "/samples/hat-closed.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.72,
        pan: -0.1,
        muted: false,
        solo: false,
        mixer_insert_index: 4,
        order: 3,
      },
      {
        id: synthId,
        project_id: pid,
        name: "Lead Synth",
        kind: "synth",
        color: "#38bdf8",
        instrument_json: { waveform: "triangle", rootNote: 60 },
        asset_id: null,
        volume: 0.7,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 5,
        order: 4,
      },
    ];

    const patId = createUuid();
    const channelData: Record<string, PatternChannelData> = {};
    for (const ch of channels.value) {
      channelData[ch.id] = { steps: createEmptySteps(16), notes: [] };
    }
    patterns.value = [
      {
        id: patId,
        project_id: pid,
        name: "Pattern 1",
        color: "#2dd4bf",
        length_beats: 4,
        step_count: 16,
        swing: 0,
        channel_data: channelData,
        order: 0,
      },
    ];
    activePatternId.value = patId;
    selectedChannelId.value = kickId;
    playlistLanes.value = createDefaultPlaylistLanes(pid, patterns.value[0]);
    mixerInserts.value = createDefaultMixerInserts(pid);
    selectedMixerInsertIndex.value = 1;
  }

  function ensureChannelStepsInPattern(pattern: Pattern, channelId: string): PatternChannelData {
    let data = pattern.channel_data[channelId];
    if (!data) {
      data = { steps: createEmptySteps(pattern.step_count), notes: [] };
      pattern.channel_data[channelId] = data;
    } else if (data.steps.length !== pattern.step_count) {
      data.steps = resizeSteps(data.steps, pattern.step_count);
    }
    return data;
  }

  async function loadStarterManifest(): Promise<void> {
    if (typeof window === "undefined" || typeof fetch === "undefined") return;
    try {
      const resp = await fetch("/samples/manifest.json");
      if (!resp.ok) return;
      const data = (await resp.json()) as { samples?: StarterSample[] };
      if (Array.isArray(data.samples) && data.samples.length > 0) {
        starterSamples.value = data.samples;
      }
    } catch {
      // Keep built-in fallback manifest
    }
  }

  async function refreshAssets(pid?: string): Promise<void> {
    const auth = useAuthStore();
    if (!auth.isAuthenticated) return;
    try {
      assets.value = await listAssets(auth.accessToken ?? "", pid ?? projectId.value ?? undefined);
    } catch {
      // Non-fatal; assets remain empty
    }
  }

  async function loadProjectDaw(pid: string): Promise<void> {
    const auth = useAuthStore();
    if (!auth.isAuthenticated) return;

    stopPatternPlayback();
    loading.value = true;
    error.value = null;
    projectId.value = pid;
    pastSnapshots.value = [];
    futureSnapshots.value = [];

    try {
      const [data] = await Promise.all([
        getDawProject(auth.accessToken ?? "", pid),
        loadStarterManifest(),
        refreshAssets(pid),
      ]);

      if (data.channels.length === 0 && data.patterns.length === 0) {
        seedDefaultRack(pid);
        dirty.value = false;
      } else {
        channels.value = data.channels;
        patterns.value = data.patterns;
        if (patterns.value.length === 0) {
          const fallbackPatId = createUuid();
          const chData: Record<string, PatternChannelData> = {};
          for (const ch of channels.value) {
            chData[ch.id] = { steps: createEmptySteps(16), notes: [] };
          }
          patterns.value = [
            {
              id: fallbackPatId,
              project_id: pid,
              name: "Pattern 1",
              color: "#2dd4bf",
              length_beats: 4,
              step_count: 16,
              swing: 0,
              channel_data: chData,
              order: 0,
            },
          ];
        }
        for (const pat of patterns.value) {
          for (const ch of channels.value) {
            ensureChannelStepsInPattern(pat, ch.id);
          }
        }
        activePatternId.value = patterns.value[0]?.id ?? null;
        selectedChannelId.value = channels.value[0]?.id ?? null;
        playlistLanes.value =
          data.playlist_lanes && data.playlist_lanes.length > 0
            ? data.playlist_lanes
            : createDefaultPlaylistLanes(pid, patterns.value[0]);
        mixerInserts.value = mergeMixerInserts(pid, data.mixer_inserts);
        automationClips.value = Array.isArray(data.automation_clips) ? data.automation_clips : [];
        dirty.value = false;
      }

      dawAudioEngine.syncMixerInserts(mixerInserts.value);
      dawAudioEngine.syncChannels(channels.value);
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to load Channel Rack.";
    } finally {
      loading.value = false;
    }
  }

  async function saveProjectDaw(): Promise<void> {
    const auth = useAuthStore();
    const timeline = useTimelineStore();
    const workspace = useWorkspaceStore();
    if (!auth.isAuthenticated || !projectId.value) return;

    saving.value = true;
    error.value = null;
    try {
      const saved = await saveDawProject(auth.accessToken ?? "", projectId.value, {
        title: timeline.project?.title,
        bpm: timeline.project?.bpm,
        key: timeline.project?.key,
        time_signature: timeline.project?.time_signature,
        workspace_json: workspace.serialize() as unknown as Record<string, unknown>,
        swing: timeline.project?.swing ?? activePattern.value?.swing ?? 0,
        playback_mode: timeline.playbackMode,
        channels: channels.value.map((ch, idx) => ({
          id: ch.id,
          name: ch.name,
          kind: ch.kind,
          color: ch.color,
          instrument_json: ch.instrument_json,
          asset_id: ch.asset_id,
          volume: ch.volume,
          pan: ch.pan,
          muted: ch.muted,
          solo: ch.solo,
          mixer_insert_index: ch.mixer_insert_index,
          order: idx,
        })),
        patterns: patterns.value.map((pat, idx) => ({
          id: pat.id,
          name: pat.name,
          color: pat.color,
          length_beats: pat.length_beats,
          step_count: pat.step_count,
          swing: pat.swing,
          channel_data: pat.channel_data,
          order: idx,
        })),
        playlist_lanes: playlistLanes.value.map((lane, laneIdx) => ({
          id: lane.id,
          name: lane.name,
          color: lane.color,
          muted: lane.muted,
          solo: lane.solo,
          height_px: lane.height_px,
          order: laneIdx,
          items: lane.items.map((item) => ({
            id: item.id,
            kind: item.kind,
            name: item.name,
            color: item.color,
            start_beat: item.start_beat,
            length_beats: item.length_beats,
            offset_beats: item.offset_beats,
            pattern_id: item.pattern_id,
            asset_id: item.asset_id,
            automation_clip_id: item.automation_clip_id,
            storage_path: item.storage_path,
          })),
        })),
        mixer_inserts: mixerInserts.value.map((ins) => ({
          id: ins.id,
          insert_index: ins.insert_index,
          name: ins.name,
          color: ins.color,
          volume: ins.volume,
          pan: ins.pan,
          stereo_width: ins.stereo_width,
          muted: ins.muted,
          solo: ins.solo,
          effects_json: ins.effects_json,
          sends_json: ins.sends_json,
        })),
        automation_clips: automationClips.value.map((clip) => ({
          id: clip.id,
          name: clip.name,
          target_type: clip.target_type,
          target_id: clip.target_id,
          param_path: clip.param_path,
          min_val: clip.min_val,
          max_val: clip.max_val,
          color: clip.color,
          points_json: clip.points_json,
        })),
      });

      channels.value = saved.channels;
      patterns.value = saved.patterns;
      playlistLanes.value = saved.playlist_lanes;
      if (saved.mixer_inserts && saved.mixer_inserts.length > 0) {
        mixerInserts.value = mergeMixerInserts(projectId.value, saved.mixer_inserts);
      }
      if (Array.isArray(saved.automation_clips)) {
        automationClips.value = saved.automation_clips;
      }
      if (!patterns.value.some((p) => p.id === activePatternId.value)) {
        activePatternId.value = patterns.value[0]?.id ?? null;
      }
      if (!channels.value.some((c) => c.id === selectedChannelId.value)) {
        selectedChannelId.value = channels.value[0]?.id ?? null;
      }
      dirty.value = false;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to save Channel Rack.";
    } finally {
      saving.value = false;
    }
  }

  function addChannel(
    kind: ChannelKind,
    options: {
      name?: string;
      instrument_json?: Record<string, unknown>;
      asset_id?: string | null;
      color?: string;
    } = {},
  ): Channel | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();
    const order = channels.value.length;
    const defaultNames: Record<ChannelKind, string> = {
      sampler: `Sampler ${order + 1}`,
      drum_kit: `Drum ${order + 1}`,
      synth: `Synth ${order + 1}`,
      fm_synth: `FM Synth ${order + 1}`,
    };
    const defaultInstrument: Record<ChannelKind, Record<string, unknown>> = {
      sampler: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
      drum_kit: { sampleUrl: "/samples/snare-crisp.wav", rootNote: 60 },
      synth: { waveform: "triangle", rootNote: 60 },
      fm_synth: { waveform: "sine", harmonicity: 2, modulationIndex: 3.4, rootNote: 48 },
    };

    const channel: Channel = {
      id: createUuid(),
      project_id: projectId.value,
      name: options.name ?? defaultNames[kind],
      kind,
      color: options.color ?? CHANNEL_PALETTE[order % CHANNEL_PALETTE.length],
      instrument_json: options.instrument_json ?? defaultInstrument[kind],
      asset_id: options.asset_id ?? null,
      volume: 0.85,
      pan: 0,
      muted: false,
      solo: false,
      mixer_insert_index: Math.min(16, order + 1),
      order,
    };

    channels.value.push(channel);
    for (const pat of patterns.value) {
      ensureChannelStepsInPattern(pat, channel.id);
    }
    selectedChannelId.value = channel.id;
    markDirtyAndSync();
    return channel;
  }

  function deleteChannel(channelId: string): void {
    recordUndoCheckpoint();
    channels.value = channels.value
      .filter((c) => c.id !== channelId)
      .map((c, idx) => ({ ...c, order: idx }));
    for (const pat of patterns.value) {
      delete pat.channel_data[channelId];
    }
    if (selectedChannelId.value === channelId) {
      selectedChannelId.value = channels.value[0]?.id ?? null;
    }
    markDirtyAndSync();
  }

  function updateChannel(
    channelId: string,
    patch: Partial<
      Pick<
        Channel,
        "name" | "volume" | "pan" | "muted" | "solo" | "mixer_insert_index" | "instrument_json"
      >
    >,
  ): void {
    const channel = channels.value.find((c) => c.id === channelId);
    if (!channel) return;
    recordUndoCheckpoint();
    if (patch.name !== undefined) channel.name = patch.name;
    if (patch.volume !== undefined) channel.volume = Math.max(0, Math.min(2, patch.volume));
    if (patch.pan !== undefined) channel.pan = Math.max(-1, Math.min(1, patch.pan));
    if (patch.muted !== undefined) channel.muted = patch.muted;
    if (patch.solo !== undefined) channel.solo = patch.solo;
    if (patch.mixer_insert_index !== undefined) {
      channel.mixer_insert_index = Math.max(0, Math.min(32, Math.round(patch.mixer_insert_index)));
    }
    if (patch.instrument_json !== undefined) {
      channel.instrument_json = { ...channel.instrument_json, ...patch.instrument_json };
    }
    markDirtyAndSync();
  }

  function applyStarterSample(sample: StarterSample, targetChannelId?: string): Channel | null {
    if (targetChannelId) {
      const target = channels.value.find((c) => c.id === targetChannelId);
      if (target) {
        recordUndoCheckpoint();
        target.name = sample.name;
        target.kind = "sampler";
        target.asset_id = null;
        target.instrument_json = {
          sampleUrl: sample.url,
          sampleId: sample.id,
          rootNote: sample.rootNote,
        };
        selectedChannelId.value = target.id;
        markDirtyAndSync();
        void dawAudioEngine.auditionChannel(target);
        return target;
      }
    }

    const created = addChannel("sampler", {
      name: sample.name,
      instrument_json: {
        sampleUrl: sample.url,
        sampleId: sample.id,
        rootNote: sample.rootNote,
      },
    });
    if (created) {
      void dawAudioEngine.auditionChannel(created);
    }
    return created;
  }

  function applyAssetSample(asset: AssetRecord, targetChannelId?: string): Channel | null {
    const label =
      asset.storage_path
        .split("/")
        .pop()
        ?.replace(/\.[^.]+$/, "") || "User Sample";
    const sampleUrl = asset.download_url ?? null;

    if (targetChannelId) {
      const target = channels.value.find((c) => c.id === targetChannelId);
      if (target) {
        recordUndoCheckpoint();
        target.name = label.slice(0, 120);
        target.kind = "sampler";
        target.asset_id = asset.id;
        target.instrument_json = {
          sampleUrl,
          storagePath: asset.storage_path,
          rootNote: 60,
        };
        selectedChannelId.value = target.id;
        markDirtyAndSync();
        if (sampleUrl) void dawAudioEngine.auditionSampleUrl(sampleUrl);
        return target;
      }
    }

    const created = addChannel("sampler", {
      name: label.slice(0, 120),
      asset_id: asset.id,
      instrument_json: {
        sampleUrl,
        storagePath: asset.storage_path,
        rootNote: 60,
      },
    });
    if (created && sampleUrl) {
      void dawAudioEngine.auditionSampleUrl(sampleUrl);
    }
    return created;
  }

  function applyInstrumentPreset(
    presetOrId: InstrumentPreset | string,
    targetChannelId?: string,
  ): Channel | null {
    const preset =
      typeof presetOrId === "string" ? getInstrumentPresetById(presetOrId) : presetOrId;
    if (!preset) return null;

    if (targetChannelId) {
      const target = channels.value.find((c) => c.id === targetChannelId);
      if (target) {
        recordUndoCheckpoint();
        target.name = preset.name;
        target.kind = preset.channelKind;
        target.color = preset.color;
        target.asset_id = null;
        target.instrument_json = buildPresetInstrumentJson(preset);
        selectedChannelId.value = target.id;
        markDirtyAndSync();
        void dawAudioEngine.auditionPreset(preset);
        return target;
      }
    }

    const created = addChannel(preset.channelKind, {
      name: preset.name,
      color: preset.color,
      instrument_json: buildPresetInstrumentJson(preset),
    });
    if (created) {
      void dawAudioEngine.auditionPreset(preset);
    }
    return created;
  }

  function createPattern(name?: string): Pattern | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();
    const order = patterns.value.length;
    const patId = createUuid();
    const channelData: Record<string, PatternChannelData> = {};
    for (const ch of channels.value) {
      channelData[ch.id] = { steps: createEmptySteps(16), notes: [] };
    }
    const pattern: Pattern = {
      id: patId,
      project_id: projectId.value,
      name: name ?? `Pattern ${order + 1}`,
      color: PATTERN_PALETTE[order % PATTERN_PALETTE.length],
      length_beats: 4,
      step_count: 16,
      swing: 0,
      channel_data: channelData,
      order,
    };
    patterns.value.push(pattern);
    activePatternId.value = patId;
    markDirtyAndSync();
    return pattern;
  }

  function duplicatePattern(sourceId?: string): Pattern | null {
    const src =
      patterns.value.find((p) => p.id === (sourceId ?? activePatternId.value)) ??
      activePattern.value;
    if (!src) return null;
    recordUndoCheckpoint();
    const order = patterns.value.length;
    const copy: Pattern = {
      ...deepClone(src),
      id: createUuid(),
      name: `${src.name} (Copy)`.slice(0, 120),
      color: PATTERN_PALETTE[order % PATTERN_PALETTE.length],
      order,
    };
    patterns.value.push(copy);
    activePatternId.value = copy.id;
    markDirtyAndSync();
    return copy;
  }

  function renamePattern(patternId: string, name: string): void {
    const pattern = patterns.value.find((p) => p.id === patternId);
    const cleaned = name.trim();
    if (!pattern || !cleaned) return;
    recordUndoCheckpoint();
    pattern.name = cleaned.slice(0, 120);
    markDirtyAndSync();
  }

  function selectPattern(patternId: string): void {
    if (!patterns.value.some((p) => p.id === patternId)) return;
    activePatternId.value = patternId;
    const timeline = useTimelineStore();
    if (isPlayingPattern.value && activePattern.value && timeline.project) {
      dawAudioEngine.updateLivePattern(
        activePattern.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
      );
    }
  }

  function setPatternStepCount(stepCount: 16 | 32 | 64): void {
    const pat = activePattern.value;
    if (!pat || pat.step_count === stepCount) return;
    recordUndoCheckpoint();
    pat.step_count = stepCount;
    pat.length_beats = stepCountToBeats(stepCount);
    for (const ch of channels.value) {
      const data = ensureChannelStepsInPattern(pat, ch.id);
      data.steps = resizeSteps(data.steps, stepCount);
    }
    markDirtyAndSync();
  }

  function setPatternSwing(swing: number): void {
    const pat = activePattern.value;
    if (!pat) return;
    const clamped = Math.max(0, Math.min(1, Number(swing.toFixed(2))));
    if (pat.swing === clamped) return;
    pat.swing = clamped;
    const timeline = useTimelineStore();
    if (timeline.project) {
      timeline.project.swing = clamped;
    }
    markDirtyAndSync();
  }

  function getStepsForChannel(channelId: string): PatternStep[] {
    const pat = activePattern.value;
    if (!pat) return [];
    return ensureChannelStepsInPattern(pat, channelId).steps;
  }

  function setStepActive(channelId: string, stepIndex: number, active: boolean): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step || step.active === active) return;
    recordUndoCheckpoint();
    step.active = active;
    markDirtyAndSync();
  }

  function toggleStep(channelId: string, stepIndex: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    setStepActive(channelId, stepIndex, !step.active);
  }

  function setStepVelocity(channelId: string, stepIndex: number, velocity: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    const clamped = Math.max(0.05, Math.min(1, Number(velocity.toFixed(2))));
    if (step.velocity === clamped) return;
    step.velocity = clamped;
    if (!step.active) {
      step.active = true;
    }
    markDirtyAndSync();
  }

  function setStepPitchOffset(channelId: string, stepIndex: number, pitchOffset: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    const clamped = Math.max(-24, Math.min(24, Math.round(pitchOffset)));
    if (step.pitch_offset === clamped) return;
    step.pitch_offset = clamped;
    markDirtyAndSync();
  }

  function fillChannelSteps(channelId: string, interval: 2 | 4 | 8): void {
    const pat = activePattern.value;
    if (!pat) return;
    recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, channelId);
    data.steps = buildStepFill(pat.step_count, interval);
    markDirtyAndSync();
  }

  function clearChannelSteps(channelId: string): void {
    const pat = activePattern.value;
    if (!pat) return;
    recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, channelId);
    data.steps = createEmptySteps(pat.step_count);
    markDirtyAndSync();
  }

  // --- Piano Roll note editing on activePattern + selectedChannel ---

  function getNotesForChannel(channelId: string, patternId?: string): MidiNote[] {
    const pat = patternId
      ? (patterns.value.find((p) => p.id === patternId) ?? null)
      : activePattern.value;
    if (!pat) return [];
    const data = ensureChannelStepsInPattern(pat, channelId);
    return data.notes ?? [];
  }

  function setChannelNotes(channelId: string, notes: MidiNote[], recordHistory = true): void {
    const pat = activePattern.value;
    if (!pat) return;
    if (recordHistory) recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, channelId);
    data.notes = markRaw(
      notes.map((n) => ({
        pitch: Math.max(0, Math.min(127, Math.round(n.pitch))),
        start: Math.max(0, Number(n.start.toFixed(4))),
        duration: Math.max(0.0625, Number(n.duration.toFixed(4))),
        velocity: Math.max(0.05, Math.min(1, Number(n.velocity.toFixed(3)))),
      })),
    );
    // Expand pattern length automatically if notes extend past current length_beats
    const maxNoteEnd = data.notes.reduce((acc, n) => Math.max(acc, n.start + n.duration), 0);
    if (maxNoteEnd > pat.length_beats) {
      pat.length_beats = Math.ceil(maxNoteEnd / 4) * 4;
    }
    markDirtyAndSync();
  }

  function quantizeChannelNotes(
    channelId: string,
    gridBeats: number,
    selectedIndices?: Set<number>,
  ): void {
    const pat = activePattern.value;
    if (!pat) return;
    const current = getNotesForChannel(channelId);
    if (current.length === 0) return;
    setChannelNotes(
      channelId,
      quantizeNotes(current, gridBeats, selectedIndices, Math.max(pat.length_beats, 4)),
    );
  }

  function transposeChannelNotes(
    channelId: string,
    semitones: number,
    selectedIndices?: Set<number>,
  ): void {
    const current = getNotesForChannel(channelId);
    if (current.length === 0) return;
    setChannelNotes(channelId, transposeNotes(current, semitones, selectedIndices));
  }

  function duplicateChannelNotes(channelId: string, selectedIndices?: Set<number>): number[] {
    const current = getNotesForChannel(channelId);
    if (current.length === 0) return [];
    const result = duplicateNotes(current, selectedIndices);
    setChannelNotes(channelId, result.notes);
    return result.addedIndices;
  }

  // --- Playlist Lanes & Items ---

  function addPlaylistLane(name?: string): PlaylistLane | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();
    const order = playlistLanes.value.length;
    const lane: PlaylistLane = {
      id: createUuid(),
      project_id: projectId.value,
      name: name ?? `Track ${order + 1}`,
      color: LANE_PALETTE[order % LANE_PALETTE.length],
      muted: false,
      solo: false,
      height_px: 56,
      order,
      items: [],
    };
    playlistLanes.value.push(lane);
    markDirtyAndSync();
    return lane;
  }

  function deletePlaylistLane(laneId: string): void {
    if (playlistLanes.value.length <= 1) return;
    recordUndoCheckpoint();
    playlistLanes.value = playlistLanes.value
      .filter((l) => l.id !== laneId)
      .map((l, idx) => ({ ...l, order: idx }));
    markDirtyAndSync();
  }

  function updatePlaylistLane(
    laneId: string,
    patch: Partial<Pick<PlaylistLane, "name" | "color" | "muted" | "solo" | "height_px">>,
  ): void {
    const lane = playlistLanes.value.find((l) => l.id === laneId);
    if (!lane) return;
    recordUndoCheckpoint();
    if (patch.name !== undefined) lane.name = patch.name;
    if (patch.color !== undefined) lane.color = patch.color;
    if (patch.muted !== undefined) lane.muted = patch.muted;
    if (patch.solo !== undefined) lane.solo = patch.solo;
    if (patch.height_px !== undefined)
      lane.height_px = Math.max(36, Math.min(180, patch.height_px));
    markDirtyAndSync();
  }

  function placePatternOnLane(
    laneId: string,
    patternId: string,
    startBeat: number,
  ): PlaylistItem | null {
    const lane = playlistLanes.value.find((l) => l.id === laneId);
    const pat = patterns.value.find((p) => p.id === patternId);
    if (!lane || !pat) return null;
    recordUndoCheckpoint();
    const item: PlaylistItem = {
      id: createUuid(),
      lane_id: lane.id,
      kind: "pattern",
      name: pat.name,
      color: pat.color,
      start_beat: Math.max(0, Number(startBeat.toFixed(4))),
      length_beats: Math.max(0.25, pat.length_beats || stepCountToBeats(pat.step_count)),
      offset_beats: 0,
      pattern_id: pat.id,
      asset_id: null,
      automation_clip_id: null,
      storage_path: null,
    };
    lane.items.push(item);
    selectedPlaylistItemId.value = item.id;
    markDirtyAndSync();
    return item;
  }

  function placeAudioOnLane(
    laneId: string,
    options: {
      name: string;
      storagePath: string;
      assetId?: string | null;
      startBeat: number;
      lengthBeats?: number;
      color?: string;
    },
  ): PlaylistItem | null {
    const lane = playlistLanes.value.find((l) => l.id === laneId);
    if (!lane) return null;
    recordUndoCheckpoint();
    const item: PlaylistItem = {
      id: createUuid(),
      lane_id: lane.id,
      kind: "audio",
      name: options.name.slice(0, 120),
      color: options.color ?? "#38bdf8",
      start_beat: Math.max(0, Number(options.startBeat.toFixed(4))),
      length_beats: Math.max(0.5, Number((options.lengthBeats ?? 4).toFixed(4))),
      offset_beats: 0,
      pattern_id: null,
      asset_id: options.assetId ?? null,
      automation_clip_id: null,
      storage_path: options.storagePath,
    };
    lane.items.push(item);
    selectedPlaylistItemId.value = item.id;
    markDirtyAndSync();
    return item;
  }

  function findPlaylistItem(itemId: string): { lane: PlaylistLane; item: PlaylistItem } | null {
    for (const lane of playlistLanes.value) {
      const item = lane.items.find((it) => it.id === itemId);
      if (item) return { lane, item };
    }
    return null;
  }

  function movePlaylistItem(itemId: string, targetLaneId: string, newStartBeat: number): void {
    const found = findPlaylistItem(itemId);
    const targetLane = playlistLanes.value.find((l) => l.id === targetLaneId);
    if (!found || !targetLane) return;
    recordUndoCheckpoint();
    const snappedStart = Math.max(0, Number(newStartBeat.toFixed(4)));
    if (found.lane.id !== targetLane.id) {
      found.lane.items = found.lane.items.filter((it) => it.id !== itemId);
      found.item.lane_id = targetLane.id;
      targetLane.items.push(found.item);
    }
    found.item.start_beat = snappedStart;
    markDirtyAndSync();
  }

  function resizePlaylistItem(itemId: string, newLengthBeats: number): void {
    const found = findPlaylistItem(itemId);
    if (!found) return;
    recordUndoCheckpoint();
    found.item.length_beats = Math.max(0.25, Number(newLengthBeats.toFixed(4)));
    markDirtyAndSync();
  }

  function duplicatePlaylistItem(itemId: string): PlaylistItem | null {
    const found = findPlaylistItem(itemId);
    if (!found) return null;
    recordUndoCheckpoint();
    const copy: PlaylistItem = {
      ...deepClone(found.item),
      id: createUuid(),
      start_beat: Number((found.item.start_beat + found.item.length_beats).toFixed(4)),
    };
    found.lane.items.push(copy);
    selectedPlaylistItemId.value = copy.id;
    markDirtyAndSync();
    return copy;
  }

  function slicePlaylistItem(
    itemId: string,
    splitBeat: number,
  ): [PlaylistItem, PlaylistItem] | null {
    const found = findPlaylistItem(itemId);
    if (!found) return null;
    const { lane, item } = found;
    const relSplit = splitBeat - item.start_beat;
    if (relSplit <= 0.25 || relSplit >= item.length_beats - 0.25) {
      return null;
    }
    recordUndoCheckpoint();
    const rightLen = Number((item.length_beats - relSplit).toFixed(4));
    const rightItem: PlaylistItem = {
      ...deepClone(item),
      id: createUuid(),
      start_beat: Number(splitBeat.toFixed(4)),
      length_beats: rightLen,
      offset_beats: Number(((item.offset_beats || 0) + relSplit).toFixed(4)),
    };
    item.length_beats = Number(relSplit.toFixed(4));
    lane.items.push(rightItem);
    selectedPlaylistItemId.value = rightItem.id;
    markDirtyAndSync();
    return [item, rightItem];
  }

  function deletePlaylistItem(itemId: string): void {
    const found = findPlaylistItem(itemId);
    if (!found) return;
    recordUndoCheckpoint();
    found.lane.items = found.lane.items.filter((it) => it.id !== itemId);
    if (selectedPlaylistItemId.value === itemId) {
      selectedPlaylistItemId.value = null;
    }
    markDirtyAndSync();
  }

  /**
   * FL-style "Make Unique": clones the item's source Pattern into a brand-new Pattern
   * and re-links ONLY this Playlist item to the forked Pattern, leaving all sibling instances intact.
   */
  function makePlaylistItemUnique(itemId: string): Pattern | null {
    const found = findPlaylistItem(itemId);
    if (!found || found.item.kind !== "pattern" || !found.item.pattern_id) return null;
    const sourcePattern = patterns.value.find((p) => p.id === found.item.pattern_id);
    if (!sourcePattern) return null;

    recordUndoCheckpoint();
    const order = patterns.value.length;
    const baseName = sourcePattern.name.replace(/\s+#\d+$/, "");
    let suffix = 2;
    while (patterns.value.some((p) => p.name === `${baseName} #${suffix}`)) {
      suffix += 1;
    }
    const forked: Pattern = {
      ...deepClone(sourcePattern),
      id: createUuid(),
      name: `${baseName} #${suffix}`.slice(0, 120),
      color: PATTERN_PALETTE[order % PATTERN_PALETTE.length],
      order,
    };
    patterns.value.push(forked);
    found.item.pattern_id = forked.id;
    found.item.name = forked.name;
    found.item.color = forked.color;
    activePatternId.value = forked.id;
    markDirtyAndSync();
    return forked;
  }

  function setLoopRange(enabled: boolean, startBeat?: number, endBeat?: number): void {
    loopEnabled.value = enabled;
    if (startBeat !== undefined) loopStartBeat.value = Math.max(0, startBeat);
    if (endBeat !== undefined) loopEndBeat.value = Math.max(loopStartBeat.value + 1, endBeat);
    const timeline = useTimelineStore();
    if (isPlayingSong.value && timeline.project) {
      dawAudioEngine.updateLiveSong(
        playlistLanes.value,
        patterns.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
        {
          enabled: loopEnabled.value,
          startBeat: loopStartBeat.value,
          endBeat: loopEndBeat.value,
        },
      );
    }
  }

  async function playActivePattern(): Promise<void> {
    const pat = activePattern.value;
    const timeline = useTimelineStore();
    if (!pat || !timeline.project) return;
    if (timeline.isPlaying) {
      timeline.stopPlayback();
    }
    dawAudioEngine.setMetronome(timeline.metronomeEnabled);
    isPlayingSong.value = false;
    isPlayingPattern.value = true;
    playheadUiGate.reset();
    await dawAudioEngine.playPattern(
      pat,
      channels.value,
      timeline.project.bpm,
      timeline.project.swing ?? 0,
      {
        onTick: (beat, stepIndex) => {
          publishPlayheadToUi(beat, stepIndex);
        },
        onStop: () => {
          isPlayingPattern.value = false;
          currentStep.value = null;
          currentBeat.value = 0;
          latestTransportBeat = 0;
          playheadUiGate.reset();
        },
      },
    );
  }

  async function playSongArrangement(startBeat?: number): Promise<void> {
    const timeline = useTimelineStore();
    if (!timeline.project) return;
    if (timeline.isPlaying) {
      timeline.stopPlayback();
    }
    dawAudioEngine.setMetronome(timeline.metronomeEnabled);
    isPlayingPattern.value = false;
    isPlayingSong.value = true;
    const seek = startBeat ?? currentBeat.value;
    playheadUiGate.reset();
    await dawAudioEngine.playSong(
      playlistLanes.value,
      patterns.value,
      channels.value,
      timeline.project.bpm,
      timeline.project.swing ?? 0,
      seek,
      {
        enabled: loopEnabled.value,
        startBeat: loopStartBeat.value,
        endBeat: loopEndBeat.value,
      },
      {
        onTick: (beat, stepIndex) => {
          publishPlayheadToUi(beat, stepIndex);
        },
        onStop: () => {
          isPlayingSong.value = false;
          currentStep.value = null;
          playheadUiGate.reset();
        },
      },
      automationClips.value,
    );
  }

  function seekDawBeat(beat: number): void {
    const clamped = Math.max(0, beat);
    latestTransportBeat = clamped;
    playheadUiGate.flush();
    currentBeat.value = clamped;
    const timeline = useTimelineStore();
    timeline.playheadBeat = clamped;
    if (timeline.project) {
      dawAudioEngine.seekBeat(clamped, timeline.project.bpm);
    }
  }

  function stopPatternPlayback(): void {
    dawAudioEngine.stopAll(false);
    isPlayingPattern.value = false;
    isPlayingSong.value = false;
    currentStep.value = null;
    currentBeat.value = 0;
    latestTransportBeat = 0;
    playheadUiGate.reset();
  }

  async function togglePatternPlayback(): Promise<void> {
    if (isPlayingPattern.value) {
      stopPatternPlayback();
    } else {
      await playActivePattern();
    }
  }

  async function toggleSongPlayback(): Promise<void> {
    if (isPlayingSong.value) {
      stopPatternPlayback();
    } else {
      await playSongArrangement();
    }
  }

  function auditionChannel(channelId: string, pitch?: number): void {
    const ch = channels.value.find((c) => c.id === channelId);
    if (!ch) return;
    void dawAudioEngine.auditionChannel(ch, pitch);
  }

  function auditionSample(url: string): void {
    void dawAudioEngine.auditionSampleUrl(url);
  }

  function auditionInstrumentPreset(presetOrId: InstrumentPreset | string): void {
    const preset =
      typeof presetOrId === "string" ? getInstrumentPresetById(presetOrId) : presetOrId;
    if (!preset) return;
    void dawAudioEngine.auditionPreset(preset);
  }

  // ── Mixer Console, FX Rack & Sends ──────────────────────────────────────────

  function ensureMixerInserts(): void {
    if (mixerInserts.value.length === 0) {
      mixerInserts.value = createDefaultMixerInserts(projectId.value ?? "local");
    }
  }

  function selectMixerInsert(insertIndex: number): void {
    ensureMixerInserts();
    selectedMixerInsertIndex.value = Math.max(0, Math.min(16, Math.round(insertIndex)));
    mixerSendError.value = null;
  }

  function clearMixerSendError(): void {
    mixerSendError.value = null;
  }

  function updateMixerInsert(
    insertIndex: number,
    patch: Partial<
      Pick<MixerInsert, "name" | "volume" | "pan" | "stereo_width" | "muted" | "solo">
    >,
  ): void {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === insertIndex);
    if (!ins) return;
    recordUndoCheckpoint();
    if (patch.name !== undefined) ins.name = patch.name.trim() || ins.name;
    if (patch.volume !== undefined) ins.volume = Math.max(0, Math.min(1.5, patch.volume));
    if (patch.pan !== undefined) ins.pan = Math.max(-1, Math.min(1, patch.pan));
    if (patch.stereo_width !== undefined) {
      ins.stereo_width = Math.max(0, Math.min(2, patch.stereo_width));
    }
    if (patch.muted !== undefined) ins.muted = patch.muted;
    if (patch.solo !== undefined) ins.solo = patch.solo;
    markDirtyAndSync();
  }

  function addInsertEffect(insertIndex: number, type: MixerEffectType): MixerEffectSlot | null {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === insertIndex);
    if (!ins || ins.effects_json.length >= MAX_FX_SLOTS) return null;
    recordUndoCheckpoint();
    const slot = createDefaultEffectSlot(type);
    ins.effects_json = [...ins.effects_json, slot];
    markDirtyAndSync();
    return slot;
  }

  function removeInsertEffect(insertIndex: number, slotId: string): void {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === insertIndex);
    if (!ins) return;
    recordUndoCheckpoint();
    ins.effects_json = ins.effects_json.filter((fx) => fx.id !== slotId);
    markDirtyAndSync();
  }

  function updateInsertEffect(
    insertIndex: number,
    slotId: string,
    patch: { enabled?: boolean; wet?: number; params?: Record<string, number | string> },
  ): void {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === insertIndex);
    if (!ins) return;
    const idx = ins.effects_json.findIndex((fx) => fx.id === slotId);
    if (idx === -1) return;
    recordUndoCheckpoint();
    const current = ins.effects_json[idx];
    const next: MixerEffectSlot = {
      ...current,
      enabled: patch.enabled !== undefined ? patch.enabled : current.enabled,
      wet: patch.wet !== undefined ? Math.max(0, Math.min(1, patch.wet)) : current.wet,
      params: patch.params ? { ...current.params, ...patch.params } : { ...current.params },
    };
    const copy = [...ins.effects_json];
    copy[idx] = next;
    ins.effects_json = copy;
    markDirtyAndSync();
  }

  function moveInsertEffect(insertIndex: number, fromIdx: number, toIdx: number): void {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === insertIndex);
    if (!ins) return;
    if (
      fromIdx === toIdx ||
      fromIdx < 0 ||
      toIdx < 0 ||
      fromIdx >= ins.effects_json.length ||
      toIdx >= ins.effects_json.length
    ) {
      return;
    }
    recordUndoCheckpoint();
    ins.effects_json = reorderEffects(ins.effects_json, fromIdx, toIdx);
    markDirtyAndSync();
  }

  function setInsertSend(
    sourceIndex: number,
    targetIndex: number,
    amount: number,
    preFader = false,
  ): { ok: boolean; error: string | null } {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === sourceIndex);
    if (!ins) {
      const err = `Insert ${sourceIndex} does not exist.`;
      mixerSendError.value = err;
      return { ok: false, error: err };
    }
    const cycleError = wouldCreateSendCycle(mixerInserts.value, sourceIndex, targetIndex);
    if (cycleError) {
      mixerSendError.value = cycleError;
      return { ok: false, error: cycleError };
    }
    recordUndoCheckpoint();
    mixerSendError.value = null;
    const clampedAmount = Math.max(0, Math.min(1.25, amount));
    const existingIdx = ins.sends_json.findIndex((s) => s.target_insert_index === targetIndex);
    if (existingIdx >= 0) {
      const next = [...ins.sends_json];
      next[existingIdx] = {
        target_insert_index: targetIndex,
        amount: clampedAmount,
        pre_fader: preFader,
      };
      ins.sends_json = next;
    } else {
      ins.sends_json = [
        ...ins.sends_json,
        { target_insert_index: targetIndex, amount: clampedAmount, pre_fader: preFader },
      ];
    }
    markDirtyAndSync();
    return { ok: true, error: null };
  }

  function removeInsertSend(sourceIndex: number, targetIndex: number): void {
    ensureMixerInserts();
    const ins = mixerInserts.value.find((item) => item.insert_index === sourceIndex);
    if (!ins) return;
    recordUndoCheckpoint();
    mixerSendError.value = null;
    ins.sends_json = ins.sends_json.filter((s) => s.target_insert_index !== targetIndex);
    markDirtyAndSync();
  }

  const isPreviewingAi = ref(false);

  function serializeContextSnapshot(): {
    channels: Array<Record<string, unknown>>;
    patterns: Array<Record<string, unknown>>;
    playlist_lanes: Array<Record<string, unknown>>;
  } {
    return {
      channels: channels.value.map((ch) => ({
        id: ch.id,
        name: ch.name,
        kind: ch.kind,
        color: ch.color,
        instrument_json: ch.instrument_json,
        mixer_insert_index: ch.mixer_insert_index,
      })),
      patterns: patterns.value.map((pat) => ({
        id: pat.id,
        name: pat.name,
        length_beats: pat.length_beats,
        step_count: pat.step_count,
        swing: pat.swing,
        channel_data: pat.channel_data,
      })),
      playlist_lanes: playlistLanes.value.map((lane) => ({
        id: lane.id,
        name: lane.name,
        muted: lane.muted,
        solo: lane.solo,
        items: lane.items.map((item) => ({
          id: item.id,
          kind: item.kind,
          name: item.name,
          start_beat: item.start_beat,
          length_beats: item.length_beats,
          pattern_id: item.pattern_id,
        })),
      })),
    };
  }

  const SECTION_COLOR: Record<string, string> = {
    intro: "#38bdf8",
    verse: "#2dd4bf",
    chorus: "#a78bfa",
    bridge: "#facc15",
    beat_switch: "#fb7185",
    outro: "#94a3b8",
  };

  function applyPartMixToInsert(insert: MixerInsert, part: AiGeneratedPart): void {
    // Never overwrite default Reverb/Delay send buses (Inserts 15 & 16)
    if (insert.insert_index >= 15) return;
    if (/^Insert \d+$/.test(insert.name)) {
      insert.name = part.name.slice(0, 24);
      insert.color = part.color || insert.color;
    }
    if (part.effects && part.effects.length > 0) {
      const existingTypes = new Set(insert.effects_json.map((e) => e.type));
      const merged = [...insert.effects_json];
      for (const fx of part.effects) {
        if (merged.length >= MAX_FX_SLOTS) break;
        if (!existingTypes.has(fx.type)) {
          merged.push({
            id: fx.id || createUuid(),
            type: fx.type,
            enabled: fx.enabled ?? true,
            wet: typeof fx.wet === "number" ? fx.wet : 1.0,
            params: { ...(fx.params ?? {}) },
          });
          existingTypes.add(fx.type);
        }
      }
      insert.effects_json = merged;
    }
    if (part.sends && part.sends.length > 0) {
      const existingTargets = new Set(insert.sends_json.map((s) => s.target_insert_index));
      const mergedSends = [...insert.sends_json];
      for (const s of part.sends) {
        const target = Math.max(1, Math.min(16, Math.round(s.target_insert_index)));
        if (target === insert.insert_index || existingTargets.has(target)) continue;
        mergedSends.push({
          target_insert_index: target,
          amount: Math.max(0, Math.min(1, Number(s.amount))),
          pre_fader: Boolean(s.pre_fader ?? false),
        });
        existingTargets.add(target);
      }
      insert.sends_json = mergedSends;
    }
  }

  async function previewAiParts(options: {
    patternName: string;
    stepCount: 16 | 32 | 64;
    lengthBeats: number;
    swing: number;
    parts: AiGeneratedPart[];
    withContext?: boolean;
    bpm?: number | null;
  }): Promise<void> {
    if (!projectId.value || options.parts.length === 0) return;
    stopPatternPlayback();
    ensureMixerInserts();

    const previewChannels: Channel[] = options.withContext ? [...channels.value] : [];
    const previewInserts: MixerInsert[] = deepClone(mixerInserts.value);
    const channelData: Record<string, PatternChannelData> = {};

    if (options.withContext && activePattern.value) {
      for (const ch of channels.value) {
        const existing = activePattern.value.channel_data[ch.id];
        channelData[ch.id] = {
          steps: resizeSteps(existing?.steps ?? [], options.stepCount),
          notes: existing?.notes ? existing.notes.map((n) => ({ ...n })) : [],
        };
      }
    }

    for (let i = 0; i < options.parts.length; i += 1) {
      const part = options.parts[i];
      const tempId = `ai-preview-${i}-${part.role}`;
      const insertIdx = Math.max(1, Math.min(14, part.mixer_insert_index || i + 1));
      previewChannels.push({
        id: tempId,
        project_id: projectId.value,
        name: part.name,
        kind: part.kind,
        color: part.color,
        instrument_json: { ...part.instrument_json },
        asset_id: null,
        volume: typeof part.volume === "number" ? part.volume : 0.85,
        pan: typeof part.pan === "number" ? part.pan : 0,
        muted: false,
        solo: false,
        mixer_insert_index: insertIdx,
        order: previewChannels.length,
      });
      const ins = previewInserts.find((m) => m.insert_index === insertIdx);
      if (ins) {
        applyPartMixToInsert(ins, part);
      }
      channelData[tempId] = {
        steps: resizeSteps(part.steps ?? [], options.stepCount),
        notes: (part.notes ?? []).map((n) => ({ ...n })),
      };
    }

    const previewPattern: Pattern = {
      id: "ai-preview-pattern",
      project_id: projectId.value,
      name: options.patternName,
      color: "#a78bfa",
      length_beats: options.lengthBeats,
      step_count: options.stepCount,
      swing: options.swing,
      channel_data: channelData,
      order: patterns.value.length,
    };

    const timeline = useTimelineStore();
    const bpm = options.bpm ?? timeline.project?.bpm ?? 120;
    // Yield so the Preview click can paint before the heavier Tone graph sync.
    await new Promise<void>((resolve) => {
      window.setTimeout(resolve, 0);
    });
    dawAudioEngine.syncMixerInserts(previewInserts);
    dawAudioEngine.syncChannels(previewChannels);
    dawAudioEngine.setBpm(bpm);
    dawAudioEngine.setMetronome(timeline.metronomeEnabled);
    isPreviewingAi.value = true;
    isPlayingPattern.value = true;
    isPlayingSong.value = false;
    playheadUiGate.reset();
    await dawAudioEngine.playPattern(previewPattern, previewChannels, bpm, options.swing ?? 0, {
      onTick: (beat, stepIndex) => {
        publishPlayheadToUi(beat, stepIndex);
      },
      onStop: () => {
        isPreviewingAi.value = false;
        isPlayingPattern.value = false;
        currentStep.value = null;
        currentBeat.value = 0;
        latestTransportBeat = 0;
        playheadUiGate.reset();
      },
    });
  }

  function stopAiPreview(): void {
    if (!isPreviewingAi.value) return;
    isPreviewingAi.value = false;
    dawAudioEngine.stopAll(false);
    isPlayingPattern.value = false;
    isPlayingSong.value = false;
    currentStep.value = null;
    latestTransportBeat = 0;
    playheadUiGate.reset();
    // Restore real project channels & mixer inserts into audio engine
    dawAudioEngine.syncMixerInserts(mixerInserts.value);
    dawAudioEngine.syncChannels(channels.value);
  }

  async function applyGeneratedPartsToDaw(options: {
    patternName: string;
    stepCount: 16 | 32 | 64;
    lengthBeats: number;
    swing: number;
    parts: AiGeneratedPart[];
    arrangementSections?: AiArrangementSection[];
    suggestedBpm?: number | null;
    suggestedKey?: string | null;
    applyTempoKey?: boolean;
    targetMode?: "new_pattern" | "active_pattern";
    placeOnPlaylist?: boolean;
    barStart?: number;
    reuseExistingChannels?: boolean;
    /** Yield to the browser between sections so Apply of a full song stays interactive. */
    chunked?: boolean;
    onProgress?: (done: number, total: number) => void;
  }): Promise<{ patternId: string; patternIds: string[]; channelIds: string[] } | null> {
    if (!projectId.value || options.parts.length === 0) return null;
    stopAiPreview();
    recordUndoCheckpoint();
    ensureMixerInserts();

    const timeline = useTimelineStore();
    if (options.applyTempoKey && timeline.project) {
      if (
        typeof options.suggestedBpm === "number" &&
        options.suggestedBpm >= 20 &&
        options.suggestedBpm <= 300
      ) {
        timeline.project.bpm = Math.round(options.suggestedBpm);
        dawAudioEngine.setBpm(timeline.project.bpm);
      }
      if (typeof options.suggestedKey === "string" && options.suggestedKey.trim().length > 0) {
        timeline.project.key = options.suggestedKey.trim();
      }
    }

    const targetMode = options.targetMode ?? "new_pattern";
    const stepCount: 16 | 32 | 64 =
      options.stepCount === 64 ? 64 : options.stepCount === 32 ? 32 : 16;
    const lengthBeats = Math.max(1, options.lengthBeats || stepCountToBeats(stepCount));
    const swing = Math.max(0, Math.min(0.75, options.swing ?? 0));
    const hasFullArrangement =
      targetMode === "new_pattern" &&
      Array.isArray(options.arrangementSections) &&
      options.arrangementSections.length > 1;

    // 1. Create or reuse channels + apply producer volume, pan, mixer FX, and sends
    const touchedChannelIds: string[] = [];
    let focusChannelId: string | null = null;

    for (const part of options.parts) {
      let channel: Channel | undefined;
      if (options.reuseExistingChannels) {
        channel = channels.value.find(
          (c) =>
            c.name.trim().toLowerCase() === part.name.trim().toLowerCase() && c.kind === part.kind,
        );
      }

      if (!channel) {
        const order = channels.value.length;
        const insertIdx = Math.max(
          1,
          Math.min(14, part.mixer_insert_index || Math.min(14, order + 1)),
        );
        channel = {
          id: createUuid(),
          project_id: projectId.value,
          name: part.name,
          kind: part.kind,
          color: part.color || CHANNEL_PALETTE[order % CHANNEL_PALETTE.length],
          instrument_json: { ...part.instrument_json },
          asset_id: null,
          volume: typeof part.volume === "number" ? part.volume : 0.85,
          pan: typeof part.pan === "number" ? part.pan : 0,
          muted: false,
          solo: false,
          mixer_insert_index: insertIdx,
          order,
        };
        channels.value.push(channel);

        const ins = mixerInserts.value.find((m) => m.insert_index === insertIdx);
        if (ins) {
          applyPartMixToInsert(ins, part);
        }

        // Ensure all existing patterns have empty step grids for the new channel
        for (const pat of patterns.value) {
          ensureChannelStepsInPattern(pat, channel.id);
        }
      }

      touchedChannelIds.push(channel.id);
      if (!focusChannelId && (part.notes?.length ?? 0) > 0) {
        focusChannelId = channel.id;
      }
    }

    const tsParts = (timeline.project?.time_signature ?? "4/4").split("/");
    const beatsPerBar = Math.max(1, Number.parseInt(tsParts[0] ?? "4", 10) || 4);
    const createdPatternIds: string[] = [];

    if (hasFullArrangement && options.arrangementSections) {
      // 2A. Multi-section full-song arrangement: build a distinct Pattern per section
      //     and place the entire song sequentially on the Playlist!
      const sections = options.arrangementSections;
      let primaryPatternId = "";

      const baseStartBeat = Math.max(0, (options.barStart ?? 0) * beatsPerBar);
      const totalSongBeats = sections.reduce(
        (acc, s) => acc + Math.max(1, s.bars) * beatsPerBar,
        0,
      );

      let targetLane: PlaylistLane | undefined;
      if (options.placeOnPlaylist !== false) {
        targetLane = playlistLanes.value.find((lane) =>
          lane.items.every(
            (item) =>
              item.start_beat + item.length_beats <= baseStartBeat ||
              item.start_beat >= baseStartBeat + totalSongBeats,
          ),
        );
        if (!targetLane) {
          const laneOrder = playlistLanes.value.length;
          targetLane = {
            id: createUuid(),
            project_id: projectId.value,
            name: options.patternName.slice(0, 32) || `AI Song ${laneOrder + 1}`,
            color: "#a78bfa",
            muted: false,
            solo: false,
            height_px: 56,
            order: laneOrder,
            items: [],
          };
          playlistLanes.value.push(targetLane);
        }
      }

      const shouldChunk = options.chunked !== false && sections.length > 2;
      for (let secIdx = 0; secIdx < sections.length; secIdx += 1) {
        const sec = sections[secIdx]!;
        const secStepCount: 16 | 32 | 64 =
          sec.step_count === 64 ? 64 : sec.step_count === 32 ? 32 : 16;
        const secLengthBeats = Math.max(1, sec.length_beats || stepCountToBeats(secStepCount));
        const patOrder = patterns.value.length;
        const baseChannelData: Record<string, PatternChannelData> = {};
        for (const ch of channels.value) {
          const empty = markPatternEventsRaw([], createEmptySteps(secStepCount));
          baseChannelData[ch.id] = empty;
        }

        for (const pd of sec.parts_data) {
          const chId = touchedChannelIds[pd.part_index];
          if (!chId) continue;
          baseChannelData[chId] = markPatternEventsRaw(
            normalizeMidiNotes(pd.notes),
            resizeSteps(pd.steps ?? [], secStepCount),
          );
        }

        const secColor =
          SECTION_COLOR[sec.section_kind] ?? PATTERN_PALETTE[patOrder % PATTERN_PALETTE.length];
        const secPattern: Pattern = {
          id: createUuid(),
          project_id: projectId.value,
          name: sec.name.slice(0, 120),
          color: secColor,
          length_beats: secLengthBeats,
          step_count: secStepCount,
          swing: Math.max(0, Math.min(0.75, sec.swing ?? swing)),
          channel_data: baseChannelData,
          order: patOrder,
        };
        patterns.value.push(secPattern);
        createdPatternIds.push(secPattern.id);

        if (!primaryPatternId || sec.section_kind === "chorus") {
          if (!primaryPatternId || sec.variation === "full") {
            primaryPatternId = secPattern.id;
          }
        }

        if (targetLane) {
          const itemStartBeat = baseStartBeat + sec.bar_start * beatsPerBar;
          const itemLengthBeats = Math.max(secLengthBeats, sec.bars * beatsPerBar);
          const clip: PlaylistItem = {
            id: createUuid(),
            lane_id: targetLane.id,
            kind: "pattern",
            name: secPattern.name,
            color: secPattern.color,
            start_beat: itemStartBeat,
            length_beats: itemLengthBeats,
            offset_beats: 0,
            pattern_id: secPattern.id,
            asset_id: null,
            automation_clip_id: null,
            storage_path: null,
          };
          targetLane.items.push(clip);
          selectedPlaylistItemId.value = clip.id;
        }

        options.onProgress?.(secIdx + 1, sections.length);
        if (shouldChunk && secIdx < sections.length - 1) {
          await yieldToMain();
        }
      }

      const finalActiveId = primaryPatternId || createdPatternIds[0];
      activePatternId.value = finalActiveId;
      selectedChannelId.value = focusChannelId ?? touchedChannelIds[0] ?? selectedChannelId.value;
      // Single deferred audio sync — previously syncChannels ran twice and blocked Apply.
      markDirtyAndSync({ deferAudioSync: true });
      return {
        patternId: finalActiveId,
        patternIds: createdPatternIds,
        channelIds: touchedChannelIds,
      };
    }

    // 2B. Single-pattern mode (4-bar loop or Context Fill)
    let targetPattern: Pattern;
    if (targetMode === "active_pattern" && activePattern.value) {
      targetPattern = activePattern.value;
      if (targetPattern.step_count < stepCount) {
        targetPattern.step_count = stepCount;
        targetPattern.length_beats = Math.max(targetPattern.length_beats, lengthBeats);
        for (const ch of channels.value) {
          const entry = ensureChannelStepsInPattern(targetPattern, ch.id);
          entry.steps = resizeSteps(entry.steps, stepCount);
        }
      }
    } else {
      const nextOrder = patterns.value.length;
      const baseChannelData: Record<string, PatternChannelData> = {};
      for (const ch of channels.value) {
        baseChannelData[ch.id] = {
          steps: createEmptySteps(stepCount),
          notes: [],
        };
      }
      targetPattern = {
        id: createUuid(),
        project_id: projectId.value,
        name: options.patternName || `AI Pattern ${nextOrder + 1}`,
        color: PATTERN_PALETTE[nextOrder % PATTERN_PALETTE.length],
        length_beats: lengthBeats,
        step_count: stepCount,
        swing,
        channel_data: baseChannelData,
        order: nextOrder,
      };
      patterns.value.push(targetPattern);
    }

    for (let i = 0; i < options.parts.length; i += 1) {
      const part = options.parts[i];
      const chId = touchedChannelIds[i];
      if (!chId) continue;
      const data = ensureChannelStepsInPattern(targetPattern, chId);
      const events = markPatternEventsRaw(
        normalizeMidiNotes(part.notes),
        resizeSteps(part.steps ?? [], targetPattern.step_count),
      );
      data.steps = events.steps;
      data.notes = events.notes;
    }

    activePatternId.value = targetPattern.id;
    selectedChannelId.value = focusChannelId ?? touchedChannelIds[0] ?? selectedChannelId.value;
    createdPatternIds.push(targetPattern.id);

    if (options.placeOnPlaylist !== false) {
      const startBeat = Math.max(0, (options.barStart ?? 0) * beatsPerBar);

      let targetLane = playlistLanes.value.find((lane) =>
        lane.items.every(
          (item) =>
            item.start_beat + item.length_beats <= startBeat ||
            item.start_beat >= startBeat + targetPattern.length_beats,
        ),
      );
      if (!targetLane) {
        const laneOrder = playlistLanes.value.length;
        targetLane = {
          id: createUuid(),
          project_id: projectId.value,
          name: `AI Lane ${laneOrder + 1}`,
          color: targetPattern.color,
          muted: false,
          solo: false,
          height_px: 56,
          order: laneOrder,
          items: [],
        };
        playlistLanes.value.push(targetLane);
      }

      const newItem: PlaylistItem = {
        id: createUuid(),
        lane_id: targetLane.id,
        kind: "pattern",
        name: targetPattern.name,
        color: targetPattern.color,
        start_beat: startBeat,
        length_beats: targetPattern.length_beats,
        offset_beats: 0,
        pattern_id: targetPattern.id,
        asset_id: null,
        automation_clip_id: null,
        storage_path: null,
      };
      targetLane.items.push(newItem);
      selectedPlaylistItemId.value = newItem.id;
    }

    options.onProgress?.(1, 1);
    markDirtyAndSync({ deferAudioSync: true });
    return {
      patternId: targetPattern.id,
      patternIds: createdPatternIds,
      channelIds: touchedChannelIds,
    };
  }

  function ensureMasterDarkSlot(): MixerEffectSlot | null {
    ensureMixerInserts();
    const master = mixerInserts.value.find((item) => item.insert_index === 0);
    if (!master) return null;
    const existing = master.effects_json.find((fx) => fx.type === "darktone");
    if (existing) return existing;
    if (master.effects_json.length >= MAX_FX_SLOTS) return null;
    const slot = createDefaultEffectSlot("darktone", "fx-darktone-master");
    master.effects_json = [...master.effects_json, slot];
    return slot;
  }

  function updateMasterDarkTone(patch: Partial<MasterDarkTone>): void {
    const slot = ensureMasterDarkSlot();
    if (!slot) return;
    recordUndoCheckpoint();
    const current = readMasterDarkTone(mixerInserts.value);
    const next: MasterDarkTone = { ...current, ...patch, enabled: true };
    slot.enabled = true;
    slot.wet = next.lofi;
    slot.params = masterDarkParams(next);
    const reverb = mixerInserts.value.find((item) => item.insert_index === 15);
    const verb = reverb?.effects_json.find((fx) => fx.type === "reverb");
    if (verb) {
      verb.params = { ...verb.params, dampening: next.reverbDampHz, roomSize: 0.78 };
    }
    markDirtyAndSync();
  }

  function updateChannelDarkTone(channelId: string, patch: Partial<ChannelDarkTone>): void {
    const channel = channels.value.find((item) => item.id === channelId);
    if (!channel) return;
    recordUndoCheckpoint();
    const next = { ...readChannelDarkTone(channel), ...patch };
    channel.instrument_json = { ...channel.instrument_json, darkTone: next };
    markDirtyAndSync();
  }

  function applyDarkSweepPreset(preset: DarkSweepPreset): void {
    updateMasterDarkTone({ sweepPreset: preset });
    const lengthBeats = Math.max(8, activePattern.value?.length_beats ?? 16);
    const points = sweepPoints(preset, lengthBeats).map((point) => ({
      beat: point.beat,
      value: point.value,
      curve: "linear" as const,
      tension: 0,
    }));
    const existing = automationClips.value.find(
      (clip) => clip.target_type === "master" && clip.param_path === "filterCutoff",
    );
    if (existing) {
      existing.points_json = points;
      existing.name = `Dark Sweep · ${preset}`;
    } else {
      const clip = createAutomationClipForTarget({
        name: `Dark Sweep · ${preset}`,
        targetType: "master",
        targetId: "0",
        paramPath: "filterCutoff",
        minVal: 400,
        maxVal: 12000,
        initialValue: points[0]?.value ?? 720,
        lengthBeats,
      });
      if (clip) clip.points_json = points;
    }
    markDirtyAndSync();
  }

  function applyDarkModeTone(): void {
    recordUndoCheckpoint();
    updateMasterDarkTone({ ...DARK_MODE_MASTER });
    for (const channel of channels.value) {
      if (channel.kind !== "synth" && channel.kind !== "fm_synth") continue;
      channel.instrument_json = {
        ...channel.instrument_json,
        darkTone: {
          filterEnabled: true,
          filterCutoffHz: 1800,
          subMix: 0.42,
          halfTimeMix: 0.35,
          lofi: 0.18,
        },
      };
      const insert = mixerInserts.value.find(
        (item) => item.insert_index === channel.mixer_insert_index,
      );
      if (insert && insert.insert_index > 0 && insert.insert_index < 15) {
        const hasSend = insert.sends_json.some((send) => send.target_insert_index === 15);
        if (!hasSend) {
          insert.sends_json = [
            ...insert.sends_json,
            { target_insert_index: 15, amount: 0.32, pre_fader: false },
          ];
        }
      }
    }
    applyDarkSweepPreset("underwater-drop");
    markDirtyAndSync();
  }

  function createAutomationClipForTarget(options: {
    name: string;
    targetType: AutomationTargetType;
    targetId: string;
    paramPath: string;
    minVal: number;
    maxVal: number;
    initialValue: number;
    lengthBeats?: number;
    color?: string;
  }): AutomationClip | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();

    const lengthBeats = Math.max(4, options.lengthBeats ?? 8);
    const clampedInit = Math.max(options.minVal, Math.min(options.maxVal, options.initialValue));
    const color = options.color ?? "#fb7185";
    const clip: AutomationClip = {
      id: createUuid(),
      project_id: projectId.value,
      name: options.name,
      target_type: options.targetType,
      target_id: options.targetId,
      param_path: options.paramPath,
      min_val: options.minVal,
      max_val: options.maxVal,
      color,
      points_json: [
        { beat: 0, value: clampedInit, curve: "linear", tension: 0 },
        { beat: lengthBeats, value: clampedInit, curve: "linear", tension: 0 },
      ],
    };
    automationClips.value.push(clip);

    // Find an existing dedicated Automation lane with free space at beat 0, or create one
    let lane = playlistLanes.value.find(
      (l) =>
        l.name.toLowerCase().includes("automation") &&
        l.items.every((it) => it.start_beat >= lengthBeats || it.start_beat + it.length_beats <= 0),
    );
    if (!lane) {
      const order = playlistLanes.value.length;
      lane = {
        id: createUuid(),
        project_id: projectId.value,
        name: `Automation · ${options.name}`.slice(0, 60),
        color,
        muted: false,
        solo: false,
        height_px: 76,
        order,
        items: [],
      };
      playlistLanes.value.push(lane);
    }

    const item: PlaylistItem = {
      id: createUuid(),
      lane_id: lane.id,
      kind: "automation",
      name: options.name,
      color,
      start_beat: 0,
      length_beats: lengthBeats,
      offset_beats: 0,
      pattern_id: null,
      asset_id: null,
      automation_clip_id: clip.id,
      storage_path: null,
    };
    lane.items.push(item);
    selectedPlaylistItemId.value = item.id;
    markDirtyAndSync();
    return clip;
  }

  function getAutomationClip(clipId: string | null | undefined): AutomationClip | null {
    if (!clipId) return null;
    return automationClips.value.find((c) => c.id === clipId) ?? null;
  }

  function setAutomationClipPoints(
    clipId: string,
    points: AutomationPoint[],
    recordUndo = true,
  ): void {
    const clip = automationClips.value.find((c) => c.id === clipId);
    if (!clip) return;
    if (recordUndo) {
      recordUndoCheckpoint();
    }
    clip.points_json = sortAndClampPoints(points, clip.min_val, clip.max_val);
    markDirtyAndSync();
  }

  function deleteAutomationClip(clipId: string): void {
    recordUndoCheckpoint();
    automationClips.value = automationClips.value.filter((c) => c.id !== clipId);
    for (const lane of playlistLanes.value) {
      lane.items = lane.items.filter((item) => item.automation_clip_id !== clipId);
    }
    markDirtyAndSync();
  }

  function recordMidiNoteOverdub(
    pitch: number,
    velocity = 0.85,
    durationBeats = 0.5,
    quantizeStepBeats = 0.25,
  ): void {
    const pat = activePattern.value;
    const chId = selectedChannelId.value ?? channels.value[0]?.id ?? null;
    if (!pat || !chId) return;

    const patternLen = Math.max(1, pat.length_beats || stepCountToBeats(pat.step_count));
    const rawBeat = isPlayingDaw.value ? currentBeat.value % patternLen : 0;
    const snappedBeat =
      quantizeStepBeats > 0 ? Math.round(rawBeat / quantizeStepBeats) * quantizeStepBeats : rawBeat;
    const start = Math.max(0, Math.min(patternLen - 0.125, snappedBeat));
    const clampedPitch = Math.max(24, Math.min(108, Math.round(pitch)));
    const clampedVel = Math.max(0.05, Math.min(1, velocity));

    recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, chId);
    const nextNotes: MidiNote[] = [
      ...data.notes.filter(
        (n) => !(n.pitch === clampedPitch && Math.abs(n.start - start) < 0.0625),
      ),
      {
        pitch: clampedPitch,
        start,
        duration: Math.max(0.125, Math.min(patternLen - start, durationBeats)),
        velocity: clampedVel,
      },
    ].sort((a, b) => a.start - b.start || a.pitch - b.pitch);
    data.notes = nextNotes;
    markDirtyAndSync();
  }

  function reset(): void {
    isPreviewingAi.value = false;
    stopPatternPlayback();
    projectId.value = null;
    channels.value = [];
    patterns.value = [];
    playlistLanes.value = [];
    mixerInserts.value = [];
    automationClips.value = [];
    activePatternId.value = null;
    selectedChannelId.value = null;
    selectedPlaylistItemId.value = null;
    selectedMixerInsertIndex.value = 1;
    mixerSendError.value = null;
    assets.value = [];
    pastSnapshots.value = [];
    futureSnapshots.value = [];
    dirty.value = false;
    error.value = null;
  }

  return {
    projectId,
    channels,
    patterns,
    playlistLanes,
    mixerInserts,
    automationClips,
    activePatternId,
    selectedChannelId,
    selectedPlaylistItemId,
    selectedMixerInsertIndex,
    selectedMixerInsert,
    mixerSendError,
    activePattern,
    selectedChannel,
    starterSamples,
    assets,
    loading,
    saving,
    dirty,
    error,
    isPlayingPattern,
    isPlayingSong,
    isPlayingDaw,
    currentStep,
    currentBeat,
    getLivePlayheadBeat,
    loopEnabled,
    loopStartBeat,
    loopEndBeat,
    canUndoDaw,
    canRedoDaw,
    loadProjectDaw,
    saveProjectDaw,
    refreshAssets,
    addChannel,
    deleteChannel,
    updateChannel,
    applyStarterSample,
    applyAssetSample,
    applyInstrumentPreset,
    instrumentPresets: BUILTIN_INSTRUMENT_PRESETS,
    createPattern,
    duplicatePattern,
    renamePattern,
    selectPattern,
    setPatternStepCount,
    setPatternSwing,
    getStepsForChannel,
    toggleStep,
    setStepActive,
    setStepVelocity,
    setStepPitchOffset,
    fillChannelSteps,
    clearChannelSteps,
    getNotesForChannel,
    setChannelNotes,
    quantizeChannelNotes,
    transposeChannelNotes,
    duplicateChannelNotes,
    addPlaylistLane,
    deletePlaylistLane,
    updatePlaylistLane,
    placePatternOnLane,
    placeAudioOnLane,
    movePlaylistItem,
    resizePlaylistItem,
    duplicatePlaylistItem,
    slicePlaylistItem,
    deletePlaylistItem,
    makePlaylistItemUnique,
    setLoopRange,
    selectMixerInsert,
    clearMixerSendError,
    updateMixerInsert,
    addInsertEffect,
    removeInsertEffect,
    updateInsertEffect,
    moveInsertEffect,
    setInsertSend,
    removeInsertSend,
    applyDarkModeTone,
    applyDarkSweepPreset,
    updateMasterDarkTone,
    updateChannelDarkTone,
    createAutomationClipForTarget,
    getAutomationClip,
    setAutomationClipPoints,
    deleteAutomationClip,
    recordMidiNoteOverdub,
    isPreviewingAi,
    serializeContextSnapshot,
    previewAiParts,
    stopAiPreview,
    applyGeneratedPartsToDaw,
    playActivePattern,
    playSongArrangement,
    seekDawBeat,
    stopPatternPlayback,
    togglePatternPlayback,
    toggleSongPlayback,
    auditionChannel,
    auditionSample,
    auditionInstrumentPreset,
    undoDaw,
    redoDaw,
    reset,
  };
});
